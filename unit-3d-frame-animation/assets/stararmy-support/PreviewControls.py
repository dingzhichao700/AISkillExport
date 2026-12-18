"""战场预览。此脚本随 .blend 保存。不开启 Python 时，右侧原生控件仍可使用。"""
import bpy
from bpy.app.handlers import persistent

KEYS = ('commandcenter', 'missileturret', 'barracks', 'factory', 'starport')
VERSION = "stararmy-eight-mines-r2"
PANEL = 'VIEW3D_PT_stararmy_buildings'


import json
import os
from pathlib import Path
from math import degrees
import tempfile

def offset_px(root):
    ppu = float(root['map_ppu'])
    return (round(root.location.x * ppu, 4), round(-root.location.y * ppu, 4))

def offset_binding(axis):
    def get(root):
        return offset_px(root)[axis] if 'map_ppu' in root else 0.0
    def set_value(root, value):
        if 'map_ppu' in root:
            root.location[axis] = (1 if axis == 0 else -1) * value / float(root['map_ppu'])
            root.update_tag()
    return dict(get=get, set=set_value)

def pose_changed(root):
    return (abs(root.preview_size - root['grid_base_size']) > .00001 or
            abs(root.preview_heading) > .0001 or abs(root.preview_tilt - 48) > .0001 or
            max(abs(a) for a in root.rotation_euler) > 1e-5 or abs(root.location.z) > 1e-5)

def outside(root):
    x,y = map(abs, offset_px(root))
    a,b = root.parent['map_pitch']
    return y > b or x + y * a/(3*b) > 2*a/3

def grid_snapshot(scene):
    """The saved blend is authoritative. The JSON is derived only from its current scene."""
    model_data = {}
    contract = json.loads(scene['map_grid_json'])
    for obj in scene.objects:
        if not obj.get('grid_asset_id'): continue
        key = obj['grid_asset_id']
        cell = obj.parent
        if cell is None or not cell.get('map_cell_id'):
            model_data[key] = dict(error='missing grid parent', object=obj.name)
            continue
        x,y = offset_px(obj)
        ref = json.loads(obj['grid_sprite_reference'])
        bx,by = obj['grid_base_offset']
        stale = pose_changed(obj)
        # A moved mesh or rig is a pose change, not a whole-building offset.
        shapes = json.loads(obj['grid_local_reference'])
        def preview_neutral(child):
            m=child.matrix_basis.copy()
            if child.get('sa_instance') and 'sa_offset' in child:
                for i,v in enumerate(child['sa_offset']):m[i][3]-=v
            return m
        transforms = {child.name: [round(v,6) for row in preview_neutral(child) for v in row]
                      for child in obj.children_recursive}
        stale |= shapes != transforms
        anchor = cell['map_center_px']
        target = dict(object=obj.name, label=obj.get('preview_label'), id=ref['id'],
                      cellId=cell['map_cell_id'], q=cell['q'], k=cell['k'],
                      cellCenterPx=list(anchor), offsetPx=[x,y],
                      groundPointPx=[round(anchor[0]+x,4),round(anchor[1]+y,4)],
                      outsideCell=outside(obj), size=round(obj.preview_size,6),
                      headingDeg=round(obj.preview_heading,5), tiltDeg=round(obj.preview_tilt,5),
                      rootEulerDeg=[round(degrees(a),6) for a in obj.rotation_euler],
                      matrixWorld=[list(row) for row in obj.matrix_world],
                      changedFromApproved=bool(stale or abs(x-bx)>.0001 or abs(y-by)>.0001),
                      needsRerender=bool(stale), sprites={})
        if not stale:
            for part in ('body','shadow'):
                prev=ref[part]
                w,h=prev['size']
                ax=round(prev['anchor'][0]+bx-x,4)
                ay=round(prev['anchor'][1]+by-y,4)
                target['sprites'][part]=dict(file=prev['file'],size=[w,h],anchorPx=[ax,ay],
                    unityPivot=[round(ax/w,9),round(1-ay/h,9)],needsPadding=not (0<=ax<=w and 0<=ay<=h))
            l,t,r,b=ref['body']['visibleBounds']
            u,v=target['sprites']['body']['anchorPx']
            target['layout1017']=dict(scale=1,x=round((l+r)/2-u,4),y=round((t+b)/2-v,4),w=r-l,h=b-t)
        model_data[key]=target
    return dict(schema='stararmy.grid.1',sceneId=1004,units='px from bound cell center: +x right, +y down',
                anchorConvention='top-left pixel anchor, bottom-left normalized Unity pivot',
                grid=contract,buildings=model_data,combatUnits=_unit_records(scene))

def _preview_support(filepath):
    path=Path(filepath)
    if path.name!='异星军团-战场3D转2D预览.blend' or path.parent.name!='stararmy-preview':
        return None
    support=path.parent.parent/'stararmy-support'
    return support if (support/'PreviewControls.py').is_file() else None

def _record_preview_save(filepath):
    # Only the previous version of the fixed master created by this exact save.
    path=Path(filepath)
    support=_preview_support(filepath)
    versions=bpy.context.preferences.filepaths.save_version
    if support and versions and path.is_file() and not Path(filepath+'1').exists():
        return path,support,versions,path.stat()

def _store_preview_backup(filepath, pending):
    if pending is None: return
    path,support,versions,old=pending
    backup=Path(str(path)+'1')
    if Path(filepath)!=path or not backup.is_file() or not os.path.samestat(old,backup.stat()):
        return
    # Follow Blender's configured number of versions in the support directory.
    folder=support/'save-versions'
    folder.mkdir(exist_ok=True)
    def target(i):return folder/(path.name+str(i))
    for i in range(versions,1,-1):
        if target(i-1).is_file():os.replace(target(i-1),target(i))
    os.replace(backup,target(1))

def write_grid_snapshot(filepath):
    scene = next((s for s in bpy.data.scenes if s.get('map_grid_json')), None)
    if not filepath or not scene or not controls()[0]: return
    dest = Path(filepath).with_suffix('.grid.json')
    support = _preview_support(filepath)
    if support: dest = support / dest.name
    obj = grid_snapshot(scene)
    obj['sourceBlend'] = Path(filepath).name
    if dest.exists():
        existing=json.loads(dest.read_text(encoding='utf8'))
        if existing.get('schema') != obj['schema'] or existing.get('sourceBlend') != obj['sourceBlend']:
            raise RuntimeError('Existing JSON does not belong to this scene')
    with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=dest.parent,prefix='.stararmy-',suffix='.tmp',delete=False) as f:
        json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)
    os.replace(f.name,dest)
    print('1004 grid:',dest)

@persistent
def grid_saved(filepath):
    global GRID_ERROR
    GRID_ERROR = ''
    if not bpy.data.filepath or (filepath and os.path.normcase(os.path.abspath(filepath)) != os.path.normcase(os.path.abspath(bpy.data.filepath))):
        return
    try:
        write_grid_snapshot(bpy.data.filepath)
    except Exception as exc:
        GRID_ERROR = str(exc)
        print('1004 grid export failed:',exc)

GRID_ERROR = ''

class SelectGridModel(bpy.types.Operator):
    bl_idname='building_preview.pick_root'
    bl_label='选中完整模型'
    bl_description='选中模型的定位节点。将鼠标移回画面，按 G 移动，左键确认'
    key: bpy.props.StringProperty()
    def execute(self,context):
        obj=context.view_layer.objects.get(self.key)
        if not obj or not (obj.get('grid_asset_id') or obj.get('combat_key')) or context.mode!='OBJECT' or not obj.visible_get():
            self.report({'WARNING'},'请在物体模式中显示对应模型')
            return {'CANCELLED'}
        for old in context.selected_objects: old.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active=obj
        _focus_object(obj,context)
        return {'FINISHED'}



def controls():
    obj = bpy.data.objects.get('战场预览')
    if obj is not None and obj.get('stararmy_controls') and obj.modifiers:
        return obj, obj.modifiers[0]
    return None, None


def binding(prop, default, model=False):
    """The native and scripted UIs read a single set of saved values."""
    def key(owner):
        return owner.name + '.' + prop if model else prop

    def get(owner):
        if model and owner.get('combat_key'):
            if prop=='preview_size':return owner.scale.x
            if prop=='preview_heading':return degrees(owner.rotation_euler.z)
        obj, mod = controls()
        sid = obj.get(key(owner)) if obj is not None else None
        if sid is not None and sid in mod:
            return mod[sid]
        return owner.get(prop, default)

    def set_value(owner, value):
        if model and owner.get('combat_key'):
            if prop=='preview_size':owner.scale=(value,)*3
            elif prop=='preview_heading':owner.rotation_euler.z=math.radians(value)
            else:owner[prop]=value
            owner.update_tag()
            if 'sa_manifest' in bpy.context.scene:_apply(owner['combat_key'])
            return
        obj, mod = controls()
        sid = obj.get(key(owner)) if obj is not None else None
        if sid is not None and sid in mod:
            mod[sid] = value
            obj.update_tag()
        else:
            owner[prop] = value
    return dict(get=get, set=set_value)


def update_framing(settings, context):
    scene = context.scene
    field = "detail_dimensions" if settings.focus else "map_dimensions"
    if field in scene:
        w, h = scene[field]
        scene.render.resolution_x = w
        scene.render.resolution_y = h
        scene.render.resolution_percentage = min(100, round(220000 / max(w, h)))


class BuildingViewSettings(bpy.types.PropertyGroup):
    versus: bpy.props.BoolProperty(name='双阵营同屏',description='上方显示相反阵营，跟随下方建筑的模型和位置调整。关闭后回到单方近景',default=True,update=lambda self,ctx:_wide(self,ctx),**binding('versus',True))
    focus: bpy.props.BoolProperty(name="聚焦模型区", default=False, update=update_framing, **binding("focus", False))
    zoom: bpy.props.FloatProperty(name="镜头缩放", default=1, min=.5, max=3, **binding("zoom", 1.0))


class RestoreBuildingView(bpy.types.Operator):
    bl_idname = 'building_preview.restore_view'
    bl_label = '恢复垂直俯视机位'
    bl_options = {'UNDO'}

    def execute(self, context):
        settings = context.scene.building_view
        settings.focus = False
        settings.zoom = 1
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                region = area.spaces.active.region_3d
                region.view_perspective = "CAMERA"
                region.view_camera_zoom = 3.0
                region.view_camera_offset = (0, 0)
        return {'FINISHED'}


class RestoreBuildingPlacement(bpy.types.Operator):
    bl_idname = 'building_preview.restore_placement'
    bl_label = '恢复此模型'
    bl_options = {'UNDO'}
    key: bpy.props.StringProperty()
    center: bpy.props.BoolProperty(default=False)
    def execute(self, context):
        if self.center:
            root=context.scene.objects[_info(context.scene.sa_view.unit)[0]['root']]
            root.grid_x_px=0.;root.grid_y_px=0.
            return {'FINISHED'}
        obj = context.scene.objects.get(self.key)
        if obj is None or not obj.get('preview_label'):
            return {'CANCELLED'}
        if obj.get('combat_key'):
            obj.location=(0,0,0);obj.rotation_euler=(0,0,0);obj.scale=(1,1,1)
            obj.preview_tilt=obj['base_tilt']
            return {'FINISHED'}
        if obj.get('grid_asset_id') and obj.parent and obj.parent.get('map_cell_id'):
            obj.grid_x_px, obj.grid_y_px = obj['grid_base_offset']
            obj.rotation_euler = (0,0,0)
        obj.preview_size = obj.get('grid_base_size',1)
        obj.preview_heading = 0
        return {'FINISHED'}


def team_socket(obj):
    ctrl,mod=controls()
    sid=obj.get('preview_camp_socket') if obj else None
    return sid if mod is not None and sid and sid in mod else None


class SetPreviewCamp(bpy.types.Operator):
    bl_idname='building_preview.set_camp'
    bl_label='切换预览阵营'
    bl_description='点击切换当前阵营涂装，保留灯光、固定色和独立阴影'
    bl_options={'UNDO'}
    key: bpy.props.StringProperty(default='')
    enemy: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        ctrl,mod=controls()
        if ctrl is None: return {'CANCELLED'}
        roots=[o for o in context.scene.objects if team_socket(o) and (not self.key or o.name==self.key)]
        units=[o for o in context.scene.objects if o.get('combat_key') and not o.get('mineral') and (not self.key or o.name==self.key)]
        for u in units:
            u['unit_red']=bool(self.enemy) if self.key else (bool(self.enemy)!=u['combat_key'].startswith('red/'))
            u.update_tag()
        if not roots and not units:return {'CANCELLED'}
        for obj in roots:
            mod[team_socket(obj)]=bool(self.enemy)
        ctrl.update_tag()
        if context.screen:
            for area in context.screen.areas:
                if area.type in {'VIEW_3D','PROPERTIES'}: area.tag_redraw()
        return {'FINISHED'}


class BuildingViewPanel(bpy.types.Panel):
    bl_label = '战场 3D 转 2D 预览'
    bl_idname = PANEL
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '战场预览'
    preview_version = VERSION

    @classmethod
    def poll(cls, context):
        return bool(context.scene.get('map1004_preview') and controls()[0] is not None)

    def draw(self, context):
        ctrl,mod=controls()
        if 'sa_manifest' not in context.scene or not context.scene.sa_view.unit:return
        _draw_animation(self.layout,context)
        _draw_one(self.layout,context,ctrl,mod)
        _draw_global(self.layout,context,ctrl,mod)

def restore_preview_shading():
    # Blender only builds the tab list when the region is first drawn.
    if bpy.app.background or controls()[0] is None:
        return None
    retry = False
    for window in bpy.context.window_manager.windows:
        if not window.scene.get('map1004_preview'):
            continue
        for area in window.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            space = area.spaces.active
            if space.shading.type != 'MATERIAL':
                space.shading.type = 'MATERIAL'
            if not space.show_region_ui:
                space.show_region_ui = True
            sidebar = next((r for r in area.regions if r.type == 'UI'), None)
            if sidebar is not None:
                try:
                    if sidebar.active_panel_category != BuildingViewPanel.bl_category:
                        with bpy.context.temp_override(window=window, area=area, region=sidebar):
                            sidebar.active_panel_category = BuildingViewPanel.bl_category
                    retry |= sidebar.active_panel_category != BuildingViewPanel.bl_category
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    retry = True
            else:
                retry = True
            area.tag_redraw()
    restore_preview_shading.attempts += 1
    if retry and restore_preview_shading.attempts < 36:
        return .18
    # Only collapse the duplicate modifier after the scripted tab is visible.
    if not retry and any(w.scene.get('map1004_preview') and any(a.type == 'VIEW_3D' for a in w.screen.areas)
                         for w in bpy.context.window_manager.windows):
        controls()[1].show_expanded = False
    return None


# Keep the native panel expanded in saved copies, even when saving from a trusted session.
@persistent
def preview_before_save(_dummy):
    preview_before_save.pending = None
    try:
        preview_before_save.pending = _record_preview_save(bpy.data.filepath)
    except OSError as exc:
        print('Preview backup will remain beside the scene:',exc)
    obj, mod = controls()
    preview_before_save.restore = False
    if not bpy.app.background and mod is not None and not mod.show_expanded:
        preview_before_save.restore = True
        mod.show_expanded = True


@persistent
def preview_after_save(_dummy):
    pending = getattr(preview_before_save,'pending',None)
    preview_before_save.pending = None
    try:
        _store_preview_backup(bpy.data.filepath,pending)
    except OSError as exc:
        print('Preview backup retained beside the scene:',exc)
    if getattr(preview_before_save, 'restore', False):
        preview_before_save.restore = False
        obj, mod = controls()
        if mod is not None:
            mod.show_expanded = False


@persistent
def restore_preview_after_load(_dummy):
    if not bpy.app.background and controls()[0] is not None and (_dummy is True or not bpy.app.autoexec_fail):
        restore_preview_shading.attempts = 0
        if not bpy.app.timers.is_registered(restore_preview_shading):
            bpy.app.timers.register(restore_preview_shading, first_interval=.1)


# Per-instance preview. No frame_set or global scene clock is used by a player.
import time, math, types, sys, re, bpy, json
from mathutils import Matrix
from collections import defaultdict
_SA={}
_RUNNING={}
_BIND={}
_TIMES={}
_MENU={}
def _data():
    s=bpy.context.scene
    if 'sa_manifest' not in s: raise RuntimeError('当前场景没有单位动作清单')
    token=s.as_pointer()
    if _SA.get('scene')!=token:
        _SA.clear(); _SA.update(json.loads(s['sa_manifest']),scene=token)
        _RUNNING.clear();_BIND.clear();_TIMES.clear();_MENU.clear()
    return _SA

def instances():
    return list(_data()['instances'])

def _info(k):
    d=_data()
    if k not in d['instances']:raise KeyError('未知实例 '+str(k))
    it=d['instances'][k]
    return it,d['appearances'][it['variant']]

def _behaviors(app):
    # A preview behavior may have an event clock and no body frames of its own.
    if not app.get('behaviorLinks'):return app['clips']
    key=('behaviors',id(app))
    if key not in _MENU:
        view={}
        for name,rows in app['clips'].items():
            view[name]=rows
            for command,link in app['behaviorLinks'].items():
                if link['body']!=name:continue
                if command in app['clips']:raise ValueError('行为与本体重复登记 '+command)
                view[command]=[dict(x,body=name,bodyLength=x['end']-x['start'],bodyStart=x['start'],
                    start=0,end=link['previewFrames'],source=link['label'],overlay=command) for x in rows]
        if not all(a in view for a in app['behaviorLinks']):raise ValueError('行为缺少本体引用')
        order=app.get('previewOrder',list(view))
        if set(order)!=set(view):raise ValueError('预览行为列表与映射不一致')
        _MENU[key]={name:view[name] for name in order}
    return _MENU[key]

def body_actions(k):
    # Only the configured body descriptors. Never enumerate the panel as an export list.
    app=_info(k)[1]
    return {a:[dict(direction=r.get('direction',''),clip=r['clip'],fps=r['fps'],
            start=r['start'],end=r['end']) for r in rows if not r.get('mirror')]
            for a,rows in app['clips'].items() if not a.startswith('Source/')}

def _body_time(st,c):
    if 'bodyPhases' not in st:return st['frame']+c['start']
    n=c.get('bodyLength',c['end']-c['start'])
    offset=st['bodyPhases'][st['index']]
    if offset is None:return st['frame']+c['start']
    return c.get('bodyStart',c['start'])+(offset+st.get('cycles',0)*(c['end']-c['start'])+st['frame'])%n

def _layer_clock(k,st,c,layer):
    # Derive the secondary loop from this instance's timeline. Seeking, pausing
    # or rendering a frame must never depend on the system clock.
    frames=st['frame']+st.get('cycles',0)*(c['end']-c['start'])
    phase=st.get('layerOrigin',0.)
    for cmd in st['seq'][:st['index']]:
        prev=_lookup(k,cmd)
        if prev.get('death'):phase=0.
        else:phase+=(prev['end']-prev['start'])*layer['fps']/prev['fps']
    return (phase+frames*layer['fps']/c['fps'])%layer['length']

def _sample_live_layer(k,st,c,layer,rig):
    from mathutils import Quaternion
    pos=_layer_clock(k,st,c,layer)
    last=layer['length']-1
    # Keep each original 30 fps sample. The extra terminal key differs from
    # the opening pose, so the fractional wrap interpolates to frame zero.
    for (name,prop),curves in _bind(k,layer).items():
        def values(t):
            vals=[0.]*(4 if prop=='rotation_quaternion' else 3)
            for fc in curves:vals[fc.array_index]=fc.evaluate(t)
            return vals
        v=values(min(pos,last))
        if pos>last:
            start=values(0.);u=pos-last
            if prop=='rotation_quaternion':
                v=Quaternion(v).normalized().slerp(Quaternion(start).normalized(),u)
            else:v=[a+(b-a)*u for a,b in zip(v,start)]
        setattr(rig.pose.bones[name],prop,v)



def _use_commands(k,commands,playing):
    st=_state(k)
    app=_info(k)[1]
    layer=app.get('liveLayer')
    if layer:
        prev=_clip(k);nxt=_lookup(k,commands[0])
        carry=not (prev.get('death') or nxt.get('death')) and (prev['clip']!=nxt['clip'] or prev.get('direction')!=nxt.get('direction'))
        st['layerOrigin']=_layer_clock(k,st,prev,layer) if carry else 0.
        st['cycles']=0
    links=app.get('behaviorLinks')
    if links:
        # Only transfer the phase where a mapped behavior actually shares this clip.
        prev=_clip(k);last=_body_time(st,prev)-prev.get('bodyStart',prev['start'])
        phases=[]
        for command in commands:
            c=_lookup(k,command)
            shared=prev['clip']==c['clip'] and ('overlay' in c or 'overlay' in prev or
                (len(phases)==0 and c['track'] in {v['body'] for v in links.values()} and
                 st.get('bodyPhases',[None]*len(st['seq']))[st['index']] is not None))
            phase=last if shared else 0. if 'overlay' in c else None
            phases.append(phase)
            last=((phase or 0.)+c['end']-c['start'])%c.get('bodyLength',c['end']-c['start'])
            prev=c
        st.update(bodyPhases=phases,cycles=0)
    st.update(seq=commands,index=0,tail_done=False,frame=0.,playing=playing)

def _body_cycles(st,n):
    if 'bodyPhases' in st or 'layerOrigin' in st:st['cycles']=st.get('cycles',0)+n


# Unit action lighting/attached emissions. Projectiles use a separate preview record.
_FX_RELEASE={}
def _attack_visuals(rec,app,c,st,screen,mx):
    from math import pi,cos,sin,atan2,exp
    from mathutils import Vector,Quaternion
    import random
    import numpy as np
    S=bpy.context.scene.objects;views=rec['attackView']
    config=app['attackLook'];key=app['model'];px=app['ppu'];fps=c['fps']
    cmd=st['seq'][st['index']];active=cmd['action']=='Attack'
    if not active and not S[rec['rig']].get('sa_preview_fx'):return
    S[rec['rig']]['sa_preview_fx']=active
    f=st['frame']+_FX_RELEASE.get(rec['key'],0.)
    duration=c['end']-c['start']
    repeat=cmd['mode']=='loop' and st.get('tail_done',False)
    q={n:[]for n in views['planes']};tiles=[];seen=set()
    def mix(a,b,u):return a+(b-a)*u
    def tri(vals,k,t):
        k=min(.99999,max(.00001,k))
        return mix(vals[0],vals[1],t/k) if t<k else mix(vals[1],vals[2],(t-k)/(1-k))
    def blendpos(ds,t):
        i=max(0,min(len(ds)-1,int(t)));a=np.array(ds[i],dtype='f')
        if i+1<len(ds) and t-i>.00001:
            a+=(np.array(ds[i+1],dtype='f')-a)*(t-i)
        return a
    def model(name,data,mat,pos,power=None):
        ob=S[views['geometry'][name]];seen.add(name)
        coords=data@np.asarray(mat,dtype='f').T*px+np.array(pos,dtype='f')
        ob.data.vertices.foreach_set('co',coords.ravel())
        ob.data.update()
        if power is not None:
            ob.active_material.node_tree.nodes['Exposure'].inputs[1].default_value=float(power)
        if ob.scale.x==0:ob.scale=(1.,)*3
    def emitter(row,age,port,tag,number):
        e=row['params'];rng=random.Random(2309+number*367)
        for j,start in enumerate(row['times']):
            def param(k):
                return rng.uniform(e[k],e[k+'_random']) if e[k+'_randomize'] else e[k]
            life=param('lifespan');speed=param('emit_speed')
            angle=rng.uniform(0.,2*pi);off=rng.random()**.5
            stretch=rng.random() if e['size_randomize'] else 0.
            col=rng.random() if e['color_randomize'] else 0.
            al=rng.random() if e['alpha_randomize'] else 0.
            spin=rng.random() if e['rotation_randomize'] else 0.
            dt=(age-start)/fps;u=dt/life
            if u<0 or u>=1:continue
            drag=e['drag'];length=speed*((1-exp(-drag*dt))/drag if drag>.0001 else dt)
            spread=e['emit_spread_x']*off
            loc=Vector(row['origin'])+port
            loc+=Vector((sin(angle)*length*sin(spread),-length*cos(spread),cos(angle)*length*sin(spread)-e['gravity']*dt*dt*.5))
            pos=screen(loc)
            colors=[]
            for i in range(4):
                colors.append(tri([mix(e['color_'+part][i],e['color2_'+part][i],col if i<3 else al) for part in ('init','mid','end')],e['color_anim_mid' if i<3 else 'alpha_anim_mid'],u))
            size=px*tri([mix(a,b,stretch)for a,b in zip(e['size'],e['size2'])],e['size_anim_mid'],u)
            a=mix(e['rotation'][0],e['rotation2'][0],spin)+dt*mix(e['rotation'][2],e['rotation2'][2],spin)
            if tag=='fire':
                tile=int(mix(e['uv_flipbook_start_init_index'],e['uv_flipbook_start_stop_index'],u));tiles.append(tile)
            q[tag].append((pos.x,pos.y,pos.z+1.+j*.021+number*.42,size,size,a,*colors))
    for i,name in enumerate(views['lights']):
        l=config['lights'][i];age=f-l['offset'];ob=S[name]
        energy=_at(l['power'],age) if active and 0<=age<len(l['power']) else 0.
        if energy>0:
            ob.location=screen(Vector(_at(l['positions'],age)))
        # Convert scene-relative light intensity only for this emitter's receiver collection.
        ob.data.energy=energy*3.1*(px/32.)**2*S[rec['root']].scale.x**2
    # Local highlights only. Sample by clip time so scrubbing and looping agree.
    if active and 'accent' in config:
        accent=config['accent']
        def place(tag,p,width,height,angle,rgb,opacity,dz):
            if opacity>.001:
                q[tag].append((p.x,p.y,p.z+dz,px*width,px*height,angle,*rgb,opacity))
        for pulse in accent['pulses']:
            l=config['lights'][pulse['light']]
            t=f-l['offset']
            if not pulse['begin']<t<pulse['end']:continue
            k=max(0.,_at(l['power'],t)/pulse['max'])
            if k<.001:continue
            dt=max(0.,t-pulse['peak'])
            # Keep a short center even when the original point light holds a plateau.
            hot=k*exp(-dt*dt*pulse['falloff'])
            tint=l['color']
            if key=='cyclone':
                pos=screen(_at(l['positions'],t))
                axis=mx@Vector((0.,-1.,0.))
                angle=atan2(axis.y,axis.x)
                r=.78+.22*hot
                place('halo',pos,.45,.40,angle,(1.,.54,.18),.42*k,.45)
                place('flare',pos,.56*r,.35*r,angle+.5*pi,(1.,.84,.61),1.28*hot,.54)
                place('core',pos,.33*r,.25*r,angle,tint,1.52*hot,.63)
                continue
            for j,port in enumerate(pulse['ports']):
                idx=f-port['start']
                pos=screen(_at(port['p'],idx))
                axis=mx@Vector(_at(port['v'],idx)).normalized()
                angle=atan2(axis.y,axis.x)
                if key=='ghost':
                    # A tight glint locked to the animated attachment. No world-space streak.
                    tip=pos+axis*(px*.055*hot)
                    place('halo',pos,.46,.41,angle,(1.,.59,.26),.52*k,.4)
                    place('flare',tip,.46,.29,angle+.5*pi,(1.,.94,.76),1.38*hot,.53)
                    place('core',tip,.36,.24,angle,tint,1.48*hot,.62)
                    place('core',tip+axis*(px*.06*hot),.54,.107,angle,(1.,.96,.86),1.05*hot,.71)
                elif key=='thor':
                    # Two closely spaced ports illuminate together per side.
                    tip=pos+axis*(px*(.09+.13*hot))
                    place('halo',pos,1.39,1.13,angle,(1.,.54,.19),.54*k,.36)
                    if hot>.002:
                        place('fire',tip,.88+.27*hot,.57+.16*hot,angle+(.11 if j else -.11),
                              (1.,.83,.53),.86*hot,.52)
                        tiles.append(min(16,1+j+int(2.55*dt)))
                    place('core',pos+axis*(px*.10),1.02,.72,angle,tint,1.61*hot,.73)
    if active and 'launch' in config:
        launch=config['launch'];age=f-launch.get('start',0.)
        origin=Vector(launch.get('point',(0.,0.,0.)))
        if 'model' in launch and 0.<=age<len(launch['gain'])-1:
            power=_at(launch['gain'],age)
            if power>0.001:
                model('bloom',blendpos(launch['model']['pos'],age),mx,screen(origin),power*1.85)
        for i,row in enumerate(launch['emitters']):
            tag=row.get('layer') or ('fume','fire','flash')[i]
            emitter(row,age,origin,tag,i)
            if repeat and tag in ('fume','vent','dustlight'):
                emitter(row,age+duration,origin,tag,i)
    skill=app.get('attackSkillView')
    if active and skill:
        end=Vector(skill['target']);travel=skill['previewTravelFrames'];ribbon=skill['ribbon']
        for j,ev in enumerate(skill['events']):
            age=f-ev['frame']
            if age<0:continue
            if 'points' in ev:src=Vector(_at(ev['points'],ev['frame']))
            else:
                start=_body_time(dict(st,frame=ev['frame']),c)
                src=Vector(_at(skill['points'][ev['port']],start))
            def project(t):
                u=min(1.,max(0.,t/travel));p=screen(src.lerp(end,u))
                # The second endpoint is a preview target on the map, not another unit.
                p.z=mix(screen(src).z,101.,min(1.,u*4.))
                return p
            p=project(age)
            if key=='banshee':
                if age<travel:
                    rot=Vector((0.,-1.,0.)).rotation_difference((end-src).normalized()).to_matrix()
                    model('body'+str(j),np.asarray(skill['model']['pos'][0],dtype='f'),mx@rot,p)
                    tail=screen(Vector((0.,.118,0.)))-screen(Vector((0.,0.,0.)))
                    tail=mx@(rot@Vector((0.,.118,0.)))*px
                    for layer,srcName in [('glint','glow'),('flare','flare')]:
                        em=skill[srcName];u=(age/fps/em['lifespan'])%1.
                        width=tri(em['size'],em['size_anim_mid'],u)*px
                        alpha=em['color_init'][3]*(1.-_smooth((age/travel-.83)/.17))
                        q[layer].append((p.x+tail.x,p.y+tail.y,p.z+tail.z+.08,width,width,0.,1.,1.,1.,alpha))
            if key=='battlecruiser':
                length=px*ribbon['length']
                projected=(screen(end)-screen(src)).xy.length
                if projected<.0001:continue
                along=age/travel;back=along-length/projected
                if back>=1.:continue
                front=project(min(age,travel));rear=project(travel*max(0.,back))
                d=front-rear;size=d.xy.length
                if size>.15:
                    p=(rear+front)*.5
                    inten=_at(skill['light']['power'],age)/3.2
                    strength=ribbon['color_base'][3]*inten
                    q['bolt'].append((p.x,p.y,max(front.z,rear.z)+.24,px*ribbon['scale'][0],size,atan2(d.y,d.x)-pi*.5,1,1,1,strength))
                    q['cap'].append((front.x,front.y,front.z+.32,px*.23,px*.23,0,1.,.69,.38,strength))
        if key=='banshee':
            for j,ev in enumerate(skill['events']):
                src=Vector(_at(ev['points'],ev['frame']))
                _ribbon_attack(S[views['trails'][j]],screen,px,ribbon,src,end,f-ev['frame'],travel,fps,j)
    elif views['trails']:
        for name in views['trails']:S[name].scale=(0.,)*3
    for nm,obname in views['geometry'].items():
        if nm not in seen and S[obname].scale.x:S[obname].scale=(0.,)*3
    for nm,obname in views['planes'].items():
        obj=S[obname];n=config['layers'][nm]
        if not q[nm] and not obj.get('hasFx',False):continue
        _set_batch(obj,q[nm],n);obj['hasFx']=bool(q[nm])
        if nm=='fire' and tiles:
            uv=np.zeros((n,4,2),dtype='f')
            for i,t in enumerate(tiles[:n]):
                x=t%8*.125;y=(7-t//8)*.125
                uv[i]=[(x+.0006,y+.0006),(x+.1244,y+.0006),(x+.1244,y+.1244),(x+.0006,y+.1244)]
            obj.data.uv_layers[0].data.foreach_set('uv',uv.ravel());obj.data.update()

def _ribbon_attack(obj,screen,px,ribbon,src,end,age,travel,fps,j):
    import numpy as np
    from math import sin,cos
    from mathutils import Vector
    life=fps*ribbon['lifespan'];n=int(ribbon['divisions'])
    if age<=0. or age>travel+life:
        if obj.scale.x:obj.scale=(0.,)*3
        return
    front=min(travel,age);back=max(0.,age-life)
    coords=[];tints=[]
    direction=(screen(end)-screen(src)).xy
    normal=Vector((-direction.y,direction.x,0.)).normalized()
    for i in range(n+1):
        t=front-(front-back)*i/n;u=(age-t)/life
        p=screen(src.lerp(end,t/travel))
        p.z=screen(src).z*(1.-min(1.,4*t/travel))+101.*min(1.,4*t/travel)-.4-j*.23
        p.y-=.5*ribbon['gravity']*px*((age-t)/fps)**2
        p.x+=1.5*u*sin(i*2.17+j)
        r=px*ribbon['scale'][0]*(.32+.61*u)
        v=min(1.,u/ribbon['color_anim_mid'])
        a=ribbon['color_base'][3]*(1.-u)**1.65
        rgb=[(1-v)*ribbon['color_base'][h]+v*ribbon['color_mid'][h] for h in range(3)]
        for sign in (-1,1):
            coords.append(p+normal*r*sign)
            tints.append([*rgb,a])
    obj.scale=(1.,)*3
    obj.data.vertices.foreach_set('co',np.asarray(coords,dtype='f').ravel())
    obj.data.color_attributes['Tint'].data.foreach_set('color',np.asarray(tints,dtype='f').ravel())
    obj.data.update()



def _skill_preview(rec,app,c,st,screen):
    # Extra objects live in the unit's effect layer. Idle and Attack sample one rig.
    from math import sin,cos,pi,exp,atan2
    import random
    from mathutils import Vector
    S=bpy.context.scene.objects; items=rec['skillFx']
    link=app['behaviorLinks'].get(c.get('overlay'))
    active=bool(link)
    glow=[];vapor=[];impact=[]
    if active:
        fx=link['effects'];fps=c['fps'];px=app['ppu']
        end=Vector(fx['target']);duration=fx['flightPreview']
        for i,event in enumerate(fx['events']):
            age=(st['frame']-event['frame'])/fps
            if age<0:continue
            # Sample each socket at its actual event time, so the trail cannot slide.
            fired=dict(st,frame=event['frame'])
            point=Vector(_at(fx['sockets'][event['port']],_body_time(fired,c)))
            side=(-1,1)[i];rng=random.Random(237+i)
            def pos(t):
                u=min(1.,max(0.,t/duration))
                w=u*(.52+.48*u)
                v=point.lerp(end,w)
                v.x+=side*.38*sin(pi*u)*(1.-u)
                v.z+=.12*sin(pi*u)
                projected=screen(v)
                # The map is flat. Its actors have independent local tilt and layer depth.
                projected.z=screen(point).z*(1.-min(1.,u*5))+110.*min(1.,u*5)
                return projected
            # Emitter remains at its original socket when the body advances.
            # Point emitter from the supplied launch. Color and opacity use the three source keys.
            dt=age-fx['smokeDelay']
            if 0.<=dt<=fx['life'][1]:
                for j in range(fx['smokeCount']):
                    life=rng.uniform(*fx['life']);u=dt/life
                    speed=rng.uniform(*fx['speed']);a=rng.uniform(0.,2*pi)
                    spread=rng.uniform(0.,1.);turn=rng.uniform(*fx['spin'])
                    if u>=1.:continue
                    length=speed*(1-exp(-fx['drag']*dt))/fx['drag']
                    pos3=point+Vector((sin(a)*spread*length*.36,-length,-.75*dt*dt+cos(a)*spread*length*.35))
                    p=screen(pos3);v,alpha=_at(fx['colors'],2*u)
                    size=px*_at(fx['size'],u)
                    vapor.append((p.x,p.y,p.z+1+j*.003,size,size,turn+.2*u,v,v,v,alpha*.72))
            # Project a curved path, emitting particles at earlier sample positions.
            for j in range(31):
                t=duration*j/31.;dt=age-t
                if not 0.<=dt<.44:continue
                u=dt/.44;p=pos(t);l=pos(t+.001)-p
                size=6+u*11;turn=j*2.4+i*1.1+u*.55
                value=.87-.45*u
                vapor.append((p.x+sin(turn)*u*2,p.y+cos(turn)*u*2+u*5,p.z+2-j*.01,
                            size*1.6,size,atan2(l.y,l.x)+.3*sin(turn),value,value,value*.97,.88*(1-u)**1.5))
            if age<duration:
                p=pos(age);d=(pos(age+.001)-pos(age-.002)).normalized()
                a=atan2(d.y,d.x)
                for offset,length,width,r,g,b,amp in ((-5,22,10,1,.18,.01,1.4),(-4,16,4,1,.47,.025,3.5),(0,9,4.,1,.92,.64,4.3)):
                    glow.append((p.x+d.x*offset,p.y+d.y*offset,p.z+4,length,width,a,r,g,b,amp))
            hit=age-duration
            if 0<=hit<.58:
                p=pos(duration)
                impact.append((i,p,int(64*hit/.58),42 if i==0 else 46))
                if hit<.14:
                    glow.append((p.x,p.y,p.z+4,41,35,.25,1,.40,.08,2.4*(1.-hit/.14)))
                for j in range(7):
                    ang=(j+i*.53)*2.4;life=rng.uniform(.12,.28);u=hit/life
                    if u>=1.:continue
                    radius=(9+j*2)*(1-(1-u)**2)
                    glow.append((p.x+cos(ang)*radius,p.y+sin(ang)*radius-hit*hit*75,p.z+5,7-5*u,1.8,
                                 ang,1,.45,.09,2*(1-u)))
    for field,batch,capacity in [('glow',glow,32),('smoke',vapor,112)]:
        ob=S[items[field]]
        if batch or ob.get('hasFx',True):
            _set_batch(ob,batch,capacity);ob['hasFx']=bool(batch)
    for j,name in enumerate(items['hits']):
        o=S[name]
        sample=next((x for x in impact if x[0]==j),None)
        if not sample:
            if o.scale.x:o.scale=(0.,)*3
            continue
        _,p,cell,d=sample
        o.location=(p.x,p.y,p.z+3+j*.05);o.rotation_euler.z=j*1.9;o.scale=(d,)*3
        a=(cell%8)/8.;b=(7-cell//8)/8.
        o.data.uv_layers[0].data.foreach_set('uv',[a+.001,b+.001,a+.124,b+.001,a+.124,b+.124,a+.001,b+.124]);o.data.update()


def available(k,source=True):
    it,app=_info(k)
    return {name:[{p:v for p,v in c.items() if p in ('direction','cast','source','start','end','fps','clip')} for c in clips]
            for name,clips in _behaviors(app).items() if source or not name.startswith('Source/')}

def _command(action,mode,direction='',cast=None):
    if mode not in ('once','loop','hold'):raise ValueError('只能选择 once / loop / hold')
    if bool(action=='Cast')!=(cast is not None): raise ValueError('仅 Cast 需要施法编号')
    return dict(action=action,mode=mode,direction=direction or '',cast=cast)

def once(action,direction='',cast=None):return _command(action,'once',direction,cast)
def loop(action,direction='',cast=None):return _command(action,'loop',direction,cast)
def hold(action,direction='',cast=None):return _command(action,'hold',direction,cast)

def _lookup(k,cmd):
    it,app=_info(k)
    if it.get('directionalTower') and cmd['action']=='Attack' and not cmd['direction']:
        cmd['direction']=_rig(k).get('tower_dir',it['defaultDir'])
    if it.get('combat') and not cmd['direction']:
        st=_RUNNING.get(k)
        cmd['direction']=(st['seq'][st['index']].get('direction') if st else None) or it['defaultDir']
    for c in _behaviors(app).get(cmd['action'],()):
        if c.get('direction','')==cmd['direction'] and c.get('cast')==cmd['cast']:
            if c['clip'] not in bpy.data.actions:raise ValueError('缺动作 '+c['clip'])
            return c
    raise ValueError('%s 未登记 %s / %s / %s'%(k,cmd['action'],cmd['direction'],cmd['cast']))

def _keys(keys):
    keys=[keys] if isinstance(keys,str) else list(dict.fromkeys(keys))
    if not keys:raise ValueError('未选择实例')
    for k in keys:_info(k)
    return keys

def _rig(k):return bpy.context.scene.objects[_info(k)[0]['rig']]

def _state(k):
    it,app=_info(k)
    if k not in _RUNNING:
        txt=_rig(k).get('sa_state')
        st=json.loads(txt) if txt else dict(seq=[loop('Idle')],index=0,frame=0.,speed=1.,playing=False)
        st['playing']=False
        _RUNNING[k]=st
    return _RUNNING[k]

def _clip(k):
    st=_state(k)
    return _lookup(k,st['seq'][st['index']])

def status(k):
    st=_state(k);c=_clip(k);cmd=st['seq'][st['index']]
    return dict(**cmd,body=c.get('body',cmd['action']),bodyFrame=round(_body_time(st,c),5),frame=round(st['frame'],5),progress=st['frame']/(c['end']-c['start']),
                length=c['end']-c['start'],fps=c['fps'],speed=st['speed'],playing=st['playing'],index=st['index'])

def _bind(k,c):
    # Only channels consumed by the imported meshes. Source particles/events remain in the native actions.
    key=(k,c['clip'])
    if key not in _BIND:
        groups=defaultdict(list)
        for f in bpy.data.actions[c['clip']].fcurves:
            m=re.fullmatch(r'pose\.bones\["(.+?)"\]\.(location|rotation_quaternion|scale|rotation_euler)',f.data_path)
            if m:groups[m.groups()].append(f)
            elif f.data_path=='delta_location':groups[('','delta_location')].append(f)
        _BIND[key]=groups
    return _BIND[key]

# MULE only. The caller owns the independent per-instance animation clock.
def _mule_pose(k,rec,app,st,c):
    s=bpy.context.scene;S=s.objects;root=S[rec['root']]
    kind=c['track'];pod=kind=='Birth' and st['frame']<c['end']-1.e-4
    if root['drop_active']!=pod:root['drop_active']=pod;root.update_tag()
    f=st['frame']
    if pod:
        arm=S[rec['podRig']];clip=c
        if arm.get('sa_clip')!=clip['clip']:
            for name,vals in app['podPose'].items():
                b=arm.pose.bones.get(name)
                if b:b.location=vals[0];b.rotation_quaternion=vals[1];b.scale=vals[2]
            arm['sa_clip']=clip['clip']
        for (name,prop),curves in _bind(k,clip).items():
            ix={'location':0,'rotation_quaternion':1,'scale':2,'rotation_euler':3}
            if name not in app['podPose'] or prop not in ix:continue
            vals=list(app['podPose'][name][ix[prop]])
            for fc in curves:vals[fc.array_index]=fc.evaluate(f)
            setattr(arm.pose.bones[name],prop,vals)
        root['fallen']=False
        root['shadow_opacity']=_smooth((f-40.)/24.)
        S[rec['flip']].scale.x=1.
        S[rec['yaw']]['yaw']=0.;S[rec['yaw']].update_tag()
        arm.update_tag()
        S[rec['rig']]['sa_state']=json.dumps(st,separators=(',',':'))
    else:
        if kind=='Birth':
            # A held final frame shows the spawned unit. Birth/once already hands off to Idle.
            c=next(row for row in app['clips']['Idle'] if row['direction']==c['direction'])
            saved=st['frame'];st['frame']=0.
            try:_pose_unit(k,rec,app,st,c)
            finally:st['frame']=saved
            S[rec['rig']]['sa_state']=json.dumps(st,separators=(',',':'))
        else:
            _pose_unit(k,rec,app,st,c)
    _cargo_sample(rec,app,c)


def _cargo_sample(rec,app,c):
    # The mesh pose and playback clock are independent of the attachment.
    from mathutils import Vector,Matrix
    from math import radians
    S=bpy.context.scene.objects
    root=S[rec['root']]
    pose=app['carry'].get(c['track'])
    tag=root.sa_cargo if pose is not None else 'none'
    root[app['model']+'_cargo']={'none':0,'blue':1,'gold':2}[tag]
    if pose is not None:
        # Each crystal shares the same static local offset under the yaw pivot.
        # The existing scene parents already apply angle, tilt and horizontal mirroring.
        for name in rec['cargo'].values():
            S[name].location=pose
        r=Matrix.Rotation(c['angle']+root.rotation_euler.z,3,'Z')@Vector(pose)
        root['cargo_front']=r.y<=.02
        r=Matrix.Rotation(-radians(root.preview_tilt),3,'X')@r
        root['cargo_x']=round(r.x*app['ppu']*(-1 if c.get('mirror') else 1))
        root['cargo_y']=round(-r.y*app['ppu'])
    root.update_tag()


def _apply(k):
    it,app=_info(k)
    rig=_rig(k);st=_state(k);c=_clip(k)
    if it.get('muleSource'):return _mule_pose(k,it,app,st,c)
    if it.get('procedural'):return _resource_pose(k,it,app,st,c)
    if it.get('combat'):return _pose_unit(k,it,app,st,c)
    if it.get('directionalTower') and c.get('direction'):rig['tower_dir']=c['direction']
    pose=app['pose']
    frame=st['frame']+c['start']
    idx={'location':0,'rotation_quaternion':1,'scale':2,'rotation_euler':3}
    old=rig.get('sa_clip','')
    if old!=c['clip']:
        # Restore exactly the saved C2 reference, including channels absent from the new Action.
        for name,vals in pose.items():
            pb=rig.pose.bones.get(name)
            if pb:
                for prop,i in idx.items():setattr(pb,prop,vals[i])
        rig.delta_location=(0,0,0)
        rig['sa_clip']=c['clip']
    for (name,prop),curves in _bind(k,c).items():
        target=rig.pose.bones.get(name) if name else rig
        if target is None: continue
        v=list(pose[name][idx[prop]]) if name else [0.,0.,0.]
        for f in curves:v[f.array_index]=f.evaluate(frame)
        setattr(target,prop,v)
    # A single ground card. Height controls only its alpha. Location is already in the Action.
    h=max(0.,min(1.,rig.delta_location.z/c['peak'])) if c.get('peak') else 0.
    hmap=_data()['height']
    alpha=hmap['opacityAtGround']+(hmap['opacityAtTop']-hmap['opacityAtGround'])*h
    sh=bpy.context.scene.objects[it['shadow']]
    sock=sh.active_material.node_tree.nodes['SA Ground Opacity'].inputs[1]
    if abs(sock.default_value-alpha)>1e-6:sock.default_value=alpha
    rig['sa_state']=json.dumps(st,separators=(',',':'))
    rig['sa_offset']=list(rig.delta_location)
    if it.get('fxLayer'):_apply_fx(k)
    if it.get('ambient'):_hq_cycle(k)
    if it.get('portFx'):_starport(k)
    rig.update_tag()

def effects(keys,enabled):
    keys=_keys(keys)
    for k in keys:_state(k)['fx']=bool(enabled)
    _sync(keys)

def _at(seq,t):
    t=min(len(seq)-1,max(0.,t));i=int(t)
    a=seq[i];b=seq[min(i+1,len(seq)-1)]
    if isinstance(a,list):return tuple(u+(v-u)*(t-i) for u,v in zip(a,b))
    return a+(b-a)*(t-i)

def _smooth(x):
    x=min(1.,max(0.,x));return x*x*(3.-2.*x)

def _particles(fx):
    # The original effect is event-driven. Cache emission times so scrub, rewind,
    # holding a frame, and skipping a frame all sample exactly the same particles.
    if 'events' in fx:return fx['events']
    import random
    rand=random.Random(190416)
    events=[]
    for kind in ('16','18','21','31','30','7','8','23','24'):
        src=fx['particles'][kind]
        times=[];carry=0.
        for i,rate in enumerate(src.get('emit_rate',[])):
            carry+=rate/30
            while carry>=1.:
                carry-=1;times.append(i+rand.uniform(-.45,.45))
        counts=src.get('emit_count')
        if counts:
            # One emission at each keyed burst, not a burst per interpolated frame.
            i=counts.index(max(counts))
            if max(counts)>0:
                times.extend(i+rand.uniform(-.75,.75) for _ in range(round(max(counts))))
        for j,t in enumerate(times):
            q=(j*2.39996322973+rand.random()*.68)
            events.append((kind,t,q,rand.random(),rand.random(),rand.random(),rand.random()))
    fx['events']=events
    return events

def _set_batch(o,quads,count):
    import numpy as np
    me=o.data
    num=min(len(quads),count)
    coords=np.zeros((count,4,3),np.float32)
    tint=np.zeros((count,4,4),np.float32)
    if num:
        x,y,z,w,h,theta,r,g,b,a=np.asarray(quads[:num],np.float32).T
        cos=np.cos(theta)[:,None];sin=np.sin(theta)[:,None]
        u=w[:,None]*np.array([-.5,.5,.5,-.5]);v=h[:,None]*np.array([-.5,-.5,.5,.5])
        coords[:num,:,0]=x[:,None]+u*cos-v*sin
        coords[:num,:,1]=y[:,None]+u*sin+v*cos
        coords[:num,:,2]=z[:,None]
        tint[:num,:,:]=np.stack([r,g,b,a],axis=1)[:,None,:]
    me.vertices.foreach_set('co',coords.ravel())
    me.color_attributes['Tint'].data.foreach_set('color',tint.ravel())
    if not me.get('fxuv'):
        me.uv_layers[0].data.foreach_set('uv',np.tile(np.array([0,0,1,0,1,1,0,1],np.float32),count))
        me['fxuv']=True
    me.update()

def _heat(mesh,fx,time):
    # A ground-only refraction patch, below every game shadow. World UV is
    # reconstructed from the original 1004 ground; the ground material stays untouched.
    import numpy as np
    nr,na=fx['heatTopology']
    factor=_at(fx['heat'],time)/3 if 0<time<45 else 0.
    if not factor and not mesh.get('active'):return
    radius=50+max(0,time-14)*1.64
    j=np.arange(nr+1)[:,None]/nr
    theta=np.arange(na)[None,:]*(2*math.pi/na)
    x=np.cos(theta)*j;y=np.sin(theta)*j
    pos=np.zeros((nr+1,na,3),np.float32)
    if factor:
        pos[:,:,0]=x*radius;pos[:,:,1]=y*radius*.68
        # Keep both editable guide layers above the refracted ground.
        pos[:,:,2]=-.011*fx['ppu']
    tint=np.zeros((nr+1,na,4),np.float32)
    tint[:,:,0]=time*.022;tint[:,:,1]=-time*.014
    tint[:,:,3]=factor*np.sin(j*math.pi)**.65
    mesh.vertices.foreach_set('co',pos.ravel())
    mesh.color_attributes['Tint'].data.foreach_set('color',tint.ravel())
    if not mesh.get('fxuv'):
        uv=np.stack((x*.82+.5,y*.82+.5),axis=2).reshape((-1,2))
        indices=np.empty(len(mesh.loops),np.int32);mesh.loops.foreach_get('vertex_index',indices)
        mesh.uv_layers[0].data.foreach_set('uv',np.ascontiguousarray(uv[indices],np.float32).ravel())
        mesh['fxuv']=True
    mesh['active']=bool(factor)
    mesh.update()

def _apply_fx(k):
    from math import cos,sin,pi
    it,app=_info(k);layers=it['fxLayer'];fx=_data()['landingFX']
    scene=bpy.context.scene;st=_state(k);idx=st['index'];seq=st['seq']
    kind=seq[idx]['action'];t=-1.
    if st.get('fx',True) and (not scene.sa_view.solo or _info(scene.sa_view.unit)[0]['root']==it['root']):
        if kind=='Birth':t=st['frame']
        elif kind=='Idle' and idx>0 and seq[idx-1]['action']=='Birth' and not st.get('tail_done'):
            t=45+st['frame']
    if t>=84:t=-1.
    objs={name:scene.objects[obj] for name,obj in layers.items()}
    if t<0 and not objs['light'].get('active'):return
    objs['light']['active']=t>=0
    batch={name:[] for name in fx['limits']}
    track=fx['track'];scale=fx['perUnit']
    for i,bone in enumerate(['left','right']):
        ob=objs['lamp'+str(i)]
        anchor=_at(track[bone],t)
        ob.location=anchor
        ob.data.energy=3.8*_at(fx['light'][i],t) if 0<=t<=45 else 0.
    if 0<=t<43:
        # Warm pool under the fuselage, following both original omni sockets.
        power=_at(fx['light'][0],t)/1.5
        for i,bone in enumerate(['left','right']):
            x,y,z=_at(track[bone],t)
            v=power*(.91+.07*sin(t*1.6+i)+.04*cos(t*2.13-i))
            lift=_smooth(1-t/27)
            batch['light'].append((x,y-19,z-9,63,73,0,1,.46,.12,v*.82))
            batch['light'].append((x,y-24,z-8,26,48,0,1,.73,.31,v*.96*lift))
            batch['light'].append((x,-14+(y-13)*.19,2+i*.55,94,57,.13,1,.45,.10,v*.32))
        for i,name in enumerate(['16','18','21']):
            x,y,z=_at(track[name],t)
            strength=(1-_smooth((t-7)/8))*.96
            batch['light'].append((x+5,y+6,z+4,35,39,-.46,1,.54,.17,strength))
    if t>=0:
        for effect,start,ang,u,v,w,j in _particles(fx):
            age=t-start
            if age<0:continue
            src=fx['particles'][effect]
            x,y,z=_at(track[effect],start)
            if effect in ('16','18','21'):
                life=src['life']*30+u*3
                if age>=life:continue
                q=age/life;d=(src['speed']+v)*scale*age/30
                a=1.06+(w-.5)*.78
                x+=cos(a)*d+8*(j-.45);y+=sin(a)*d
                batch['spark'].append((x,y,z+4,1.8+u*2,5+4*v,a-1.57,1,.69,.33,(1-q)**1.4))
            elif effect=='31':
                life=src['life']*30+3*u
                if age>=life:continue
                q=age/life
                distance=(src['speed']+2.31*v)*scale*age/30
                radius=20+20*u+distance
                h=4*12*w*q*(1-q)
                x=radius*cos(ang);y=radius*sin(ang)*.67+h*.74
                size=(src['size'][0]*scale)*(1-.7*q)*(.55+1.2*j)
                batch['debris'].append((x,y,17+h+(-sin(ang)*32),size*(1+.65*w),size*.77,ang,1,.39+.30*v,.09+v*.17,
                    (1-q)**1.3*(.45+.52*u)*_smooth(age/.95)))
            elif effect=='30':
                life=26+12*u
                if age>=life:continue
                q=age/life
                d=(1-math.exp(-3.1*q))
                radius=28+18*j+(18+26*v)*d
                size=(src['size'][0]+(src['size'][1]-src['size'][0])*d)*scale*(.77+w*.62)
                x=radius*cos(ang)+3*q+4*(v-.5)
                y=radius*sin(ang)*.68+q*(6+13*w)-2
                z=16+u*11-29*sin(ang)+q*(6+18*w)
                fade=_smooth(q/.17)*(1-_smooth((q-.13)/.87))
                batch['dust'].append((x,y,max(z,2+j*2),size*(1.25+.42*w),size*(.84+.21*u),ang+q*(v-.5)*2.8,
                    .95,.68+.11*j,.47+.13*j,src['color'][3]*fade*(.47+.29*w)))
            elif effect in ('7','8','23','24'):
                life=19+u*16
                if age>=life:continue
                q=age/life
                x+=cos(ang)*(.7+q*8)+(1 if effect in ('7','24') else -1)*(1+v*7)*q
                y+=q*(17+19*w)+sin(ang)*q*8
                extent=scale*(src['size'][0]+(src['size'][2]-src['size'][0])*q)*(.84+w*.6)
                opacity=src['color'][3]*_smooth(q/.13)*(1-_smooth(q))*(1.10 if effect in ('7','8') else .52)
                batch['steam'].append((x,y,z+34+q*13+j,extent*1.14,extent*1.6,ang+j*q,1,.97,.94,opacity))
    for name,particles in batch.items():
        _set_batch(objs[name],particles,fx['limits'][name])
    _heat(objs['heat'].data,fx,t)


# HQ additions. Ex1 production idle and original Stand. Particle updates are stateless
# so two independently scrubbed instances never share clocks or material state.
def _starport(k):
    from math import sin,cos,pi,tau,atan2
    from mathutils import Vector
    import random
    s=bpy.context.scene;S=s.objects
    rec,a=_info(k);setup=a['port'];st=_state(k);rig=S[rec['rig']]
    cmd=st['seq'][st['index']]['action'];t=st['frame']
    live=cmd=='Idle';drop=cmd=='Birth';hit=cmd=='DestroyFX';wreck=cmd=='Death'
    damage=hit and t>=29 or wreck
    if rig.get('sa_wreck')!=int(damage):
        rig['sa_wreck']=int(damage);rig.update_tag()
    if damage:
        f=25. if wreck else min(25.,t-29.)
        for name in rec['remains']:S[name].data.shape_keys.eval_time=10.*f
        S[rec['shadow']].active_material.node_tree.nodes['SA Ground Opacity'].inputs[1].default_value=1-.47*_smooth(f/17.)
    fx={key:S[o] for key,o in rec['portFx'].items()};q={key:[] for key in fx};cells=[]
    hide=s.sa_view.solo and _info(s.sa_view.unit)[0]['root']!=rec['root']
    motion=setup['motion']
    barracks=setup.get('kind')=='barracks'
    factory=setup.get('kind')=='factory'
    tower=setup.get('kind')=='tower'
    if tower:drop=False
    scale=max(.01,S[rec['root']].preview_size)
    basis=rig.parent.matrix_world.to_3x3()*(setup['ppu']/scale)
    center=Vector((0,0,rig.parent.matrix_world.translation.z*setup['ppu']))
    def at(track,n,f):
        v=basis@Vector(_at(motion[track][n],f))
        return Vector((v.x,v.y,v.z+center.z/scale))
    def glow(x,y,z,w,h,r,g,b,p,angle=0.):
        if p>.0001:q['glow'].append((x,y,z,w,h,angle,r,g,b,p))
    def fire(x,y,z,w,h,angle,cell,gain,opacity):
        q['flame'].append((x,y,z,w,h,angle,gain,gain*.91,gain*.81,opacity))
        cells.append(max(0,min(47,int(cell))))
    def dust(p,tag,w,alpha,angle,tint):
        q[tag].append((*p,w,w*.92,angle,*tint,alpha))
    rand=random.Random(11027)
    lamp=0.;loc=(0.,0.,0.)
    if not hide and drop and st.get('fx',True):
        # Use the current building’s landing sockets and source energy curves.
        strength=_at(setup['thrust'],min(45,t))
        wash=_at(setup['wash'],min(45,t))/1.5
        for j in range(6 if barracks else 4):
            v=at('Birth','jet'+str(j),t);x,y,z=v
            energy=(.23*wash+.77*strength/35.)*(.94+.06*sin(t*2.1+j))
            glow(x,y-2,z+1,20,14,1,.31,.04,energy*1.68)
            glow(x,y-3,z+1.2,7,11,1,.77,.34,energy*2.05)
            glow(x,y-8,z-2,9,21,1,.30,.016,energy*.82)
            for h in range(6):
                age=(t+h*1.52+j*.811)%9
                if t-age<0 or t-age>30:continue
                b=at('Birth','jet'+str(j),t-age)
                life=age/9;fade=sin(pi*life)**.65
                q['spark'].append((b.x+sin(j+h*2)*life*4,b.y-1-16*life,b.z-.3,1.2,9-6*life,.13*sin(h),1.,.55,.08,fade*.65))
            base=at('Birth','jet'+str(j),45)
            glow(base.x,base.y,6,43,24,1,.44,.06,wash*.41*_smooth((t-6)/15))
        for i in range(56):
            angle=tau*i/56+rand.uniform(-.14,.14);birth=rand.uniform(13.,30.);life=rand.uniform(15.,28.)
            f=(t-birth)/life;radius=rand.uniform(48.,78.);diameter=rand.uniform(19.,39.)
            if 0<f<1:
                rad=18+(radius-18)*(1-(1-f)**2)
                x=3+cos(angle)*rad;y=4+sin(angle)*rad*.58+f*f*10
                dust((x,y,94. if sin(angle)<-.3 else 11.),'dust',diameter*(.54+f),.66*sin(pi*f)**1.35,angle+f,(.61,.45,.29))
        for i in range(64):
            angle=rand.random()*tau;birth=rand.uniform(17.,27.);life=rand.uniform(8.,19.)
            f=(t-birth)/life;r=rand.uniform(39.,77.);size=rand.uniform(.8,2.)
            if 0<f<1:
                rad=18+(r-18)*(1-(1-f)**2)
                q['debris'].append((4+cos(angle)*rad,4+sin(angle)*rad*.62+36*f*(1-f),86,size,size*1.5,angle+f,.82,.58,.34,(1-f)*.55))
    if barracks and not hide and (live or drop or hit):
        # Stand Work carries the door, the work lamp and the two roof vent sockets.
        f=t%75 if live else 0.
        gain=1. if live else _smooth((t-45.)/15.) if drop else 1.-_smooth(t/8.)
        lamp=gain*_at(setup['worklight'],f)
        v=at('Idle','entry',f)
        loc=(v.x,v.y+1,v.z+6)
        glow(v.x,v.y+2,v.z+6,23.,12.,1.,.65,.28,lamp*.34)
        glow(v.x,v.y+2,v.z+6.2,13.,4.,1.,.84,.56,lamp*.46)
        v=at('Idle','beacon',f)
        level=gain*max(.0,(.5+.5*cos(f*tau/25.))**5)
        glow(v.x,v.y,v.z+1,10.,10.,1.,.04,.01,.82*level)
        glow(v.x,v.y,v.z+1.2,3.1,3.2,1.,.30,.05,1.85*level)
        if live:
            for j in range(2):
                for i,start in enumerate(setup['puffs']):
                    age=(f-start)%75
                    if age>=23.:continue
                    u=age/23.;v=at('Idle','vent'+str(j),start)
                    size=5.+12.*u
                    # A short pulse of pale exhaust, separate from damage soot.
                    x=v.x+u*(3.3+1.6*cos(i*3.2+j))
                    y=v.y+u*(13.0+3*sin(i*2.13+j))
                    dust((x,y,v.z+5+u*9),'vapor',size,.22*sin(pi*u)**1.6,i*1.19+u,(.74,.83,.9))

    if factory and not hide and (live or drop or hit):
        # Native Stand Work lights, vents and arc emitters use the same 100-frame clock.
        f=t%100. if live else 0.
        gain=1. if live else _smooth((t-45.)/15.) if drop else 1.-_smooth(t/9.)
        socket=at('Idle','core',f)
        lamp=_at(setup['core'],f)*.46*gain
        loc=(socket.x,socket.y,socket.z+8.)
        glow(socket.x,socket.y,socket.z+4.,33,18,1.,.39,.05,lamp*.37)
        for j in range(2):
            pos=at('Idle','entry'+str(j),f)
            light=_at(setup['entry'][j],f)*gain
            glow(pos.x,pos.y,pos.z+3,21.,15.,1.,.53,.1,light*.38)
            pos=at('Idle','corner'+str(j),f)
            light=_at(setup['corner'][j],f)*gain
            glow(pos.x,pos.y,pos.z+1,16.,10.,1.,.5,.1,light*.38)
            glow(pos.x,pos.y,pos.z+1.1,4.,3.,1.,.8,.3,light*.96)
            if live:
                v=at('Idle','flash'+str(j),f)
                flash=_at(setup['flash'][j],f)/8.*(.24+.76*(.5+.5*cos(f*1.69+j))**3)
                glow(v.x,v.y,v.z+4.,22,17,1.,.49,.11,flash*1.12)
                glow(v.x,v.y,v.z+4.5,8,6,1.,.84,.53,flash*2.03)
        if live:
            for j,start in enumerate(setup['sparks']):
                u=((f-start)%100.)/(12+j%9)
                if u>=1: continue
                v=at('Idle','welder',start)
                dx=sin(2.4*j)*(5+j%11)
                x=v.x+dx*u;y=v.y+(26+j%7*4)*u*(1-u)-9*u*u
                glow(x,y,v.z+5+u*12.,1.4,3.1,1.,.54,.12,(1.-u)**.75,dx*.07)
            for i,start in enumerate(setup['puffs']):
                u=((f-start)%100.)/(19+i%7)
                if u>=1:continue
                v=at('Idle','vent',start)
                x=v.x+u*(5.6+2.3*cos(i*1.3));y=v.y+u*(14.+4*sin(i*1.64))
                dust((x,y,v.z+4+u*12.),'vapor',5+16*u,.17*sin(pi*u)**1.6,i*1.17+u,(.74,.79,.83))

    if not (barracks or factory or tower) and not hide and (live or drop or hit and t<25):
        # Three beacon sockets. Keep the phase at both ends of the Idle loop.
        ft=(t%200 if live else t-60 if drop else t)
        track='Birth' if drop else 'Idle';frame=t if not hit else 0.
        for j in range(3):
            v=at(track,'beacon'+str(j),frame);p=_at(setup['red'],ft%50)
            p*=_smooth((t-24)/14) if drop else 1.-_smooth(t/14) if hit else 1.
            glow(v.x,v.y,v.z+3,11,10,1,.025,.008,p*.95)
            glow(v.x,v.y,v.z+3.5,3.8,3.6,1,.25,.09,p*2.)
    if live and not hide and not (barracks or factory or tower):
        # Native work-start opens the deck. The work phase has two flash emitters.
        v=at('Idle','deck',t)
        lamp=_at(setup['worklight'],t)*_smooth(t/6.)
        loc=(v.x,v.y+4,v.z+7)
        ramp=_smooth((t-4.)/26.)*(1.-_smooth((t-147.)/43.))
        glow(v.x,v.y+2,v.z+8,38,25,1.,.32,.04,ramp*.29+lamp*.27)
        glow(v.x,v.y+3,v.z+9,24,14,1.,.47,.12,ramp*.19+lamp*.42)
        for j in (0,1):
            v=at('Idle','flash'+str(j),t)
            pulse=_at(setup['flash'][j],t)/8*(.22+.78*(.5+.5*cos(t*1.47+j))**3)
            glow(v.x,v.y,v.z+9,21,18,1,.52,.12,pulse*1.06)
            glow(v.x,v.y,v.z+9,9,5,1.,.83,.51,pulse*2.12)
        for i,(time,life) in enumerate(setup['embers']):
            u=(t-time)/life
            if 0<=u<1:
                v=at('Idle','bay',time)
                d=4+7*sin(i*17);angle=i*2.4
                x=v.x+cos(angle)*u*d-4*u;y=v.y+u*(1-u)*(29.+i%6*6)-3*u*u
                glow(x,y,v.z+8,1.38,3.5,1,.56,.13,.97*(1-u),.23*sin(i))
    if not hide and hit:
        # Two local flashes followed by the central break. All timing is local to the preview.
        for j,(x,y,start,w) in enumerate([(27,16,0,32),(-20,11,19.8,43),(6,31,28.8,110),(-16,42,31,72),(24,22,32,76),(3,6,33.5,62)]):
            f=(t-start)/(16 if j<2 else 23)
            if 0<=f<1:
                gain=1-_smooth((f-.47)/.53);u=min(1.,.44+3.4*f)
                fire(x+5*f,y+f*20,172+j*.4,w*u,w*u*1.14,.75*j+.32*f,f*45,1.03,gain)
                glow(x,y,179,w*1.35,w,1,.23,.025,gain*(1-f)**2*.95)
        f=t-29.
        if 0<=f<9:
            glow(4,31,188,152,135,1,.57,.13,(1-f/9)**2*2.1)
            glow(4,32,189,186,9,1,.84,.53,(1-f/9)**3)
        for j in range(62):
            angle=rand.random()*tau;u=(f-rand.uniform(-1.,4.))/rand.uniform(12.,24.)
            end=rand.uniform(40.,95.);lift=rand.uniform(36,112)
            if 0<=u<1:
                rad=8.+(end-8.)*(1-(1-u)**2)
                x=3+cos(angle)*rad;y=27+sin(angle)*rad*.7+lift*u*(1-u)-21*u
                if j%4:q['spark'].append((x,y,190+j*.02,1.25,4+11*(1-u),angle-pi/2,1,.39,.042,(1-u)**.76*1.48))
                else:dust((x,y,181+j*.04),'fragments',4+3*sin(j),1-_smooth((u-.65)*3),angle+u*7,(.13,.12,.11))
        for j in range(25):
            angle=tau*j/25.;u=(f-j%5)/(18+j%9)
            if 0<=u<1:
                rad=12+50*(1-(1-u)**2)
                dust((5.+cos(angle)*rad,21+sin(angle)*rad*.68+u*17,162+j*.032),'dust',29+27*u,.77*sin(pi*u)**1.3,angle+u,(.30,.24,.20))
    if not hide and damage:
        f=t%60;fade=_smooth((t-29)/9) if hit else 1.
        fires=[(-11,8,.98),(20,22,.73),(-25,26,.55)] if factory else [(2,19,.98),(-17,6,.57),(19,11,.67)]
        for j,(x,y,sz) in enumerate(fires):
            ph=f/60*tau+j*2.;flick=.73+.17*sin(ph*7)+.1*cos(ph*13)
            glow(x,y,145,29*sz,21*sz,1,.17,.012,flick*.83*fade)
            for n in range(3):
                u=(f/20+j*.23+n/3)%1;w=(13+9*u)*sz
                fire(x+sz*2*sin(ph*3+n*2),y+sz*12*u,146+n*.12,w,w*(1.2+u*.75),.19*sin(ph*4+n),6+24*u,1.55,.91*sin(pi*u)**.85*fade)
            for n in range(8):
                u=(f/60+j*.17+n/8)%1
                q['soot'].append((x+sz*(sin(ph*2+n*3)*u*5+12*u*u),y+sz*(9+53*u),154.+n*.027,
                    (21+22*u)*sz,(26+34*u)*sz,n*2.34+u*1.65,.27,.265,.26,.65*sin(pi*u)**1.4*fade))
            for n in range(4):
                u=(f/30+n/4+j*.235)%1
                glow(x+4*cos(ph*4+n)+u*6,y+sz*(2+23*u),155,1.4,2.6,1,.33,.035,.94*sin(pi*u)**2*fade,-.37)
    if tower:
        from mathutils import Quaternion
        # The original base, grid origin and shadow remain fixed at all headings.
        ob=S[rec['towerBody']];hub=rig.pose.bones['Ref_TurretZ']
        selection=_clip(k)
        mirrored=bool(selection.get('mirror',False))
        if cmd=='Attack':
            azimuth=atan2(-basis[0][1],basis[0][0])
            theta=selection['azimuth']
            hub.rotation_quaternion=Quaternion((0.,0.,1.),(-theta if mirrored else theta)-azimuth)
            hub.scale=(1.,-1. if mirrored else 1.,1.)
        elif cmd=='Source/Attack':
            # Raw and directed attack share one Action, so undo only the preview orientation.
            base=a['pose']['Ref_TurretZ']
            hub.rotation_quaternion=base[1];hub.scale=base[2]
        normal=ob.modifiers['塔顶镜像法向']
        if normal.show_viewport!=mirrored or normal.show_render!=mirrored:
            normal.show_viewport=mirrored;normal.show_render=mirrored
        site=S[rec['construction']];work=cmd=='Birth'
        site.data.shape_keys.eval_time=2.5*t if work else 0.
        level=ob.active_material.node_tree.nodes['Construction floor'].inputs[1]
        threshold=-.005-2.*_smooth((t-135.)/24.) if work else -10.
        if abs(level.default_value-threshold)>.00001:level.default_value=threshold
        if work:
            S[rec['shadow']].active_material.node_tree.nodes['SA Ground Opacity'].inputs[1].default_value=_smooth(t/99.)
        if work and not hide:
            gate=_smooth((t-9)/13)*(1-_smooth((t-125)/18))
            deploy=_smooth((t-8)/20)*(1-_smooth((t-123)/24))
            h=deploy*(.32+.31*_smooth((t-31.)/27)+.44*_smooth((t-80.)/29))
            def weld(j):
                a=j*pi*.5
                x=.58-.355*deploy;y=.575
                return basis@Vector((x*cos(a)-y*sin(a),x*sin(a)+y*cos(a),.19+h))+Vector((0,0,center.z/scale))
            for j in range(4):
                v=weld(j);pulse=gate*max(0.,sin(t*.31+j*1.61))**2
                glow(v.x,v.y,v.z+1,12,10,1.,.52,.11,pulse*.85)
                glow(v.x,v.y,v.z+2,4.6,3.5,1.,.86,.43,pulse*1.45)
                if pulse>.01:
                    for n in range(5):
                        u=(t/9+n*.203+j*.43)%1
                        dx=cos(n*5.72+j*2.)*u*10.
                        dy=18*u*(1-u)-u*u*12
                        q['spark'].append((v.x+dx,v.y+dy,v.z+4.,1.1,2.6,dx*.08,1.,.55,.14,pulse*(1-u)))
            v=weld(int(t/13)%4);loc=(v.x,v.y,v.z+6.)
            lamp=gate*(.35+.24*cos(2.1*t))
        if not hide and (hit or wreck):
            # Smaller radius for the tower footprint. Damage stays on this cell.
            for tag,batch in q.items():
                offset=10.*(1-_smooth((t-31.)/15.)) if hit else 0.
                q[tag]=[(x*.66,y*.72+offset,z,w*.73,h*.78,*rest) for x,y,z,w,h,*rest in batch]

    l=S[rec['portLamp']];l.location=Vector(loc)*scale;l.data.energy=lamp*1.4*scale*scale
    bias={'vapor':.02,'glow':.01,'flame':.012,'soot':.016,'debris':.015,'spark':.017,'dust':.024,'fragments':.019}
    for tag,ob in fx.items():
        if q[tag] or ob.get('hasFx',True):
            batch=[(x*scale,y*scale,z*scale+bias[tag]*i,w*scale,h*scale,*tint) for i,(x,y,z,w,h,*tint) in enumerate(q[tag])]
            _set_batch(ob,batch,setup['counts'][tag])
            ob['hasFx']=bool(q[tag])
    if cells:
        import numpy as np
        me=fx['flame'].data
        uv=np.zeros((setup['counts']['flame'],4,2),dtype=np.float32)
        for j,i in enumerate(cells):
            x=i%8*.125;y=(7-i//8)*.125
            uv[j]=[(x+.001,y+.001),(x+.124,y+.001),(x+.124,y+.124),(x+.001,y+.124)]
        me.uv_layers[0].data.foreach_set('uv',uv.ravel());me.update()



def _hq_cycle(k):
    from math import sin,cos,tau,pi
    import random
    data=_data()['hqCycle'];rec=_info(k)[0];st=_state(k)
    act=st['seq'][st['index']]['action'];f=st['frame']
    rig=_rig(k);s=bpy.context.scene
    wreck=act in ('DestroyFX','Death')
    if rig.get('sa_wreck')!=int(wreck):
        rig['sa_wreck']=int(wreck);rig.update_tag()
    if wreck:
        sh=s.objects[rec['shadow']]
        sh.active_material.node_tree.nodes['SA Ground Opacity'].inputs[1].default_value=.65
    fx={a:s.objects[v] for a,v in rec['ambient'].items()}
    hide=s.sa_view.solo and _info(s.sa_view.unit)[0]['root']!=rec['root']
    emit={n:[] for n in fx}
    tiles=[]
    def flare(x,y,z,w,h,r,g,b,a,theta=0):
        emit['glow'].append((x,y,z,w,h,theta,r,g,b,a))
    def flame(x,y,z,w,h,theta,u,gain,op):
        emit['flame'].append((x,y,z,w,h,theta,gain,gain*.91,gain*.81,op))
        tiles.append(min(47,max(0,int(u))))
    # The project maps Idle and the original production preview to the same Ex1 action.
    work=act in ('Idle','Source/Stand Work') and not hide
    still=act=='Source/Stand' and not hide
    native=data['stand']
    prod=data['work']
    t=f%prod['frames'] if work else f%native['frames']
    for mat,node,base in rec['workEmission']:
        emission=bpy.data.materials[mat].node_tree.nodes[node].inputs['Emission Strength']
        strength=base*_at(prod['emission'],t)/prod['base'] if work else base
        if abs(emission.default_value-strength)>1.e-6:emission.default_value=strength
    power=bpy.data.materials[rec['workHalo']].node_tree.nodes['Production flare'].inputs['Strength']
    gain=_at(prod['glare'],t) if work else 0.
    if abs(power.default_value-gain)>1.e-6:power.default_value=gain
    if work or still:
        from mathutils import Vector
        from math import exp,atan2
        space=fx['marker'].parent.matrix_world.inverted_safe() @ rig.matrix_world
        scale=space.to_scale().x
        unit=rig.matrix_world.to_scale().x
        for i,label in enumerate(('standLamp','apronLamp')):
            ob=s.objects[rec[label]]
            lamp=ob.data
            cfg=prod['lamps'][i]
            near=unit*cfg['near']
            lamp.shadow_soft_size=near
            lamp.cutoff_distance=unit*cfg['far']
            intensity=_at(cfg['keys'],t) if work else (_at(native['doorIntensity'],t) if i==0 else 0.)
            lamp.energy=cfg['gain']*4*pi*near*near*intensity
            ob.location=space @ Vector(cfg['point'])
        def envelope(seq,u,mid=.5):
            a,b,c=seq
            return a+(b-a)*u/mid if u<mid else b+(c-b)*(u-mid)/(1.-mid)
        for joint in native['markers']:
            x,y,z=space @ Vector(joint)
            period=native['markerPeriod']
            age=(t+period*.25)%period
            while age<native['markerLife']:
                u=age/native['markerLife']
                w=scale*envelope(native['markerSize'],u)
                opacity=envelope(native['markerAlpha'],u)
                emit['marker'].append((x,y,z,w,w,0,1,1,1,opacity))
                age+=period
        if work:
            for typ in ('flash','sparks'):
                cfg=prod[typ]
                for start,duration,sizes,trail in cfg['events']:
                    age=(t-start)%prod['frames']
                    if age>=duration:continue
                    u=age/duration
                    pos=space @ Vector(_at(trail,age))
                    size=scale*envelope(sizes,u,cfg['sizeMid'])
                    rgb=[envelope(c,u,cfg['colorMid'])for c in cfg['rgb']]
                    opacity=envelope(cfg['alpha'],u,cfg['alphaMid'])
                    if typ=='flash':
                        flare(*pos,size,size,*rgb,opacity)
                    else:
                        # A short stretched particle, integrated in model space before projection.
                        prev=space @ Vector(_at(trail,max(0.,age-cfg['tail'])))
                        delta=pos-prev
                        theta=atan2(-delta.x,delta.y)
                        length=delta.xy.length
                        width=max(.6,size*1.9)
                        height=max(width,length+size)
                        flare(*((pos+prev)*.5),width,height,*rgb,opacity*2.5,theta)
        else:
            origin=Vector(native['vent'])
            for start,duration,speed,ray,w0,w1,r0,r1,alpha in native['bursts']:
                age=(t-start)%native['frames']
                while age<duration:
                    u=min(1.,age/duration/native['fade'])
                    dist=speed*(1.-exp(-native['drag']*age/30.))/native['drag']
                    x,y,z=space @ (origin+Vector(ray)*dist)
                    size=scale*(w0+(w1-w0)*u)
                    rgb=[a+(b-a)*u for a,b in zip(native['startRGB'],native['endRGB'])]
                    emit['vapor'].append((x,y,z,size,size,r0+(r1-r0)*u,*rgb,alpha*(1.-u)))
                    age+=native['frames']
    else:
        for name in ('standLamp','apronLamp'):s.objects[rec[name]].data.energy=0.
    if wreck and not hide:
        t=(f-36 if act=='DestroyFX' else f)%60
        # Slow, staggered secondary burn on the damaged upper deck. Each path
        # wraps to the same position with zero opacity at particle birth/death.
        for j,(x,y,size) in enumerate([(-17,5,1.),(10,-7,.72),(20,9,.54)]):
            z=138+j*4
            q=t/60*tau+j*2.4
            pul=.68+.19*sin(7*q)+.12*cos(13*q)
            flare(x,y,z,28*size,21*size,1,.19,.018,pul*.78)
            flare(x-1,y+1,z+.1,12*size,6*size,1,.46,.06,pul*.68)
            for n in range(3):
                u=(t/20+j*.21+n/3)%1
                w=(12+10*u)*size
                flame(x+size*(2*sin(q*3+n*2)+u*1.7),y+size*(3+u*11),z+.15+n*.02,
                      w,w*(1.05+u*.75),.19*sin(q*4+n),6+24*u,1.65, .80*sin(pi*u)**.8)
            for n in range(7):
                u=(t/60+n/7+j*.17)%1
                a=sin(pi*u)**1.38*(.65 if j==0 else .53)
                w=(19+25*u)*size
                emit['soot'].append((x+size*(sin(q*2+n*3)*u*5+11*u*u),y+size*(7+43*u),
                                     z+.4+.027*n,w,w*1.35,n*2.34+u*1.65,.30,.30,.33,a))
            for n in range(4):
                u=(t/30+n/4+j*.235)%1
                flare(x+3*cos(q*4+n)+u*8,y+size*(2+22*u),z+1,1.3,2.5,1,.32,.035,.75*sin(pi*u)**2,-.37)
    if act=='DestroyFX' and not hide and f<36:
        if s.get('onlyBlast',False):
            emit={n:[] for n in fx};tiles=[]
        # Blast sheet, hot core and moving debris on their own draw layer.
        t=f;rand=random.Random(240128)
        for j,(x,y,start,w) in enumerate([(0,3,-2,119),(-33,6,1,81),(30,-8,2,78),(-8,-23,3,77),(11,26,4,74),(-20,12,7,58),(24,7,10,46)]):
            u=(t-start)/25
            if 0<=u<1:
                v=min(1,.43+3.2*u);a=(1-_smooth((u-.42)/.58))
                flame(x,y+20*u,186+j*.3,w*v,w*v*1.10,.23*j+.3*u,44*u,1.08,a)
                flare(x,y,191+.07*j,1.26*w,1.32*w,1,.19,.015,a*.68*(1-u)**2)
        fade=1-_smooth((t-1)/8)
        flare(-2,3,193,186,151,1,.65,.25,fade*1.6)
        flare(-2,4,194,171,8,1,.8,.46,fade*.72)
        for i in range(28):
            a=tau*i/28+rand.uniform(-.18,.18);u=(t-rand.uniform(-1,5))/rand.uniform(21,32)
            m=rand.uniform(.65,1.06);w=rand.uniform(25,52)
            if 0<=u<1:
                d=(17+55*(1-(1-u)**2))*m
                opacity=_smooth(u/.17)*(1-_smooth((u-.32)/.68))*.86
                emit['blastDust'].append((cos(a)*d+7*u,sin(a)*d*.76+u*21,180+.11*i,
                                           w*(.52+u),w*(.56+u),a+u*1.65,.52,.40,.32,opacity))
        for i in range(4):
            u=(t-9-i)/27
            if 0<=u<1:
                emit['blastDust'].append(((-24+i*15)+8*u,12+46*u,181+i*.1,28+u*23,42+u*23,i+u,.25,.22,.21,.59*sin(pi*u)))
        for i in range(78):
            a=tau*i*.61803;u=(t-rand.uniform(-1,6))/rand.uniform(11,26);m=rand.uniform(.55,1.0)
            if 0<=u<1:
                d=13+96*(1-(1-u)**2)*m
                x,y=cos(a)*d,sin(a)*d*.72+u*(1-u)*65*m
                if i%4:
                    emit['ejecta'].append((x,y,197+i*.016,1.1+1.9*m,3+13*m*(1-u),a-pi/2,1,.25+.48*(1-u),.07,1.5*(1-u)**.75))
                else:
                    emit['fragments'].append((x,y,197+i*.016,4.2*m,8*m,a+u*7,.1,.08,.066,(1-_smooth((u-.66)/.34))))
    for n,o in fx.items():
        if emit[n] or o.get('hasFx',True):
            _set_batch(o,emit[n],data['counts'][n])
            o['hasFx']=bool(emit[n])
    if tiles:
        import numpy as np
        me=fx['flame'].data
        uv=np.zeros((data['counts']['flame'],4,2),dtype=np.float32)
        for i,idx in enumerate(tiles):
            a=(idx%8)/8.;b=(7-idx//8)/8.
            uv[i]=[(a+.001,b+.001),(a+.124,b+.001),(a+.124,b+.124),(a+.001,b+.124)]
        me.uv_layers[0].data.foreach_set('uv',uv.ravel());me.update()


def _redraw():
    if bpy.app.background:return
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type=='VIEW_3D': a.tag_redraw()

def _sync(keys):
    now=time.perf_counter()
    for k in keys:
        _FX_RELEASE.pop(k,None)
        _apply(k);_TIMES[k]=now
    _redraw()
    if not bpy.app.background and any(st['playing'] for st in _RUNNING.values()) and not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick,first_interval=.012)

def _move(k,dt):
    st=_state(k)
    while dt>0:
        cmd=st['seq'][st['index']];clip=_lookup(k,cmd)
        frames=clip['end']-clip['start']
        n=st['frame']+dt*clip['fps']
        if n+1e-7<frames:st['frame']=n;return
        if cmd['mode']=='loop':
            _body_cycles(st,int(max(n,frames)//frames))
            st['tail_done']=True;st['frame']=max(n,frames)%frames;return
        if st['index']+1<len(st['seq']):
            st['index']+=1;st['tail_done']=False;st['frame']=0.;dt=max(0.,(n-frames)/clip['fps'])
        elif cmd['mode']=='hold':
            st.update(frame=float(frames),playing=False);return
        else:
            if 'overlay' in clip:st.update(frame=float(frames),playing=False);return
            st.update(frame=0.,playing=False);return

def _tick():
    if not bpy.context.scene or 'sa_manifest' not in bpy.context.scene:return None
    _data()
    now=time.perf_counter()
    for k,st in list(_RUNNING.items()):
        if st['playing']:
            try:
                if _rig(k).mode!='OBJECT':st['playing']=False;continue
                _move(k,(now-_TIMES[k])*st['speed']);_TIMES[k]=now
                if not st['playing'] and st['seq'][st['index']]['action']=='Attack' and st['seq'][st['index']]['mode']=='hold' and _info(k)[1].get('attackLook',{}).get('tail'):
                    _FX_RELEASE[k]=0.
                _apply(k)
            except Exception:
                st['playing']=False
                import traceback;traceback.print_exc()
    _redraw()
    for k in tuple(_FX_RELEASE):
        if k not in _RUNNING or _RUNNING[k]['playing']:
            _FX_RELEASE.pop(k,None);continue
        if now<=_TIMES[k]:continue
        try:
            _FX_RELEASE[k]+=(now-_TIMES[k])*_RUNNING[k]['speed']*_clip(k)['fps']
            _TIMES[k]=now;_apply(k)
            if _FX_RELEASE[k]>=_info(k)[1]['attackLook']['tail']:_FX_RELEASE.pop(k,None)
        except Exception:
            _FX_RELEASE.pop(k,None)
            import traceback;traceback.print_exc()
    return 1/60 if _FX_RELEASE or any(x['playing'] for x in _RUNNING.values()) else None

def play_sequence(keys,commands):
    keys=_keys(keys)
    seq=[_command(**cmd) for cmd in commands]
    if not seq or any(cmd['mode']!='once' for cmd in seq[:-1]):raise ValueError('串联时只有最后一段允许循环或留末帧')
    per_instance={k:[dict(x) for x in seq]for k in keys}
    for k,commands in per_instance.items():
        for cmd in commands:_lookup(k,cmd)
    for k,commands in per_instance.items():
        _use_commands(k,commands,True)
    _sync(keys)

def play(keys,action,mode='once',direction='',cast=None):
    cmd=_command(action,mode,direction,cast)
    seq=[cmd]
    if mode=='once' and action=='Birth':seq.append(loop('Idle'))
    if mode=='once' and action=='DestroyFX':seq.append(loop('Death'))
    play_sequence(keys,seq)

def pause(keys):
    keys=_keys(keys)
    for k in keys:_state(k)['playing']=False
    _sync(keys)

def resume(keys):
    keys=_keys(keys)
    for k in keys:_state(k)['playing']=True
    _sync(keys)

def replay(keys):
    keys=_keys(keys)
    for k in keys:_state(k).update(index=0,cycles=0,tail_done=False,frame=0.,playing=True)
    _sync(keys)

def rewind(keys):
    keys=_keys(keys)
    for k in keys:_state(k).update(index=0,cycles=0,tail_done=False,frame=0.,playing=False)
    _sync(keys)

def speed(keys,value):
    keys=_keys(keys)
    if not (0.05<=value<=4):raise ValueError('倍率范围 0.05–4')
    for k in keys:_state(k)['speed']=float(value)
    _sync(keys)

def seek(keys,progress):
    keys=_keys(keys)
    if not (0<=progress<=1):raise ValueError('进度范围 0–1')
    for k in keys:
        c=_clip(k);_state(k).update(playing=False,frame=progress*(c['end']-c['start']))
    _sync(keys)

def frame(keys,value):
    keys=_keys(keys)
    for k in keys:
        c=_clip(k)
        if not (0<=value<=c['end']-c['start']):raise ValueError('超出当前片段')
    for k in keys:_state(k).update(playing=False,frame=float(value))
    _sync(keys)

def step(keys,delta=1):
    keys=_keys(keys)
    if int(delta)!=delta:raise ValueError('请输入整数帧')
    for k in keys:
        st=_state(k);st['playing']=False;st['frame']=float(round(st['frame']))
        for i in range(abs(int(delta))):
            c=_clip(k);end=c['end']-c['start'];cmd=st['seq'][st['index']]
            if delta>0:
                if st['frame']+1<end:st['frame']+=1
                elif st['index']+1<len(st['seq']):st['index']+=1;st['tail_done']=False;st['frame']=0.
                elif cmd['mode']=='loop':_body_cycles(st,1);st['tail_done']=True;st['frame']=0.
                else:st['frame']=float(end)
            elif st['frame']>=1:st['frame']-=1
            elif st['index']>0:
                st['index']-=1;c=_clip(k);st['frame']=float(c['end']-c['start']-1)
            elif cmd['mode']=='loop':_body_cycles(st,-1);st['frame']=float(end-1)
    _sync(keys)

def camp(keys,color):
    if color not in ('blue','red'):raise ValueError('blue / red')
    ctrl,mod=controls();changes={}
    for k in _keys(keys):
        obj=bpy.context.scene.objects[_info(k)[0]['root']]
        if obj.get('combat_key'):
            if obj.get('mineral'):continue
            obj['unit_red']=color=='red';obj.update_tag();continue
        sid=team_socket(obj);enemy=(color=='red')!=k.startswith('red/')
        if sid in changes and changes[sid]!=enemy:raise ValueError('上下阵营必须互为对方')
        changes[sid]=enemy
    for sid,value in changes.items():mod[sid]=value
    ctrl.update_tag();_redraw()

def zoom(value):
    if not (.5<=value<=3):raise ValueError('镜头范围 0.5–3')
    bpy.context.scene.building_view.zoom=value
    _redraw()

# Panel and public Python entry point share one sampler.
def _items(token,entries):
    if token not in _MENU:_MENU[token]=entries
    return _MENU[token]

def _instance_items(self,ctx):
    if not ctx or not ctx.scene or 'sa_manifest' not in ctx.scene:return []
    return _items('instances',[(k,rec['label'],k) for k,rec in _data()['instances'].items()])

def _choices(k):
    return [(a,c.get('direction',''),c.get('cast')) for a,clips in _behaviors(_info(k)[1]).items() for c in clips]

def _action_items(self,ctx):
    k=self.get('sa_instance')
    if not k:return []
    if not ctx or not ctx.scene or 'sa_manifest' not in ctx.scene:return []
    if 'clip'+k in _MENU:return _MENU['clip'+k]
    names={'Birth':'出生','Idle':'空闲','Move':'移动','Attack':'普攻','Death':'死亡','Cast':'施法','Mine':'采矿'}
    if _info(k)[0].get('ambient'):names.update(Death='废墟',DestroyFX='摧毁特效')
    if _info(k)[0].get('portFx'):names.update(Death='废墟',DestroyFX='摧毁')
    items=[]
    for i,(a,d,c) in enumerate(_choices(k)):
        label=('原片 · '+a[7:] if a.startswith('Source/') else names.get(a,a)+'  '+a)
        label+=(' · '+str(c) if c is not None else '')+(' · '+d if d else '')
        items.append((str(i),label,a))
    return _items('clip'+k,items)

def mineral(key,appearance_id):
    # Accept the previous mineral group keys as selection aliases only.
    side=key.split('/')[0];model=str(appearance_id)
    dest=side+'/'+model
    rec=_data()['instances'].get(dest)
    if not rec or not rec.get('mineral') or key not in (rec['legacyGroup'],dest) and _data()['instances'].get(key,{}).get('legacyGroup')!=rec['legacyGroup']:
        raise ValueError('外观与注册矿位不符')
    _pick_instance(bpy.context.scene.sa_view,side,model)
    return dest

def _targets(s):
    v=s.sa_view;k=v.unit
    if v.pair:
        return [b for b in instances() if _info(b)[0]['variant']==_info(k)[0]['variant']]
    return [k]

def _filter(self,ctx):
    scene=ctx.scene
    if not scene or 'sa_manifest' not in scene:return
    prior=json.loads(scene.get('sa_hidden','[]'))
    for name in prior:
        ob=ctx.view_layer.objects.get(name)
        if ob:ob.hide_set(False)
    hidden=[]
    if self.solo:
        active=_info(self.unit)[0]['root']
        for k,entry in _data()['instances'].items():
            if entry.get('combat') or entry['root']==active:continue
            rig=scene.objects[entry['rig']]
            for ob in list(rig.children)+[scene.objects[entry['shadow']]]:
                if ob.type=='MESH' and ob.name in ctx.view_layer.objects and not ob.hide_get():
                    ob.hide_set(True);hidden.append(ob.name)
    scene['sa_hidden']=json.dumps(hidden,ensure_ascii=False)
    if self.unit.startswith('red/') or self.pair:scene.building_view.versus=True
    # Picking a model never replaces its neighbours. Only the explicit solo mode filters them.
    selected=_info(self.unit)[0]['variant']
    for k,it in _data()['instances'].items():
        if it.get('combat'):
            ob=scene.objects[it['root']]
            hidden=bool(self.solo and it['variant']!=selected)
            if ob['solo_hide']!=hidden:
                ob['solo_hide']=hidden;ob.update_tag()
        if it.get('fxLayer'):_apply_fx(k)
        if it.get('ambient'):_hq_cycle(k)
        if it.get('portFx'):_starport(k)
    _redraw()

def _selected(self,ctx):
    _filter(self,ctx)

def _wide(settings,context):
    if not settings.versus and context and context.scene and 'sa_manifest' in context.scene:
        v=context.scene.sa_view
        if v.pair:v['pair']=False
        if v.unit.startswith('red/'):v.unit='blue/'+v.unit.split('/')[-1]
    if settings.versus and settings.zoom>1:
        settings.zoom=1

def _focus_object(obj,ctx):
    if 'sa_manifest' in ctx.scene:
        for k,r in _data()['instances'].items():
            if obj.name==r['root']:
                v=ctx.scene.sa_view
                if not v.unit or _info(v.unit)[0]['root']!=obj.name:
                    _pick_instance(v,k.split('/')[0] if r.get('combat') else ('red' if v.unit.startswith('red/') else 'blue'),k.split('/')[-1])
                break

def _ratio(self):
    return max(0.,min(100.,100.*status(self.unit)['progress'])) if self.unit else 0.

def _set_ratio(self,v):
    seek(_targets(bpy.context.scene),v/100.)

def _speed(self):
    return _state(self.unit)['speed'] if self.unit else 1.

def _set_speed(self,v):
    speed(_targets(bpy.context.scene),v)

_BUILDING_OPTIONS=tuple((k,n,'查看与调整'+n,i) for i,(k,n) in enumerate(zip(KEYS,('基地','防御塔','兵营','重工厂','星港'))))
_SIDE_OPTIONS=(('blue','下方','操作下方实例',0),('red','上方','操作上方实例',1))
def _building_get(self):
    return _models().index(self.unit.split('/')[-1]) if self.unit else 0

def _pick_instance(self,side,model):
    scene=bpy.context.scene
    target=side+'/'+model
    if target not in instances(): return
    if self.pair:self.pair=False
    self.unit=target
    ctx=bpy.context
    if self.solo or side=='red':ctx.view_layer.update()
    obj=ctx.view_layer.objects.get(_info(target)[0]['root'])
    if obj and ctx.mode=='OBJECT' and obj.visible_get() and not obj.hide_select:
        for old in ctx.selected_objects:
            if old!=obj:old.select_set(False)
        obj.select_set(True)
        ctx.view_layer.objects.active=obj
    _redraw()

def _building_set(self,value):
    side='red' if self.unit.startswith('red/') and bpy.context.scene.building_view.versus else 'blue'
    _pick_instance(self,side,_models()[value])

def _side_set(self,value):
    _pick_instance(self,_SIDE_OPTIONS[value][0],_models()[_building_get(self)])

# R5 controls use the live scene and instance state. No second cache of geometry or animation.
def _model_roots(sc):
    return [o for name in KEYS if (o:=sc.objects.get('Placement_'+name)) and o.get('grid_asset_id')]

def _tilt_all_get(self):
    sc=self.id_data
    roots=_model_roots(sc)
    if self.unit and _who(self).get('combat') and not _who(self).get('mineral'):return _unit_root(self).preview_tilt
    if not roots:return 48.
    return next((o.preview_tilt for o in roots if o.name=='Placement_'+self.building),roots[0].preview_tilt)

def _tilt_all_set(self,value):
    # Both sides share a placement root. One modifier update drives all corresponding rigs.
    ctrl,mod=controls()
    if not ctrl or not mod:return
    roots=_model_roots(self.id_data)
    targets=[ctrl.get(o.name+'.preview_tilt') for o in roots]
    if len(roots)!=len(KEYS) or not all(t and t in mod for t in targets):
        raise RuntimeError('模型倾角绑定不完整')
    for t in targets:mod[t]=float(value)
    for obj in self.id_data.objects:
        if obj.get('combat_key') and not obj.get('mineral'):obj.preview_tilt=float(value)
    ctrl.update_tag();_redraw()

def _selected_clip_items(self,ctx):
    if not ctx or not ctx.scene or 'sa_manifest' not in ctx.scene or not self.unit:return []
    k=self.unit
    if _unit_choices(self):return _unit_action_options(self)
    if 'modelMenu:'+k in _MENU:return _MENU['modelMenu:'+k]
    # Keep the identifiers stable even where display names are localized.
    items=[]
    for i,(a,d,c) in enumerate(_choices(k)):
        label=_action_items(_rig(k),ctx)[i][1]
        if not a.startswith('Source/'):label=label.replace('  '+a,'')
        ident=a+(':'+d if d else '')+(':'+str(c) if c is not None else '')
        items.append((ident,label,a,i))
    return _items('modelMenu:'+k,items)

def _clip_index(self):
    if not self.unit:return 0
    st=status(self.unit)
    if _unit_choices(self):return list(_unit_choices(self)).index(st['action'])
    key=st['action'],st['direction'],st['cast']
    return _choices(self.unit).index(key)

def _choose_clip(self,index):
    if _unit_choices(self):return _change_action(self,index)
    k=self.unit
    a,d,c=_choices(k)[index]
    cmd=hold(a,d,c)
    targets=_targets(self.id_data)
    for key in targets:_lookup(key,cmd)
    for key in targets:
        # Display the chosen start pose immediately, without starting other instances.
        _state(key).update(seq=[cmd],index=0,tail_done=False,frame=0.,playing=False)
        _rig(key).sa_action=str(_choices(key).index((a,d,c)))
    _sync(targets)

def _preview_clip(sc,mode):
    k=sc.sa_view.unit
    st=status(k);a,d,c=st['action'],st['direction'],st['cast']
    targets=_targets(sc)
    for name in targets:
        rig=_rig(name);rig.sa_mode=mode
        rig.sa_action=str(_choices(name).index((a,d,c)))
    # The two primary buttons never enqueue another clip. Explicit chains remain available.
    play_sequence(targets,[_command(a,mode,d,c)])

def _box_switch(box,owner,key,title):
    expanded=getattr(owner,key)
    box.prop(owner,key,text=title,icon='TRIA_DOWN' if expanded else 'TRIA_RIGHT',emboss=False)
    return expanded

def _motion_button(row,cmd,name,icon='NONE',active=False):
    row.operator('stararmy.motion',text=name,icon=icon,depress=active).cmd=cmd

def _draw_animation(layout,ctx):
    sc=ctx.scene;v=sc.sa_view;k=v.unit
    st=status(k);rec=_info(k)[0];both=sc.building_view.versus
    box=layout.box()
    row=box.row(align=True);row.scale_y=1.22
    row.prop(v,'building',text='模型',icon='MESH_ICOSPHERE' if rec.get('mineral') else 'ARMATURE_DATA' if rec.get('combat') else 'HOME')
    if both:
        row=box.row(align=True);row.prop(v,'side',expand=True)
        row.prop(v,'pair',text='同步',toggle=True,icon='LINKED')
    row=box.row(align=True);row.scale_y=1.16
    row.prop(v,'action',text='动作')
    if len(_unit_dir_items(v,ctx))>1:
        row=box.row(align=True);row.scale_y=1.12
        row.prop(v,'direction',text='朝向')
    if rec.get('worker'):
        root=sc.objects[rec['root']]
        row=box.row(align=True);row.prop(root,'sa_cargo',expand=True)
        if st['action'] in ('Idle','Move'):
            box.label(text='携物挂点  (%d, %d)  ·  %s' % (root['cargo_x'],root['cargo_y'],'前层' if root['cargo_front'] else '后层'))
        elif root.sa_cargo!='none':box.label(text='空闲、移动时显示携物')
    row=box.row(align=True);row.scale_y=1.24
    _motion_button(row,'single','单次','PLAY',st['playing'] and st['mode']=='hold')
    _motion_button(row,'loop','循环','FILE_REFRESH',st['playing'] and st['mode']=='loop')
    row=box.row(align=True)
    _motion_button(row,'rewind','','REW')
    _motion_button(row,'prev','','PREV_KEYFRAME')
    if st['playing']:_motion_button(row,'pause','暂停','PAUSE')
    else:_motion_button(row,'continue','继续','PLAY')
    _motion_button(row,'next','','NEXT_KEYFRAME')
    _motion_button(row,'replay','','FILE_REFRESH')
    row=box.row(align=True)
    row.prop(v,'progress',text='%d / %d 帧'%(min(st['length'],int(st['frame'])+1),st['length']),slider=True)
    row=box.row(align=True)
    row.prop(v,'rate',text='速度 ×')
    row.prop(v,'solo',text='单看',toggle=True,icon='HIDE_OFF')
    if 'overlay' in _clip(k):
        row=box.row(align=True)
        row.label(text='复用'+_ACTION_NAMES.get(st['body'],st['body'])+' · %d 帧'%(int(st['bodyFrame'])+1))
    if not rec.get('directionalTower') and (rec.get('fxLayer') or rec.get('portFx')) and st['action']=='Birth':
        box.prop(v,'birth_fx',text='降落特效',icon='LIGHT_SUN',toggle=True)

def _draw_one(layout,ctx,ctrl,mod):
    sc=ctx.scene;v=sc.sa_view
    obj=sc.objects[_info(v.unit)[0]['root']]
    box=layout.box()
    box.label(text='当前模型',icon='OBJECT_DATA')
    if obj.get('combat_key'):return _draw_unit(box,sc,v,obj)
    if obj.parent and obj.parent.get('map_cell_id'):
        cell=obj.parent
        title='注册单元格  %s'%cell['map_cell_id']
        row=box.row(align=True)
        row.operator(SelectGridModel.bl_idname,text=title,icon='RESTRICT_SELECT_OFF',depress=ctx.active_object==obj).key=obj.name
        row=box.row(align=True);row.prop(obj,'preview_size',text='尺寸倍率')
        row=box.row(align=True);row.prop(obj,'grid_x_px',text='X');row.prop(obj,'grid_y_px',text='Y')
        box.label(text='相对格心  ·  像素  X 向右  Y 向下')
        row=box.row(align=True)
        row.operator(RestoreBuildingPlacement.bl_idname,text='移至格心').center=True
        row.operator(RestoreBuildingPlacement.bl_idname,text='恢复本栋').key=obj.name
        if sc.building_view.versus:box.label(text='两侧共用尺寸和格内位置',icon='LINKED')
        if outside(obj):box.label(text='锚点已移出注册格',icon='ERROR')
        if pose_changed(obj):box.label(text='姿态已变，导出前需复核投影',icon='INFO')
    if _box_switch(box,v,'details','朝向与单栋换色'):
        box.prop(obj,'preview_heading',text='导出朝向 (°)')
        sid=team_socket(obj)
        if sid:
            red=bool(mod[sid])
            side=v.unit.startswith('red/')
            row=box.row(align=True)
            for enemy in [False,True]:
                op=row.operator(SetPreviewCamp.bl_idname,text=('红方' if enemy else '蓝方'),depress=enemy==(red!=side))
                op.key=obj.name;op.enemy=enemy!=side
        box.label(text='选中整栋后按 G 移动',icon='ORIENTATION_GLOBAL')

def _draw_global(layout,ctx,ctrl,mod):
    sc=ctx.scene;v=sc.sa_view;settings=sc.building_view
    roots=_model_roots(sc)
    box=layout.box()
    box.label(text='全部模型',icon='GROUP')
    camps=[bool(mod[team_socket(o)]) for o in roots if team_socket(o)]
    units=[o for o in sc.objects if o.get('combat_key')]
    camps.extend(bool(o['unit_red'])!=o['combat_key'].startswith('red/') for o in units if not o.get('mineral'))
    if camps:
        row=box.row(align=True)
        names=('下蓝上红','下红上蓝') if settings.versus else ('全部蓝方','全部红方')
        for red in (False,True):
            op=row.operator(SetPreviewCamp.bl_idname,text=names[int(red)],icon='COLLECTION_COLOR_01' if red else 'COLLECTION_COLOR_05',depress=all(c==red for c in camps))
            op.enemy=red
    row=box.split(factor=.75,align=True)
    same=len({round(o.preview_tilt,4) for o in roots+units if not o.get('mineral')})<=1
    row.prop(v,'tilt_all',text='统一倾角 (°)' if same else '倾角不同 (°)')
    _motion_button(row,'tilt48','48°')
    if ctrl.get('versus'):box.prop(settings,'versus',toggle=True,icon='MOD_MIRROR')
    if GRID_ERROR:box.label(text='坐标写出失败，检查目录权限',icon='ERROR')
    grid=bpy.data.collections.get(sc.get('grid_lines_name',''))
    if grid:box.prop(grid,'hide_viewport',text='显示六边格',icon='GRID',toggle=True,invert_checkbox=True)
    row=box.row(align=True)
    for z in (.5,1,1.5):_motion_button(row,'zoom'+str(z),'%g×'%z,active=abs(settings.zoom-z)<.001)
    camera=layout.box()
    camera.label(text='相机与保存',icon='CAMERA_DATA')
    camera.prop(settings,'focus')
    camera.prop(settings,'zoom')
    camera.operator(RestoreBuildingView.bl_idname)
    camera.label(text='Ctrl+S 同步格内坐标 JSON',icon='FILE_TICK')

# Combat units share playback with buildings. Only the placement root is editable.
_DIR_NAMES={'Up':'上','UpRight':'右上','Right':'右','DownRight':'右下','Down':'下','DownLeft':'左下','Left':'左','UpLeft':'左上'}
_ACTION_NAMES={'Idle':'空闲','Move':'移动','Attack':'普攻','Death':'死亡','Birth':'出生','Cast':'施法','Mine':'采矿'}
def _models():
    return tuple(k.split('/',1)[1] for k in instances() if k.startswith('blue/'))
def _model_options(self,ctx):
    if not ctx or not ctx.scene or 'sa_manifest' not in ctx.scene:return []
    if 'models' in _MENU:return _MENU['models']
    opts=[]
    for i,k in enumerate(_models()):
        rec=_info('blue/'+k)[0]
        label=ctx.scene.objects[rec['root']]['preview_label']
        opts.append((k,label,('矿点' if rec.get('mineral') else '采集单位' if rec.get('worker') else '作战单位' if rec.get('combat') else '建筑')+' · '+label,i))
    return _items('models',opts)
def _who(v):return _info(v.unit)[0]
def _unit_root(v):return v.id_data.objects[_who(v)['root']]
def _unit_choices(v):
    return _behaviors(_info(v.unit)[1]) if v.unit and (_who(v).get('combat') or _who(v).get('directionalTower')) else None
def _unit_dir_items(self,ctx):
    if not ctx or not ctx.scene or 'sa_manifest' not in ctx.scene:return []
    clips=_unit_choices(self)
    if not clips:return []
    action=status(self.unit)['action']
    name='dir:'+self.unit+'/'+action
    if name in _MENU:return _MENU[name]
    directions=list(dict.fromkeys(c['direction'] for c in clips[action] if c.get('direction')))
    return _items(name,[(d,_DIR_NAMES.get(d,d),d,i) for i,d in enumerate(directions)])
def _unit_dir_get(v):
    if not _unit_choices(v):return 0
    d=status(v.unit)['direction']
    return next((i for i,x in enumerate(_unit_dir_items(v,bpy.context))if x[0]==d),0)
def _set_dir(v,i):
    d=_unit_dir_items(v,bpy.context)[i][0]
    change_direction(_targets(v.id_data),d)
def change_direction(keys,d):
    keys=_keys(keys)
    pending=[]
    for k in keys:
        st=_state(k)
        cmd=st['seq'][st['index']]
        if not (_info(k)[0].get('combat') or _info(k)[0].get('directionalTower') and cmd['action']=='Attack'):raise ValueError('该模型不分方向')
        _lookup(k,dict(cmd,direction=d));pending.append((cmd,d))
    for cmd,d in pending:cmd['direction']=d
    _sync(keys)
def _unit_action_options(v):
    name='actions:'+v.unit
    if name in _MENU:return _MENU[name]
    if _who(v).get('directionalTower'):
        labels=dict(_ACTION_NAMES,Attack='攻击',Death='废墟',DestroyFX='摧毁')
        return _items(name,[(a,('原片 · '+a[7:] if a.startswith('Source/') else labels.get(a,a)),c[0]['source'],i) for i,(a,c) in enumerate(_unit_choices(v).items())])
    return _items(name,[(a,_ACTION_NAMES.get(a,a),c[0]['source'],i) for i,(a,c) in enumerate(_unit_choices(v).items())])
def _change_action(v,index):
    clips=_unit_choices(v)
    a=list(clips)[index];current=status(v.unit)['direction']
    if _who(v).get('directionalTower') and a=='Attack':current=_rig(v.unit).get('tower_dir','Down')
    choice=next((c for c in clips[a] if c.get('direction')==current),clips[a][0])
    group=_targets(v.id_data)
    for k in group:
        cmd=hold(a,choice.get('direction',''),choice.get('cast'))
        _lookup(k,cmd)
        _use_commands(k,[cmd],False)
    _sync(group)
def _unit_records(scene):
    rows={}
    for o in scene.objects:
        key=o.get('combat_key')
        if not key:continue
        x,y=offset_px(o);parent=o.parent
        if not parent or not parent.get('map_cell_id'):
            rows[key]={'error':'missing grid parent','object':o.name};continue
        center=list(parent['map_center_px'])
        rows[key]=dict(object=o.name,cellId=parent['map_cell_id'],q=parent['q'],k=parent['k'],cellCenterPx=center,
            offsetPx=[x,y],groundPointPx=[round(center[0]+x,4),round(center[1]+y,4)],anchor='groundProjection' if o.get('flight') else 'feet',
            size=round(o.scale.x,6),scaleXYZ=[round(v,6) for v in o.scale],headingDeg=round(degrees(o.rotation_euler.z),5),
            tiltDeg=round(o.preview_tilt,5),sourceGround=list(o['source_ground']),outsideCell=outside(o),
            shadowDiameterPx=round(o['shadow_diameter']*o.scale.x,4),team='neutral' if o.get('mineral') else 'red' if o['unit_red'] else 'blue',
            changedFromBase=(abs(x)+abs(y)+abs(o.rotation_euler.z)+abs(o.scale.x-1)+abs(o.preview_tilt-o['base_tilt']))>.0001)
    return rows

def _pose_unit(k,rec,app,st,c):
    # Sample source curves without moving the scene timeline, NLA or other instances.
    s=bpy.context.scene;S=s.objects;root=S[rec['root']]
    f=_body_time(st,c);dead=c.get('death',False)
    rig=S[rec['deathRig'] if dead else rec['rig']]
    pose=app['deathPose'] if dead else app['pose']
    idx={'location':0,'rotation_quaternion':1,'scale':2,'rotation_euler':3}
    if rig.get('sa_clip')!=c['clip']:
        for name,vals in pose.items():
            b=rig.pose.bones.get(name)
            if b:
                b.location=vals[0];b.rotation_quaternion=vals[1];b.scale=vals[2]
        rig['sa_clip']=c['clip']
    for (name,prop),curves in _bind(k,c).items():
        if name not in pose or prop not in idx:continue
        v=list(pose[name][idx[prop]])
        for fc in curves:v[fc.array_index]=fc.evaluate(f)
        setattr(rig.pose.bones[name],prop,v)
    if not dead and app.get('liveLayer'):
        _sample_live_layer(k,st,c,app['liveLayer'],rig)
    if root['fallen']!=dead:root['fallen']=dead;root.update_tag()
    if dead and app.get('deathAlpha'):
        al=_at(app['deathAlpha'],f)
        n=S[rec['deathMesh']].active_material.node_tree.nodes['NativeAlphaAdd']
        n.inputs[1].default_value=al
        opacity=max(0.,min(1.,al))
    else:opacity=1.
    if 'animation' not in app and root['shadow_opacity']!=opacity:
        root['shadow_opacity']=opacity
        root.update_tag()
    S[rec['flip']].scale.x=-1 if c['mirror'] else 1
    S[rec['yaw']]['yaw']=c['angle']
    S[rec['yaw']].update_tag()
    _unit_fx(rec,app,c,f,st)
    S[rec['rig']]['sa_state']=json.dumps(st,separators=(',',':'))
    rig.update_tag()
def _multipart(rec,app,c,f,st):
    from mathutils import Matrix,Vector
    from math import pi,sin,cos,radians,atan2
    S=bpy.context.scene.objects
    root=S[rec['root']];kind=c['track'];dead=kind=='Death';key=app['model']
    track=app['animation'][kind]
    parts=rec['fallenParts' if dead else 'liveParts']
    shown=False;dirty=False
    for item,row in zip(parts,track['channels']):
        ob=S[item['object']];ns=ob.active_material.node_tree.nodes
        enabled=bool(row['visible'][min(int(f),len(row['visible'])-1)])
        if root[item['switch']]!=enabled:
            root[item['switch']]=enabled;dirty=True
        if row['alpha']:
            al=_at(row['alpha'],f)
            ns['NativeAlphaAdd'].inputs[1].default_value=al
            enabled=enabled and al>-.999
        if row['scroll']:
            delta=_at(row['scroll'],f)
            for name in item['scroll']:ns[name].inputs[1].default_value=delta
        shown|=enabled
    fade=_at(track['shadow'],f) if dead else 1.
    if root['shadow_opacity']!=fade:
        root['shadow_opacity']=fade;dirty=True
    if dirty:root.update_tag()
    if rec.get('muleSource'):return
    if rec.get('worker'):return _cargo_sample(rec,app,c)
    yaw=S[rec['yaw']];roll=rise=0.
    if key=='battlecruiser':
        t=2*pi*f/100
        if kind=='Move':
            roll=radians(2.2)*sin(t+.5);rise=6*sin(t)/app['ppu']
        rig=S[rec['rig']];rig.rotation_euler.x=roll;rig.location.z=-app['ground'][2]+rise
    # View-space offsets are transformed around the same ground point as the live mesh.
    sign=-1 if c['mirror'] else 1
    mx=Matrix.Diagonal((sign,1,1))@Matrix.Rotation(-radians(root.preview_tilt),3,'X')@Matrix.Rotation(c['angle']+root.rotation_euler.z,3,'Z')
    pivot=Vector(app['ground']);px=app['ppu']
    def screen(spot):
        return mx @ (Vector(spot)-pivot)*px
    a=mx @ Vector((0,-1,0));theta=atan2(a.y,a.x)
    dx,dy=cos(theta),sin(theta)
    glow=[];haze=[]
    if not dead:
        for idx,name in enumerate(rec.get('jets',[])):
            jet=S[name];j=idx//2;inner=idx%2;fast=kind=='Move'
            jet.location=Matrix.Rotation(roll,3,'X') @ Vector(_at(track['jets'][j],f))-pivot+Vector((0,0,rise))
            radius,length=((.065,.95) if inner else (.14,1.30)) if fast else ((.035,.20) if inner else (.07,.32))
            jet.rotation_euler.x=roll-pi/2
            jet.scale=(radius,radius,length*(1+(.30 if fast else .08)*sin((3 if fast else 1)*t+j*.35)))
        if key=='viking':
            for path in track['jets']:
                pt=screen(_at(path,f));pt.z+=1
                ln=(14 if kind=='Move' else 7)*(1+.14*sin(f*.42))
                glow.append((pt.x-dx*ln*.32,pt.y-dy*ln*.32,pt.z,ln,4.,theta,1,.45,.09,1.4))
    if 'attackView' in rec:_attack_visuals(rec,app,c,st,screen,mx)
    if 'skillFx' in rec:_skill_preview(rec,app,c,st,screen)
    for field,batch,count in [('flash',glow,35),('smoke',haze,24)]:
        ob=S[rec[field]]
        if batch or ob.get('hasFx',True):
            _set_batch(ob,batch,count);ob['hasFx']=bool(batch)
    for name,start,x,y,size in rec.get('bursts',[]):
        ob=S[name];cell=int(f-start) if dead and f>=start else -1
        if not 0<=cell<64:
            if ob.scale.x:ob.scale=(0.,)*3
            continue
        loc=screen((0,0,.35 if key=='battlecruiser' else .2))
        ob.location=(loc.x+x*sign,loc.y-y,loc.z+px*1.7)
        ob.scale=(size,size,1.)
        u=(cell%8)/8.;v=(7-cell//8)/8.;a=.001;b=.124
        ob.data.uv_layers[0].data.foreach_set('uv',[u+a,v+a,u+b,v+a,u+b,v+b,u+a,v+b]);ob.data.update()

def _unit_fx(rec,app,c,f,st):
    if 'animation' in app:return _multipart(rec,app,c,f,st)
    if 'sampledEffect' in app:
        # Object-space native mesh samples share the unit's ground pivot, tilt and flip.
        S=bpy.context.scene.objects;anchor=S[rec['root']];mesh=S[rec['flash']]
        effect=app['sampledEffect']
        idx=int(f)-effect['first']
        visible=bool(c.get('attack') and 0<=idx<len(effect['positions']))
        if visible and mesh.get('effect_frame')!=idx:
            mesh.data.vertices.foreach_set('co',effect['positions'][idx])
            mesh.data.update();mesh['effect_frame']=idx
        if anchor.get('effect_on')!=visible:
            anchor['effect_on']=visible;anchor.update_tag()
        return
    # The approved effect follows the source socket, using the same frame clock as the body.
    from mathutils import Vector,Matrix
    from math import radians,cos,sin,atan2
    S=bpy.context.scene.objects
    o=S[rec['root']]
    glow=[];smoke=[]
    if c.get('attack') and 1<=f<13:
        axis=Matrix.Diagonal((-1. if c['mirror'] else 1.,1.,1.)) @ Matrix.Rotation(-radians(o.preview_tilt),3,'X') @ Matrix.Rotation(c['angle']+o.rotation_euler.z,3,'Z')
        px=app['ppu'];pivot=Vector(app['ground'])
        def point(t):
            return axis @ (Vector(_at(app['flashPath'],t))-pivot)*px
        a=point(f);v=axis @ Vector(_at(app['flashVector'],f));angle=atan2(v.y,v.x)
        # Match the approved animated overlay in front of the visible surface.
        a.z+=px*.4
        age=f-1.;q=age/4.02
        if q<1:
            energy=1-q
            center=a+Vector((cos(angle),sin(angle),0))*5
            glow.append((*center,34,15,angle,1,.52,.08,2.8*energy))
            glow.append((*a,14,9,angle,1,.93,.56,3.1*energy))
        for j in range(6):
            u=age/(5.1+j*.36)
            if u<1:
                theta=angle+(j-2.5)*.16
                pt=point(1)+(Vector((cos(theta),sin(theta),0))*(4+(12+3*(j%3))*u))
                glow.append((*pt,6*(1-u)+1,1.4,theta,1,.49,.08,1.6*(1-u)))
        for j in range(3):
            u=(age-.65*j)/9.9
            if 0<=u<1:
                loc=point(1.)+Vector((cos(angle)*(6+j*2+u*8),sin(angle)*(6+j*2+u*8)+u*9,1.))
                smoke.append((*loc,11+u*15,10+u*15,j+.7*u,.62,.59,.55,.21*(1-u)))
    for name,batch,count in [('flash',glow,35),('smoke',smoke,24)]:
        ob=S[rec[name]]
        if batch or ob.get('hasFx',True):
            _set_batch(ob,batch,count);ob['hasFx']=bool(batch)
def _draw_unit(box,sc,v,root):
    row=box.row(align=True)
    row.label(text='注册单元格  '+str(root.parent.get('map_cell_id','—')),icon='MESH_GRID')
    row.operator(SelectGridModel.bl_idname,text='',icon='RESTRICT_SELECT_OFF',depress=bpy.context.active_object==root).key=root.name
    box.prop(root,'preview_size',text='尺寸倍率')
    row=box.row(align=True);row.prop(root,'grid_x_px',text='X');row.prop(root,'grid_y_px',text='Y')
    box.label(text='相对格心  ·  像素  X 向右  Y 向下')
    row=box.row(align=True)
    row.operator(RestoreBuildingPlacement.bl_idname,text='移至格心').center=True
    row.operator(RestoreBuildingPlacement.bl_idname,text='恢复本单位').key=root.name
    if outside(root):box.label(text='脚底已移出注册格',icon='ERROR')
    if _who(v).get('mineral'):
        box.prop(root,'["show_shadow"]',text='阴影',toggle=True)
        return
    if _box_switch(box,v,'details','姿态、阵营与标记'):
        box.prop(root,'preview_heading',text='朝向微调 (°)')
        box.prop(root,'preview_tilt',text='模型倾角 (°)')
        row=box.row(align=True)
        for enemy in [False,True]:
            op=row.operator(SetPreviewCamp.bl_idname,text=('红方' if enemy else '蓝方'),depress=bool(root['unit_red'])==enemy)
            op.key=root.name;op.enemy=enemy
        row=box.row(align=True)
        row.prop(root,'["show_shadow"]',text='阴影',toggle=True)
        row.prop(root,'["show_point"]',text='挂点',toggle=True)
        box.label(text='选中后 G 移动 · R 旋转 · S 缩放')


class SASettings(bpy.types.PropertyGroup):
    direction:bpy.props.EnumProperty(name='朝向',description='改变朝向并保持当前进度',items=_unit_dir_items,get=_unit_dir_get,set=_set_dir)
    action:bpy.props.EnumProperty(name='选择动作',description='切换到首帧，再点击单次或循环',items=_selected_clip_items,get=_clip_index,set=_choose_clip)
    tilt_all:bpy.props.FloatProperty(name='统一倾角 (°)',description='设置全部模型的倾角，保持各自的格内位置和尺寸',min=0.,max=80.,precision=2,step=50,get=_tilt_all_get,set=_tilt_all_set)
    details:bpy.props.BoolProperty(name='朝向与单栋换色',default=False)
    building:bpy.props.EnumProperty(name='选择模型',description='切换当前调整对象，保留各实例的动作与可见性',items=_model_options,get=_building_get,set=_building_set)
    side:bpy.props.EnumProperty(name='操作位置',items=_SIDE_OPTIONS,get=lambda self:int(self.unit.startswith('red/')),set=_side_set)
    birth_fx:bpy.props.BoolProperty(name='降落特效',description='切换选中实例的预览特效，保持当前播放进度',get=lambda self:bool(_state(self.unit).get('fx',True)),set=lambda self,v:effects(_targets(bpy.context.scene),v))
    unit:bpy.props.EnumProperty(name='实例',items=_instance_items,update=_selected)
    pair:bpy.props.BoolProperty(name='两侧同步',description='下一次操作同时控制相同外观的两个实例',update=_selected)
    solo:bpy.props.BoolProperty(name='只看此型',description='仅在视窗隐藏其他型号。关闭即可还原',update=_filter)
    progress:bpy.props.FloatProperty(name='进度',subtype='PERCENTAGE',min=0,max=100,precision=1,get=_ratio,set=_set_ratio)
    rate:bpy.props.FloatProperty(name='速度',min=.05,max=4,soft_min=.25,soft_max=2,default=1.,precision=2,get=_speed,set=_set_speed)

class SAControl(bpy.types.Operator):
    bl_idname='stararmy.motion'
    bl_label='动作预览'
    bl_description='只操作当前实例或指定的同型实例，逐帧与拖动进度会暂停'
    cmd:bpy.props.StringProperty()
    def execute(self,context):
        s=context.scene;keys=_targets(s);v=s.sa_view;k=v.unit;rig=_rig(k)
        op=self.cmd
        try:
            if op in ('single','loop'):
                _preview_clip(s,'hold' if op=='single' else 'loop')
            elif op=='continue':
                for target in keys:
                    st=status(target)
                    if st['frame']>=st['length']:replay(target)
                    else:resume(target)
            elif op=='tilt48':v.tilt_all=48
            elif op=='demo':
                play_sequence(keys,[once('Birth'),loop('Idle')])
                rig.sa_action=str(_choices(k).index(('Birth','',None)))
                rig.sa_mode='once'
            elif op in ('idle','destroy','ruins','sequence'):
                a={'idle':'Idle','destroy':'DestroyFX','ruins':'Death','sequence':'Birth'}[op]
                mode='loop' if op in ('idle','ruins') else 'once'
                rig.sa_action=str(_choices(k).index((a,'',None)))
                rig.sa_mode=mode
                if op=='sequence':
                    play_sequence(keys,[once('Birth'),once('Idle'),once('DestroyFX'),loop('Death')])
                else:play(keys,a,mode=mode)
            elif op=='play':
                a,d,c=_choices(k)[int(rig.sa_action)]
                play(keys,a,mode=rig.sa_mode,direction=d,cast=c)
            elif op=='pause':pause(keys)
            elif op=='resume':resume(keys)
            elif op=='replay':replay(keys)
            elif op=='rewind':rewind(keys)
            elif op=='next':step(keys,1)
            elif op=='prev':step(keys,-1)
            elif op.startswith('zoom'):zoom(float(op[4:]))
            elif op=='swap' and _info(k)[0].get('combat'):
                o=s.objects[_info(k)[0]['root']]
                camp(k,'blue' if o['unit_red'] else 'red')
            elif op=='swap':
                ctrl,mod=controls()
                sid=team_socket(s.objects[_info(k)[0]['root']])
                mod[sid]=not mod[sid];ctrl.update_tag()
        except Exception as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}

@persistent
def _reset_sa(dummy=None):
    _SA.clear();_BIND.clear();_RUNNING.clear();_TIMES.clear();_MENU.clear()

# 1004 · 采集单位与矿点。只在预览中叠加携物，独立于本体动作。
def carry(keys,kind):
    if kind not in ('none','blue','gold'):raise ValueError(kind)
    for k in _keys(keys):
        rec,app=_info(k)
        if not rec.get('worker'):raise ValueError('只有采集单位可携物')
        bpy.context.scene.objects[rec['root']].sa_cargo=kind
def _carry_changed(root,ctx):
    if root.get('combat_key') and 'sa_manifest' in bpy.context.scene:
        key=root['combat_key']
        rec,app=_info(key)
        if rec.get('worker'):_cargo_sample(rec,app,_clip(key))
        else:_apply(key)
        _redraw()
def _resource_pose(k,rec,app,st,c):
    # Each neutral model has its own material inputs and 90-frame playback clock.
    ore=rec['ore']
    phase=(ore['phase'] + st['frame']/(c['end']-c['start'])) % 1.
    for key in ('crystal','shaft'):
        mat=bpy.data.materials[ore[key]]
        mat.node_tree.nodes['矿物'].inputs[0].default_value=phase
    _rig(k)['sa_state']=json.dumps(st,separators=(',',':'))


def _attach_sa():
    bpy.types.Object.sa_cargo=bpy.props.EnumProperty(name='携物预览',items=[('none','空载',''),('blue','普通矿',''),('gold','黄金矿','')],default='none',update=_carry_changed)
    for cls in (SASettings,SAControl):bpy.utils.register_class(cls)
    bpy.types.Scene.sa_view=bpy.props.PointerProperty(type=SASettings)
    bpy.types.Object.sa_action=bpy.props.EnumProperty(name='选择动作',items=_action_items)
    bpy.types.Object.sa_mode=bpy.props.EnumProperty(name='结束方式',items=[('once','单次','出生后自动接空闲，原片回开头'),('loop','循环','重复本段'),('hold','留末帧','播放一次停在终点')],default='once')
    for handlers in (bpy.app.handlers.load_post,bpy.app.handlers.undo_post,bpy.app.handlers.redo_post):
        handlers.append(_reset_sa)
    api=types.ModuleType('stararmy_preview')
    for func in (instances,available,body_actions,once,loop,hold,play_sequence,play,pause,resume,replay,rewind,speed,seek,frame,step,status,camp,zoom,effects,change_direction,carry,mineral):
        setattr(api,func.__name__,func)
    sys.modules[api.__name__]=api
    _reset_sa()

def _detach_sa():
    if bpy.app.timers.is_registered(_tick):bpy.app.timers.unregister(_tick)
    for handlers in (bpy.app.handlers.load_post,bpy.app.handlers.undo_post,bpy.app.handlers.redo_post):
        if _reset_sa in handlers:handlers.remove(_reset_sa)
    for cls,prop in ((bpy.types.Object,'sa_cargo'),(bpy.types.Scene,'sa_view'),(bpy.types.Object,'sa_action'),(bpy.types.Object,'sa_mode')):
        if hasattr(cls,prop):delattr(cls,prop)
    for cls in (SAControl,SASettings):
        if cls.is_registered:bpy.utils.unregister_class(cls)
    _reset_sa()


def register():
    # The old launcher or an earlier load may already have registered these types.
    previous = getattr(bpy.types, PANEL, None)
    if previous is not None:
        if getattr(previous, 'preview_version', '') == VERSION:
            previous.draw.__globals__['restore_preview_after_load'](True)
            return
        if getattr(previous, 'bl_category', '') != '战场预览':
            return
        previous_globals = previous.draw.__globals__
        if '_detach_sa' in previous_globals:previous_globals['_detach_sa']()
        for job, callback in ((bpy.app.handlers.save_pre, 'preview_before_save'),
                              (bpy.app.handlers.save_post, 'preview_after_save'),
                              (bpy.app.handlers.save_post_fail, 'preview_after_save')):
            if previous_globals.get(callback) in job:
                job.remove(previous_globals[callback])
        old_saved = previous_globals.get('grid_saved')
        if old_saved in bpy.app.handlers.save_post:
            bpy.app.handlers.save_post.remove(old_saved)
        old = previous_globals.get('restore_preview_after_load')
        if old in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.remove(old)
        old_timer = previous_globals.get('restore_preview_shading')
        if old_timer and bpy.app.timers.is_registered(old_timer):
            bpy.app.timers.unregister(old_timer)
        for typ, prop in ((bpy.types.Scene,'building_view'), (bpy.types.Object,'preview_size'),
                          (bpy.types.Object,'preview_heading'), (bpy.types.Object,'preview_tilt'),(bpy.types.Object,'grid_x_px'),(bpy.types.Object,'grid_y_px')):
            if hasattr(typ, prop):
                delattr(typ, prop)
        for name in ('BuildingViewPanel','SetPreviewCamp','SelectGridModel','RestoreBuildingPlacement','RestoreBuildingView','BuildingViewSettings'):
            old_type = previous_globals.get(name)
            if old_type is not None and old_type.is_registered:
                bpy.utils.unregister_class(old_type)
    for cls in (BuildingViewSettings, RestoreBuildingView, RestoreBuildingPlacement, SelectGridModel, SetPreviewCamp, BuildingViewPanel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.building_view = bpy.props.PointerProperty(type=BuildingViewSettings)
    bpy.types.Object.preview_size = bpy.props.FloatProperty(name='模型尺寸倍率', default=1, min=.25, max=3, **binding('preview_size', 1.0, True))
    bpy.types.Object.preview_heading = bpy.props.FloatProperty(name='导出朝向 (°)', default=0, min=-180, max=180, **binding('preview_heading', 0.0, True))
    bpy.types.Object.preview_tilt = bpy.props.FloatProperty(name='模型倾角 (°)', default=48, min=0, max=80, **binding('preview_tilt', 48.0, True))
    bpy.types.Object.grid_x_px = bpy.props.FloatProperty(name='格内 X',description='正值向右，单位为场景像素',precision=2,step=10,**offset_binding(0))
    bpy.types.Object.grid_y_px = bpy.props.FloatProperty(name='格内 Y',description='正值向下，单位为场景像素',precision=2,step=10,**offset_binding(1))
    _attach_sa()
    bpy.app.handlers.save_post.append(grid_saved)
    bpy.app.handlers.load_post.append(restore_preview_after_load)
    bpy.app.handlers.save_pre.append(preview_before_save)
    bpy.app.handlers.save_post.append(preview_after_save)
    bpy.app.handlers.save_post_fail.append(preview_after_save)
    restore_preview_after_load(True)


if __name__ == '__main__' and controls()[0] is not None:
    register()

