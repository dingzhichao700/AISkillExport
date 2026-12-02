"""Pure input normalization, content identities and conservative base classification."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit, quote

def require(ok, message):
    if not ok:
        raise ValueError(message)

def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()

def asset_reference_guids(text):
    """Unity external object references have fileID+guid in the same mapping.
    AudioMixer parameter/snapshot IDs also say 'guid' but are not asset GUIDs.
    """
    result=[]
    for mapping in re.findall(r'\{[^{}]*\}',text):
        if not re.search(r'\bfileID:\s*-?\d+\b',mapping):continue
        found=re.search(r'\bguid:\s*([0-9a-f]{32})\b',mapping)
        if found:result.append(found[1])
    return result

def svn_url(value):
    value=value.strip().rstrip('/')
    parsed=urlsplit(value)
    require(parsed.scheme in ('https','svn','svn+ssh') and parsed.netloc and not parsed.query and not parsed.fragment,
            'Provide a complete HTTPS/SVN/SVN+SSH directory URL')
    require(parsed.username is None and parsed.password is None, 'Use saved SVN authentication; credentials in URL are prohibited')
    require(not any(p in ('.','..') for p in parsed.path.split('/')), 'Unsafe SVN URL')
    return urlunsplit(parsed._replace(path=quote(parsed.path,safe="/%:@!$&'()*+,;=-._~")))

def hot_assemblies(project):
    project=Path(project)
    settings=(project/'ProjectSettings/HybridCLRSettings.asset').read_text(encoding='utf-8-sig')
    match=re.search(r'^  hotUpdateAssemblyDefinitions:\s*\n(.*?)(?=^  \w|\Z)',settings,re.M|re.S)
    require(match is not None, 'Missing explicit HybridCLR hot assembly definitions')
    guids=re.findall(r'guid: ([0-9a-f]{32})',match[1])
    require(guids,'No hot assembly definitions')
    by_guid={}
    for path in (project/'Assets').rglob('*.asmdef'):
        meta=Path(str(path)+'.meta')
        found=re.search(r'^guid: ([0-9a-f]{32})$',meta.read_text(encoding='utf-8-sig'),re.M) if meta.exists() else None
        if found:
            data=json.loads(path.read_text(encoding='utf-8-sig'))
            by_guid[found[1]]={'name':data['name'],'path':path.relative_to(project).as_posix(),'root':path.parent.relative_to(project).as_posix()}
    require(all(g in by_guid for g in guids),'Unresolved hot assembly GUID')
    rows=[by_guid[g] for g in guids]
    require(len({r['name'] for r in rows})==len(rows),'Duplicate hot assembly identity')
    return rows

GENERATED=('Assets/HotUpdateBytes/','Assets/Editor/HybridCLRGenerate/','Assets/HybridCLRGenerate/',
           'Assets/Scripts/csharp/login/cfg/','ServerData/','HybridCLRData/')

def source_entries(index):
    return {k:v for k,v in index.items() if k.startswith(('Assets/','Packages/','ProjectSettings/','ConfigResource/','Tools/')) and
            (not k.startswith(GENERATED) or (k.startswith('Assets/HotUpdateBytes/') and k.endswith('.meta'))) and
            k not in ('Assets/Resources/GameFrameworkHotUpdateBase.txt','Assets/Resources/GameFrameworkHotUpdateBase.txt.meta')}

def build_tools(tools, base=False):
    """Build-producing tools, separate from transport/orchestration integrity locks."""
    if 'executables' not in tools:return tools  # isolated fixtures
    names=('unity',) if base else ('unity','dotnet')
    return {'executables':{k:v.get('sha256') for k,v in tools['executables'].items() if k in names},
            'modules':{k:v for k,v in tools.get('modules',{}).items() if not base or '.NETCore.App' not in k},
            'runtimePins':tools.get('runtimePins',{}),'adapter':tools.get('v2',{}).get('PipelineAdapter.cs'),
            'buildProfile':tools.get('v2',{}).get('profile.json')}

BASE_SETTINGS={'ProjectSettings.asset','EditorBuildSettings.asset','HybridCLRSettings.asset','ProjectVersion.txt',
               'GraphicsSettings.asset','QualitySettings.asset','TagManager.asset','InputManager.asset',
               'DynamicsManager.asset','Physics2DSettings.asset','TimeManager.asset','AudioManager.asset',
               'URPProjectSettings.asset','VFXManager.asset','XRSettings.asset'}

def package_inputs(project_index, project):
    selected={}
    for relative in ('Packages/manifest.json','Packages/packages-lock.json'):
        if relative not in project_index:continue
        data=json.loads((project/relative).read_text(encoding='utf-8-sig'))
        data['dependencies']={k:v for k,v in data.get('dependencies',{}).items() if not k.startswith('com.unity.ide.')}
        selected[relative]=data
    for key,value in project_index.items():
        if not key.startswith('Packages/') or key.count('/')<2:continue
        parts=Path(key).parts
        if any(x in parts for x in ('Editor','Tests','Samples~','Documentation~','.git')):continue
        if key.endswith(('.cs','.dll','.asmdef','.asmref','.jslib','.a','.so','.h','.cpp','.c')) or key.endswith('/package.json'):
            selected[key]=value
            if key+'.meta' in project_index:selected[key+'.meta']=project_index[key+'.meta']
    return selected

def empty_theme_folder_meta(index,project,text=None):
    """Only the optional startup image directory; referenced/nonempty stays semantic."""
    key='Assets/WeChatStartup/ThemeAssets.meta';folder=key[:-5];project=Path(project)
    if any(k.startswith(folder+'/') for k in index):return False
    directory=project/folder
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):return False
    if text is None:
        meta=project/key
        if key not in index or not meta.is_file():return False
        text=meta.read_text(encoding='utf-8-sig')
    if not re.search(r'^folderAsset:\s*yes\s*$',text,re.M):return False
    match=re.search(r'^guid: ([0-9a-f]{32})$',text,re.M)
    if not match:return False
    guid=match[1].encode()
    for relative in index:
        if relative==key or not relative.startswith(('Assets/','ProjectSettings/')):continue
        if guid in (project/relative).read_bytes():return False
    return True

def base_inputs(project_index, project, hot, tools, platform):
    """AOT, packages, project settings, Resources and enabled-scene dependency closure.
    Remote art/Prefab changes are content unless actually referenced by a base scene.
    Unknown serialization formats fail closed rather than silently omitting dependencies.
    """
    project=Path(project)
    selected=package_inputs(project_index,project)
    hot_roots=[r['root']+'/' for r in hot]
    for key,value in source_entries(project_index).items():
        if key=='Assets/WeChatStartup/ThemeAssets.meta' and empty_theme_folder_meta(project_index,project):continue
        code=key.endswith(('.cs','.asmdef','.asmref','.dll','.rsp','.h','.jslib','.so','.a','.lib','.cpp','.c','.m','.mm'))
        hot_code=any(key.startswith(root) for root in hot_roots)
        editor='Editor' in Path(key).parts
        base_editor=key in ('Assets/Editor/FrameworkWeChatStartupSkin.cs','Assets/Editor/FrameworkDevelopmentBuildSettings.cs',
                            'Assets/Editor/FrameworkPlatformConfig.cs','Assets/Editor/Framework.Editor.asmdef',
                            'Assets/Editor/WeChatResourceCache.js.txt') or key.startswith('Assets/WX-WASM-SDK-V2/Editor/')
        if editor and key.endswith('.cs') and re.search(r'\b(?:IProcessSceneWithReport|IPreprocessBuildWithReport|IPostprocessBuildWithReport)\b|\[PostProcessBuild\b',
                (project/key).read_text(encoding='utf-8-sig')):base_editor=True
        if key.startswith(('Assets/Resources/','Assets/StreamingAssets/','Assets/WeChatStartup/','Assets/WebGLTemplates/')) or \
           (key.startswith('ProjectSettings/') and Path(key).name in BASE_SETTINGS) or \
           (key.startswith(('Assets/Plugins/','Assets/WX-WASM-SDK-V2/')) and not editor) or base_editor or \
           (code and not hot_code and not editor and not key.startswith('Packages/')) or key=='Assets/link.xml':
            if key!='ProjectSettings/FrameworkPlatform.json':
                selected[key]=value
            meta=key+'.meta'
            if meta in project_index:selected[meta]=project_index[meta]
    # Source platform local disk/deployment paths are not semantic base inputs.
    selected['platform']={k:v for k,v in platform.items() if k not in ('cdnRoot','buildRelease','bootstrapUrl')}
    selected['hotAssemblyDefinitions']=hot
    for row in hot:
        selected[row['path']]=project_index[row['path']]
    selected['tools']=build_tools(tools,base=True)
    scene_settings=project/'ProjectSettings/EditorBuildSettings.asset'
    scene_text=scene_settings.read_text(encoding='utf-8-sig')
    scenes=re.findall(r'- enabled: 1\s+path: ([^\r\n]+)',scene_text)
    require(scenes,'No enabled build scene')
    guid_map={}
    for key in project_index:
        if key.endswith('.meta'):
            text=(project/key).read_text(encoding='utf-8-sig',errors='replace')
            match=re.search(r'^guid: ([0-9a-f]{32})$',text,re.M)
            if match:guid_map[match[1]]=key[:-5]
    pending=list(scenes);seen=set()
    while pending:
        key=pending.pop()
        if key in seen:continue
        seen.add(key)
        require(key in project_index,'Missing base-scene dependency: '+key)
        selected[key]=project_index[key]
        if key+'.meta' in project_index:
            selected[key+'.meta']=project_index[key+'.meta']
            for guid in asset_reference_guids((project/(key+'.meta')).read_text(encoding='utf-8-sig')):
                if guid in guid_map:pending.append(guid_map[guid])
        path=project/key
        if path.suffix.lower() in ('.unity','.prefab','.asset','.mat','.controller','.overridecontroller','.anim','.mixer','.rendertexture'):
            data=path.read_bytes()
            require(data.startswith(b'%YAML') or not data,'Base serialized assets must use Force Text: '+key)
            for guid in asset_reference_guids(data.decode('utf-8-sig')):
                target=guid_map.get(guid)
                if target:pending.append(target)
                elif not guid.startswith('0000000000000000'):
                    # Package scripts are resolved by Unity, not stored under the
                    # supplied Assets tree. Anchor to package inputs and require
                    # actual AssetDatabase resolution before any native stage.
                    selected['external-guid:'+guid]={
                        'manifest':project_index.get('Packages/manifest.json'),
                        'lock':project_index.get('Packages/packages-lock.json')}
    return selected

def remap_luban(config, config_dir, conf_dir, project):
    config=json.loads(json.dumps(config))
    tables=Path(config_dir).resolve();conf_dir=Path(conf_dir).resolve();project=Path(project).resolve()
    for row in config.get('schemaFiles',[]):
        original=row['fileName'].replace('\\','/')
        if original.lower().endswith('.xlsx'):
            candidates=list(tables.rglob(Path(original).name))
            require(len(candidates)==1,'Missing or ambiguous schema workbook: '+original)
            row['fileName']=str(candidates[0])
        else:
            path=(conf_dir/original).resolve()
            require(path.is_relative_to(project) and path.exists(),'Schema dependency escapes supplied Project: '+original)
            row['fileName']=str(path)
    config['dataDir']=str(tables)
    return config

def capabilities_compatible(base, current, bridge_evidence=None):
    # No blanket rejection of new generic uses, reflection bodies, hot layouts or
    # calls to existing AOT APIs. Only actual missing symbols/native capabilities.
    known=set(base)
    proven=set((bridge_evidence or {}).get('supported',[]));rejected=set((bridge_evidence or {}).get('rejected',[]))
    missing=sorted(value for value in set(current) if value.startswith(('missing:','missing-assembly:')) or
        (value.startswith(('callback:','pinvoke:','native-function-pointer:')) and value not in known) or
        (value.startswith('required-bridge:') and (value in rejected or
          (value not in proven and 'bridge:'+value[len('required-bridge:'):] not in known and value not in known))))
    return not missing, missing

def classify(exact_record, base_record):
    if exact_record:return 'reuse'
    if base_record:return 'check-content'
    return 'base'
