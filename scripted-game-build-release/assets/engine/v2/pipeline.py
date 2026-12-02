"""Two URL build/content/reuse runner. No branch-name conventions.
Run by the user; AI verifies resulting logs. Deployment is test-namespace only.
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import traceback
import uuid
import zipfile
import xml.etree.ElementTree as ET

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import runner as core
from contracts import svn_url, hot_assemblies, source_entries, base_inputs, build_tools, remap_luban, identity as fingerprint, capabilities_compatible
from contracts import empty_theme_folder_meta
from tool_cache import check_tree, stamps
import bridge_evidence
from workspace import files as workspace_files, child as workspace_child, sync as sync_files, sync_tree, copy_changed, write_changed

VERSION='svn-url-pipeline-2.3.14'
INPUT_POLICY='base-scope-3'
PRODUCTION_FILES=('pipeline.py','contracts.py','PipelineAdapter.cs','InspectAssembly.cs','output_validator.py','profile.json','tool_cache.py','workspace.py','bridge_evidence.py')
read,write,sha,inventory,require=core.read,core.write,core.sha,core.inventory,core.require

class BaseApprovalRequired(ValueError):
    pass

class CompatibilityUnknown(ValueError):
    pass

def compatibility_state(compatible,requirements,bridge=None):
    if compatible:return 'compatible'
    rejected=set((bridge or {}).get('rejected',[]))
    if any(row.startswith(('missing:','missing-assembly:')) or row in rejected for row in requirements):return 'incompatible'
    return 'unknown'

def numeric_revision(value):
    if not re.fullmatch(r'[0-9]+',value):
        raise argparse.ArgumentTypeError('SVN revision must be a non-negative integer')
    return int(value)

def requested_revisions(args):
    revisions={label:getattr(args,label+'_revision',None) for label in ('client','config')}
    require(all(v is None for v in revisions.values()) or all(type(v) is int and v>=0 for v in revisions.values()),
            'Provide both client and config numeric revisions, or neither')
    return revisions

def verify_resume_revisions(args,frozen):
    for label,revision in requested_revisions(args).items():
        if revision is not None:
            require(frozen['sources'][label]['revision']==revision,'Resume revision differs: '+label)

def tool_files():
    return {name:sha(HERE/name) for name in PRODUCTION_FILES}

def minigame_matches(record,actual,expected):
    """Allow only DevTools-added local defaults; never relax game/SDK payloads."""
    added=set(actual)-set(expected)
    changed={key for key in expected if actual.get(key)!=expected[key]}
    if added-{'project.private.config.json'} or changed-{'project.config.json'}:return False
    if 'project.config.json' not in expected:return False
    archive=Path(record['zipPath'])
    if sha(archive)!=record['artifacts'][str(archive)]:return False
    with zipfile.ZipFile(archive) as z:
        data=z.read('project.config.json')
    if core.digest(data)!=expected['project.config.json']['sha256']:return False
    original=json.loads(data);current=read(Path(record['minigameDirectory'])/'project.config.json')
    defaults={'editorSetting':{},'isGameTourist':False,'packOptions.include':[],
        'setting.compileWorklet':False,'setting.condition':False,'setting.disableSWC':True,
        'setting.localPlugins':False,'setting.minifyWXML':True,'setting.minifyWXSS':True,
        'setting.swc':False,'setting.useCompilerPlugins':False}
    for field,default in defaults.items():
        old,new=original,current;parts=field.split('.')
        for part in parts[:-1]:
            old=old.get(part,{});new=new.get(part,{})
            if not isinstance(old,dict) or not isinstance(new,dict):return False
        key=parts[-1]
        if key not in old and key in new and type(new[key]) is type(default) and new[key]==default:del new[key]
    return current==original

def verify_artifacts(record):
    """Return original paths only; never copies exported directories or ZIPs."""
    if record.get('schema')==2:
        require(record.get('metadataChecksum')==fingerprint({k:v for k,v in record.items() if k!='metadataChecksum'}),'Cached metadata checksum differs')
    for path,expected in record['artifacts'].items():
        p=Path(path)
        actual=inventory(p) if isinstance(expected,dict) else sha(p)
        matches=actual==expected
        if not matches and str(p)==record.get('minigameDirectory'):
            matches=minigame_matches(record,actual,expected)
        require(matches,'Cached artifact missing/changed: '+str(p))
    return record

class Pipeline(core.Runner):
    def __init__(self,args):
        args.revision=0;args.platform='WeChat';args.environment='test';args.output_root=core.ROOT/'runs'
        super().__init__(args)
        self.base='b-'+self.run_id;self.release='c-'+self.run_id
        self.cache=HERE/'cache';self.registry=self.cache/'records'
        self.result.update(runnerVersion=VERSION,sourceRevision=None)
        self.result.pop('sourceRevision',None)
        self.source_project=self.source/'client/trunk/Project'
        self.source_config=self.source/'config/trunk'
        self.base_record=None;self.record=None;self.route='base';self.source_info={}
        self.tools_dir=self.run/'tools-v2'
        self._artifact_checks={};self._remote_checks=set()

    def identity(self):
        external={}
        for key in ('svn','unity','dotnet','coscli','git','python'):
            path=Path(self.settings[key]);require(path.is_file(),'Missing dependency: '+key)
            external[key]={'path':str(path),'sha256':sha(path)}
            require(external[key]['sha256']==self.pins['executables'][key],'Dependency hash changed: '+key)
        trees={};checks=[]
        for path,expected in self.pins.get('externalTrees',{}).items():
            trees[path],receipt=check_tree(path,expected,self.cache/'tool-checks');checks.append(receipt)
        require(Path(self.settings['cosConfig']).is_file(),'COS encrypted configuration missing')
        require((Path(self.settings['unity']).parent/'Data/PlaybackEngines/WebGLSupport').is_dir(),'WebGL module missing')
        require(shutil.disk_usage(core.ROOT).free>=30*1024**3,'At least 30GiB free disk required')
        write(self.run/'logs/tool-check.json',{'checks':checks,'policy':'file names, sizes and mtime; changed files SHA256; original pins retained'})
        return {'externalTools':external,'externalTrees':trees,'runtimeSources':self.pins['runtimeSources']}

    def verified_record(self,record):
        if record.get('schema')==2:
            require(record.get('metadataChecksum')==fingerprint({k:v for k,v in record.items() if k!='metadataChecksum'}),'Cached metadata checksum differs')
        signature=fingerprint(record['artifacts'])
        observed={path:stamps(path) if isinstance(expected,dict) else [Path(path).stat().st_size,Path(path).stat().st_mtime_ns]
                  for path,expected in record['artifacts'].items()}
        if self._artifact_checks.get(signature)!=observed:
            verify_artifacts(record);self._artifact_checks[signature]=observed
        return record

    def remote_check(self,key,expected,allow_missing=False):
        # Successful immutable-object reads belong to this run and exact hash.
        # Mutable pointers always get a fresh read; writes invalidate their key.
        reusable=key not in ('bootstrap.json',self.base+'/current.json')
        item=(self.public,key,expected)
        if reusable and item in self._remote_checks:return True
        result=super().remote_check(key,expected,allow_missing)
        if reusable and result:self._remote_checks.add(item)
        return result

    def command(self,label,command,**kwargs):
        if len(command)>3 and str(command[1])=='cp':
            prefix='cos://'+core.BUCKET+'/'+self.key_prefix
            if str(command[3]).startswith(prefix):
                key=str(command[3])[len(prefix):]
                self._remote_checks={x for x in self._remote_checks if x[:2]!=(self.public,key)}
        return super().command(label,command,**kwargs)

    def cos_binding(self):
        return {'cli':sha(self.settings['coscli']),'configuration':sha(self.settings['cosConfig']),
                'bucket':core.BUCKET,'prefix':self.key_prefix}

    def remote_capability(self):
        binding=self.cos_binding();value,artifacts=super().remote_capability()
        require(binding==self.cos_binding(),'COS configuration changed during capability check')
        value['binding']=binding
        return value,artifacts

    def select_workspace(self):
        if self.args.resume and (self.run/'adaptations.json').exists():
            candidate=Path(read(self.run/'adaptations.json').get('workingProject',self.project))
        elif self.base_record:
            origin=Path(self.base_record['manifest']).parent.parent
            candidate=Path(read(origin/'adaptations.json').get('workingProject',origin/'client/trunk/Project'))
        else:return
        # Keep the original absolute project path. Never copy Library elsewhere.
        candidate=candidate.absolute()
        require(candidate.resolve().is_relative_to(self.output_root.resolve()) and
                candidate==candidate.parents[2]/'client/trunk/Project','Workspace outside runner-owned projects')
        require(not any(x.is_symlink() or x.is_junction() for x in (candidate,*candidate.parents) if x!=self.output_root),
                'Linked Unity workspace')
        if candidate.is_dir() and (candidate/'Library').is_dir():
            try:
                platform=read(candidate/'ProjectSettings/FrameworkPlatform.json')
                owner=platform.get('buildRelease',{}).get('pipelineRun')
                previous=read(Path(owner)/'result.json') if owner and (Path(owner)/'result.json').is_file() else None
            except (OSError,ValueError,KeyError):owner=None;previous={'status':'unusable'}
            if previous is None or previous.get('status')=='succeeded' or (self.args.resume and owner==str(self.run)):
                self.project=candidate
        if self.args.resume and self.result['stages'].get('configure',{}).get('status')=='succeeded':
            try:platform=read(self.project/'ProjectSettings/FrameworkPlatform.json')
            except (OSError,ValueError):platform={}
            if platform.get('buildRelease',{}).get('pipelineRun')!=str(self.run):
                self.result['stages']['configure']['status']='stale'

    def stage_value(self,name):
        return self.result['stages'][name]['value']

    def accept_export_meta_patch(self,frozen):
        """Bounded GUID producer fix after successful generation, before uploads."""
        known={'pipeline.py':'225693b42b6b72e5d6f8bd9ff93e925c9a97291e720acbe3fd1fe2660905623d',
               'PipelineAdapter.cs':'e3d03c5631e85f6648463d39482aa67f8a1ebcc86f93aee9eef1c3bf5ef6a9b5'}
        require(frozen['runnerVersion']=='svn-url-pipeline-2.3.4' and VERSION=='svn-url-pipeline-2.3.6',
                'Tool configuration changed; start a new run')
        old=frozen['tools'];require(all(old['v2'].get(k)==v for k,v in known.items()),'Unsupported old export tools')
        comparison=copy.deepcopy(self.tool_identity);comparison['v2']=old['v2']
        require(comparison==old,'External tools changed; cannot retain generated base')
        require(set(old['v2'])==set(self.tool_identity['v2']) and all(old['v2'][k]==v for k,v in self.tool_identity['v2'].items() if k not in known),
                'Unrelated tool changes in export patch')
        for name,digest in old['v2'].items():require(sha(self.run/'tools-v2'/name)==digest,'Original frozen tool changed')
        log=self.run/'logs/export-meta-patch-2.3.6.json'
        if log.exists():
            receipt=read(log);require(receipt['tools']==self.tool_identity and receipt['inputSha256']==sha(self.run/'input.json'),'Export patch identity changed')
        else:
            prior=read(self.run/'result.json')
            require(prior.get('status')=='failed' and prior.get('failedStage')=='unity-export' and
                    prior['stages'].get('unity-generate',{}).get('status')=='succeeded' and
                    not any(name in prior['stages'] for name in ('package','deploy','activate')),'Export patch requires the failed pre-upload export checkpoint')
            write(log,{'fromVersion':frozen['runnerVersion'],'toVersion':VERSION,'inputSha256':sha(self.run/'input.json'),
                       'tools':self.tool_identity,'repairComplete':False,'scope':'frozen source meta identities and group; generated DLL bytes unchanged'})
        self.tools_dir=self.run/'tools-v2.3.6';self.tools_dir.mkdir(exist_ok=True)
        for name,digest in self.tool_identity['v2'].items():
            target=self.tools_dir/name
            if target.exists():require(sha(target)==digest,'Patched frozen tool changed')
            else:shutil.copyfile(HERE/name,target)
        self.export_meta_patch=log

    def repair_export_meta(self):
        log=self.export_meta_patch;receipt=read(log)
        if receipt['repairComplete']:return
        source=self.stage_value('sources');raw=Path(source['project']);manifest=read(self.out/'manifest.json')
        generated=self.result['stages']['unity-generate'];metadata=Path(generated['value']['metadata'])
        require(metadata.resolve().is_relative_to(self.out.resolve()),'Metadata checkpoint outside this run')
        relative=metadata.relative_to(self.run).as_posix();expected=generated['artifacts'][relative];actual=inventory(metadata)
        mappings={}
        for kind,names in (('code',manifest['assemblies']),('aot',manifest['aot'])):
            for name in names:
                asset='Assets/HotUpdateBytes/'+kind+'/'+name+'.bytes';meta=asset+'.meta'
                require(meta in source['projectFiles'] and sha(raw/meta)==source['projectFiles'][meta]['sha256'],'Frozen producer meta missing/changed: '+meta)
                compiler=Path(generated['value']['compiled'])/name if kind=='code' else metadata/'compiler'/name
                require(sha(self.project/asset)==sha(compiler),'Generated DLL bytes changed: '+asset)
                mappings[meta]=raw/meta
        allowed={'assets/'+Path(meta).name:sha(path) for meta,path in mappings.items() if '/aot/' in meta}
        require(set(actual)==set(expected) and all(row==expected[k] or (k in allowed and row['sha256']==allowed[k]) for k,row in actual.items()),
                'Unexpected generated metadata checkpoint change')
        group='Assets/AddressableAssetsData/AssetGroups/hotUpdate.asset'
        require(sha(raw/group)==source['projectFiles'][group]['sha256'],'Frozen hotUpdate group changed')
        if 'originalMetadata' not in receipt:
            receipt.update(originalMetadata={k:expected[k] for k in allowed},originalInputKey=self.stage_value('plan')['inputKey'],
                           originalGroupSha256=sha(self.project/group))
            write(log,receipt)
        for meta,path in mappings.items():copy_changed(path,self.project/meta)
        for name in allowed:copy_changed(raw/('Assets/HotUpdateBytes/aot/'+Path(name).name),metadata/name)
        copy_changed(raw/group,self.project/group)
        repaired=inventory(metadata);changes={k:{'before':row,'after':repaired[k]} for k,row in receipt['originalMetadata'].items() if row!=repaired[k]}
        require(set(changes)<=set(allowed),'Repair changed generated data beyond meta identities')
        plan=self.result['stages']['plan'];old_key=receipt['originalInputKey']
        require(sha(self.run/'plan.json')==plan['artifacts']['plan.json'],'Frozen plan changed')
        plan['value']['inputKey']=fingerprint({'project':source_entries(source['projectFiles']),'config':source['configFiles'],'tools':build_tools(self.tool_identity)})
        write(self.run/'plan.json',plan['value']);plan['artifacts']['plan.json']=sha(self.run/'plan.json')
        generated['artifacts'][relative]=repaired
        adapter='Assets/Editor/SvnUrlPipelineAdapter.cs'
        require(sha(self.project/adapter) in (read(self.run/'input.json')['tools']['v2']['PipelineAdapter.cs'],sha(self.tools_dir/'PipelineAdapter.cs')),
                'Unexpected working adapter change')
        copy_changed(self.tools_dir/'PipelineAdapter.cs',self.project/adapter)
        receipt.update(repairComplete=True,metadataChanges=changes,sourceMetas=list(mappings),group=group,
                       previousInputKey=old_key,newInputKey=plan['value']['inputKey'])
        # Record the bounded checkpoint edit before saving; original frozen input
        # and old tools remain intact, all compiler/payload bytes stay unchanged.
        self.save();write(log,receipt)

    def generated_setting(self,name):
        text=(self.project/'ProjectSettings/HybridCLRSettings.asset').read_text(encoding='utf-8-sig')
        match=re.search(r'^  '+name+r': ([^\r\n]+)$',text,re.M)
        require(match is not None,'Missing generated output setting '+name)
        relative=match[1];path=(self.project/relative).resolve()
        require(path.is_relative_to(self.project.resolve()) and not Path(relative).is_absolute(),'Generated output escapes isolated Project')
        return path

    def protected_inputs(self):
        result={}
        generated_ref='Assets/'+self.generated_setting('outputAOTGenericReferenceFile').relative_to(self.project).as_posix()
        source_files=self.stage_value('sources')['projectFiles']
        for folder in ('Packages','ConfigResource','Tools'):
            for relative,entry in inventory(self.project/folder).items():
                key=folder+'/'+relative
                if '__pycache__' in Path(relative).parts or Path(relative).suffix in ('.pyc','.log'):continue
                if key.startswith(('Assets/Scripts/csharp/login/cfg/','Assets/Editor/HybridCLRGenerate/')) or key in (generated_ref,generated_ref+'.meta'):continue
                result[key]=entry
        for path in Path(core.filesystem_path(self.project/'Assets')).rglob('*'):
            if not path.is_file() or path.suffix not in ('.cs','.asmdef','.asmref','.dll','.jslib'):continue
            key=path.relative_to(Path(core.filesystem_path(self.project))).as_posix()
            if key.startswith(('Assets/Scripts/csharp/login/cfg/','Assets/Editor/HybridCLRGenerate/')) or key==generated_ref:continue
            result[key]={'sha256':sha(path)}
            if key+'.meta' in source_files:result[key+'.meta']={'sha256':sha(self.project/(key+'.meta'))}
        return result

    def verify_generated_configuration(self):
        snapshot=Path(self.stage_value('configuration')['path'])
        for kind,relative,extension in [('code','Assets/Scripts/csharp/login/cfg','.cs'),('data','Assets/ConfigBin','.json')]:
            expected={x.relative_to(snapshot/kind).as_posix():sha(x) for x in (snapshot/kind).rglob('*'+extension)}
            actual={x.relative_to(self.project/relative).as_posix():sha(x) for x in (self.project/relative).rglob('*'+extension)}
            require(expected==actual,'Materialized generated configuration changed: '+kind)

    def freeze_url(self,url,label):
        url=svn_url(url)
        revision=requested_revisions(self.args)[label]
        command=[self.settings['svn'],'info','--xml','--non-interactive']
        command+=['-r',str(revision),url+'@'+str(revision)] if revision is not None else [url+'@']
        document=ET.fromstring(self.command('svn-freeze-'+label,command))
        entry=document.find('entry')
        require(entry is not None and entry.get('kind')=='dir','SVN URL must point to a directory: '+label)
        if revision is not None:require(int(entry.get('revision'))==revision,'SVN frozen revision differs: '+label)
        return {'url':url,'revision':int(entry.get('revision')),'uuid':entry.findtext('repository/uuid'),
                'repositoryRoot':entry.findtext('repository/root'),'relativeUrl':entry.findtext('relative-url')}

    def frozen_source(self,info,label):
        identity={k:info[k] for k in ('url','uuid','repositoryRoot','relativeUrl')}
        key=fingerprint(identity)[:24];receipt=self.cache/'working-sources'/(key+'.json')
        saved=read(receipt) if receipt.exists() else None
        if saved:
            require(all(saved['input'].get(k)==v for k,v in identity.items()),'SVN working source identity differs')
            tree=Path(saved['tree'])
            require(tree.resolve().is_relative_to(self.cache.resolve()),'SVN working source outside cache')
        else:
            candidates=[]
            for path in (self.cache/'sources').glob('*/source.json'):
                candidate=read(path);previous=candidate['input']
                if all(previous.get(k)==v for k,v in identity.items()):
                    candidates.append((abs(previous['revision']-info['revision']),path,candidate))
            if candidates:
                _,path,saved=min(candidates,key=lambda row:(row[0],str(row[1])))
                tree=path.parent/'tree'
            else:
                tree=self.cache/'working-sources'/key/'tree';tree.parent.mkdir(parents=True,exist_ok=True)
                self.command('svn-checkout-'+label,[self.settings['svn'],'checkout','--non-interactive','--ignore-externals',
                             '-r',str(info['revision']),info['url']+'@'+str(info['revision']),'tree'],cwd=tree.parent,timeout=3600)
        actual=ET.fromstring(self.command('svn-info-'+label,[self.settings['svn'],'info','--xml','.'],cwd=tree)).find('entry')
        require(actual.findtext('repository/uuid')==info['uuid'] and actual.findtext('url')==info['url'],'SVN checkout identity differs')
        status=ET.fromstring(self.command('svn-status-'+label,[self.settings['svn'],'status','--xml','--no-ignore','.'],cwd=tree))
        require(not status.findall('.//entry'),'SVN source cache is not clean; inspect local changes')
        if int(actual.get('revision'))!=info['revision']:
            print('Updating existing SVN source in place: '+label+' -> r'+str(info['revision']),flush=True)
            self.command('svn-update-'+label,[self.settings['svn'],'update','--non-interactive','--ignore-externals',
                         '-r',str(info['revision']),'.'],cwd=tree,timeout=3600)
            actual=ET.fromstring(self.command('svn-info-updated-'+label,[self.settings['svn'],'info','--xml','.'],cwd=tree)).find('entry')
            require(int(actual.get('revision'))==info['revision'] and actual.findtext('repository/uuid')==info['uuid'] and
                    actual.findtext('url')==info['url'],'SVN updated identity differs')
            status=ET.fromstring(self.command('svn-status-updated-'+label,[self.settings['svn'],'status','--xml','--no-ignore','.'],cwd=tree))
            require(not status.findall('.//entry'),'SVN updated source is not clean')
        files=inventory(tree)
        if saved and saved['input']==info:
            require(files==saved['files'],'Frozen SVN source cache changed: '+label)
        write(receipt,{'input':info,'tree':str(tree),'files':files})
        return tree,files

    def restore_working_sources(self):
        stage=self.result.get('stages',{}).get('sources',{})
        if stage.get('status')!='succeeded':return
        for label,folder,index in (('client','project','projectFiles'),('config','config','configFiles')):
            info=self.source_info[label]
            key=fingerprint({k:info[k] for k in ('url','uuid','repositoryRoot','relativeUrl')})[:24]
            if not (self.cache/'working-sources'/(key+'.json')).exists():continue
            tree,files=self.frozen_source(info,label)
            require(str(tree)==stage['value'][folder] and files==stage['value'][index],
                    'Resumed SVN source differs from frozen run: '+label)

    def inspect_sources(self):
        project,index=self.frozen_source(self.source_info['client'],'client')
        config,config_index=self.frozen_source(self.source_info['config'],'config')
        for relative in ('Assets','Packages','ProjectSettings','ConfigResource','Tools/Luban'):
            require((project/relative).is_dir(),'Client URL is not a supported Unity Project; missing '+relative)
        require('2022.3.62f3' in (project/'ProjectSettings/ProjectVersion.txt').read_text(),'Installed Unity does not match supplied Project')
        platform=read(project/'ProjectSettings/FrameworkPlatform.json')
        deployment=platform.get('buildRelease',{}).get('deployment',{})
        require(platform.get('platform')=='WeChat' and re.fullmatch(r'wx[0-9a-f]{16}',platform.get('appId','')),'WeChat/AppID configuration invalid')
        require(deployment.get('kind')=='cos' and deployment.get('bucket')==core.BUCKET and
                deployment.get('region')=='ap-guangzhou' and deployment.get('projectSubdirectory')=='Starfront',
                'Source deployment is outside the approved COS test environment')
        hot=hot_assemblies(project)
        conf=read(project/'ConfigResource/luban.conf')
        remap_luban(conf,config,project/'ConfigResource',project) # prove independent input mapping now
        lock=read(project/'Tools/Luban.lock.json')
        for row in lock['files']:
            require(sha(project/'Tools/Luban'/row['path']).lower()==row['sha256'].lower(),'Luban input lock mismatch')
        packages=read(project/'Packages/manifest.json')['dependencies']
        for name,value in packages.items():
            if value.startswith('file:'):
                path=(project/'Packages'/value[5:]).resolve()
                require(path.is_relative_to(project.resolve()) and path.exists(),'External package is not part of supplied Project: '+name)
            if value.startswith(('https:','http:','ssh:')):
                require(re.search(r'#[0-9a-f]{40}$',value),'Git package must use an exact commit: '+name)
        # SDK runtime pins belong to the selected tool release, not a branch name.
        expected=read(HERE/'profile.json')
        require(packages.get('com.code-philosophy.hybridclr','').endswith('#'+expected['hybridclrUnityCommit']),
                'Selected HybridCLR version needs a matching installed runtime/tool release')
        settings_text=(project/'ProjectSettings/HybridCLRSettings.asset').read_text(encoding='utf-8-sig')
        for field in ('hotUpdateDllCompileOutputRootDir','strippedAOTDllOutputRootDir'):
            require(re.search(r'^  '+field+r': HybridCLRData/',settings_text,re.M),'Unsupported generated output layout: '+field)
        result={'project':str(project),'config':str(config),'projectFiles':index,'configFiles':config_index,
                'platform':platform,'hotAssemblies':hot,'lubanVersion':lock['version']}
        return result,{}

    def choose(self):
        source=self.stage_value('sources');project=Path(source['project'])
        semantic=source_entries(source['projectFiles'])
        self.input_key=fingerprint({'project':semantic,'config':source['configFiles'],'tools':build_tools(self.tool_identity)})
        base=base_inputs(source['projectFiles'],project,source['hotAssemblies'],self.tool_identity,source['platform'])
        self.external_guids=sorted(k.split(':',1)[1] for k in base if k.startswith('external-guid:'))
        self.base_key=fingerprint(base)
        new_base=bool(getattr(self.args,'new_base',False))
        records=[]
        self._empty_theme_verified={}
        if self.registry.exists() and not new_base:
            heads={}
            for path in sorted(self.registry.glob('*.json'),reverse=True):
                record=read(path)
                require(record.get('schema')==2,'Unsupported cache record schema')
                require(record.get('metadataChecksum')==fingerprint({k:v for k,v in record.items() if k!='metadataChecksum'}),'Cached metadata checksum differs')
                previous=heads.get(record['baseVersion'])
                if previous is None or record.get('completed','')>previous.get('completed',''):heads[record['baseVersion']]=record
            # An old input must never select a superseded pointer from the same
            # base. If input differs from its head, rebuild content on that head.
            for record in heads.values():
                record=self.project_repaired_base_identity(record)
                # Reindex an existing successful V2 base from its original frozen
                # source inventories. Never rebuild just because cache rules changed.
                if record.get('inputPolicy')!=INPUT_POLICY:
                    record=self.reindex_record(record)
                record=self.project_empty_theme_base_identity(record,base)
                records.append(record)
        records.sort(key=lambda row:row.get('completed',''),reverse=True)
        for record in records:
            if record['inputKey']==self.input_key:
                self.record=self.verified_record(record);self.base_record=record;self.route='reuse';break
        if not self.record:
            for record in records:
                if record['baseKey']==self.base_key:
                    self.base_record=self.verified_record(record);self.route='check-content';break
        if self.base_record:
            self.set_base(self.base_record)
        previous=self.base_record.get('baseInputs',{}) if self.base_record else records[0].get('baseInputs',{}) if records else {}
        diff=[{'input':k,'change':'added' if k not in previous else 'removed' if k not in base else 'changed'}
              for k in sorted(set(previous)|set(base)) if previous.get(k)!=base.get(k)]
        write(self.run/'base-inputs.json',base)
        plan={'route':self.route,'inputKey':self.input_key,'baseKey':self.base_key,'baseInputs':base,'baseInputChanges':diff,
              'baseRecord':self.base_record,'exactRecord':self.record,'externalGuids':self.external_guids,
              'requestedNewBase':new_base,'selectionReason':'User explicitly requested a new base; no cached base selected' if new_base else 'Automatic content comparison'}
        if new_base:print('New base explicitly requested; keeping existing packages and selecting a new export.',flush=True)
        write(self.run/'plan.json',plan)
        return plan, self.artifact(self.run/'plan.json')

    def project_repaired_base_identity(self,record):
        """Read-only projection of the recorded 2.3.6 GUID-only upgrade."""
        old=record.get('baseInputs',{}).get('tools',{})
        corrected=build_tools(record['toolIdentity'],base=True)
        if record.get('runnerVersion')!='svn-url-pipeline-2.3.6' or old==corrected:return record
        expected=copy.deepcopy(old);expected['adapter']=corrected.get('adapter')
        require(old.get('adapter')=='e3d03c5631e85f6648463d39482aa67f8a1ebcc86f93aee9eef1c3bf5ef6a9b5' and
                corrected.get('adapter')=='edae26411fb652adcc207f2ee7ea5e52610674c4994334e6ddb9871d786d4d24' and
                expected==corrected,'Unrelated repaired-base tool change')
        self.verified_record(record)
        origin=Path(record['manifest']).parent.parent
        patch=read(origin/'logs/export-meta-patch-2.3.6.json');result=read(origin/'result.json')
        require(patch['repairComplete'] and patch['tools']==record['toolIdentity'] and
                patch['inputSha256']==sha(origin/'input.json') and result.get('status')=='succeeded',
                'Repaired base lacks successful upgrade evidence')
        projected=copy.deepcopy(record);projected['baseInputs']['tools']=corrected
        projected['baseKey']=fingerprint(projected['baseInputs'])
        source=result['stages']['sources']['value'];configuration=result['stages']['configuration']['value']
        projected['codeKey']=self.code_identity(source,Path(configuration['path'])/'code',projected['baseKey'])
        projected['metadataChecksum']=fingerprint({k:v for k,v in projected.items() if k!='metadataChecksum'})
        return projected

    def reindex_record(self,record):
        # Read-only projection; original record and original delivery stay untouched.
        self.verified_record(record)
        origin=Path(record['manifest']).parent.parent
        result=read(origin/'result.json')
        require(result.get('status')=='succeeded','Cannot reuse an unfinished original run')
        source=result['stages']['sources']['value']
        project=Path(source['project'])
        current=self.stage_value('sources')
        for folder,index in (('project','projectFiles'),('config','configFiles')):
            same=current.get(folder)==source[folder] and current.get(index)==source[index]
            require(same or inventory(source[folder])==source[index],'Original frozen source differs; cannot reindex base')
        old=copy.deepcopy(record)
        base=base_inputs(source['projectFiles'],project,source['hotAssemblies'],record['toolIdentity'],source['platform'])
        old.update(inputPolicy=INPUT_POLICY,baseInputs=base,baseKey=fingerprint(base),
            inputKey=fingerprint({'project':source_entries(source['projectFiles']),'config':source['configFiles'],'tools':build_tools(record['toolIdentity'])}))
        configuration=result['stages']['configuration']['value']
        old['codeKey']=self.code_identity(source,Path(configuration['path'])/'code',old['baseKey'])
        old['metadataChecksum']=fingerprint({k:v for k,v in old.items() if k!='metadataChecksum'})
        return old

    def project_empty_theme_base_identity(self,record,base):
        key='Assets/WeChatStartup/ThemeAssets.meta';previous=record.get('baseInputs',{})
        if key not in previous or {k:v for k,v in previous.items() if k!=key}!=base:return record
        origin=Path(record['manifest']).parent.parent;result=read(origin/'result.json')
        require(result.get('status')=='succeeded','Cannot project an unfinished base')
        source=result['stages']['sources']['value'];index=source['projectFiles']
        expected=previous[key]
        if index.get(key)!=expected:return record
        require(re.fullmatch(r'[0-9a-f]{64}',expected['sha256']) is not None,'Invalid frozen meta digest')
        meta=self.cache/'source-proofs'/(expected['sha256']+'.meta')
        require(meta.is_file(),'Missing archived empty startup folder proof; do not infer a new base from a mutable workspace')
        require(meta.stat().st_size==expected['size'] and sha(meta)==expected['sha256'],'Archived startup folder proof changed')
        if any(k.startswith(key[:-5]+'/') for k in index):return record
        current=self.stage_value('sources')
        proof_key=(self.input_key,expected['sha256'])
        proofs=getattr(self,'_empty_theme_verified',{})
        if proof_key not in proofs:
            proofs[proof_key]=empty_theme_folder_meta(current['projectFiles'],Path(current['project']),meta.read_text(encoding='utf-8-sig'))
            self._empty_theme_verified=proofs
        if not proofs[proof_key]:return record
        self.verified_record(record)
        projected=copy.deepcopy(record);projected['baseInputs']=base;projected['baseKey']=fingerprint(base)
        configuration=result['stages']['configuration']['value']
        projected['codeKey']=self.code_identity(source,Path(configuration['path'])/'code',projected['baseKey'])
        projected['metadataChecksum']=fingerprint({k:v for k,v in projected.items() if k!='metadataChecksum'})
        return projected

    def require_base_approval(self):
        plan=self.stage_value('plan');compatibility=self.result['stages'].get('compatibility',{}).get('value')
        binding={'runId':self.run_id,'inputSha256':sha(self.run/'input.json'),'tools':self.tool_identity,
                 'baseKey':plan['baseKey'],'changes':plan['baseInputChanges'],
                 'requestedNewBase':plan.get('requestedNewBase',False),
                 'compatibility':None if compatibility is None else {k:compatibility.get(k) for k in ('compatible','reason','unprovenRequirements')},
                 'compatibilitySha256':None if compatibility is None else fingerprint(compatibility),
                 'reason':'Runtime compatibility rejected' if compatibility and not compatibility['compatible'] else
                          'Explicit new base request' if plan.get('requestedNewBase') else
                          'Base inputs changed' if plan['baseInputChanges'] else 'No verified reusable base'}
        request=fingerprint(binding);report={'requestId':request,'binding':binding,
            'status':'awaiting-base-approval','instruction':'Explain necessity to the user; only after explicit approval resume this run with --approve-base '+request}
        write(self.run/'base-necessity.json',report)
        failure_run=getattr(self.args,'user_confirmed_base_failure',None)
        if failure_run:
            require(getattr(self.args,'allow_unproven_content',False) and getattr(self.args,'new_base',False),
                    'Conditional device fallback requires the authorized device-validation policy and explicit new-base mode')
            require(re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}',failure_run) is not None,'Invalid confirmed failure run ID')
            previous=core.ROOT/'runs'/failure_run;prior=read(previous/'result.json');prior_input=read(previous/'input.json')
            require(prior.get('status')=='succeeded' and prior.get('delivery',{}).get('compatibilityStatus')=='pending-device-validation',
                    'Confirmed failure must name a successfully published old-base device candidate')
            require(prior_input['sources']==read(self.run/'input.json')['sources'] and prior_input['tools']==self.tool_identity,
                    'Confirmed device failure source/tool identity differs')
            report.update(status='authorized-conditional-device-fallback',failureRun=failure_run,
                          authorization='Caller asserts user-confirmed base capability failure; network/configuration errors do not qualify')
            write(self.run/'base-necessity.json',report)
            write(self.run/'base-approval-used.json',{'requestId':request,'failureRun':failure_run,'inputSha256':binding['inputSha256'],
                                                   'authorization':'existing user conditional approval, no repeat approval'})
            return
        if getattr(self.args,'approve_base',None)!=request:
            raise BaseApprovalRequired('New base requires explicit user approval: '+str(self.run/'base-necessity.json'))
        require(bool(self.args.resume),'Base approval must resume the reviewed frozen run')
        write(self.run/'base-approval-used.json',{'requestId':request,'inputSha256':binding['inputSha256'],'scope':'this frozen run only'})

    def code_identity(self,source,generated,base_key):
        roots=[row['root']+'/' for row in source['hotAssemblies']]
        code={k:v for k,v in source['projectFiles'].items() if any(k.startswith(root) for root in roots) and not k.startswith('Assets/Scripts/csharp/login/cfg/')}
        return fingerprint({'hot':code,'generatedCode':inventory(generated),'base':base_key})

    def set_base(self,record):
        public=record['publicRoot']
        require(public.startswith(core.PUBLIC+'svn-pipeline-r1/') and public.endswith('/'),'Cached base points outside test namespace')
        self.public=public;self.base=record['baseVersion']
        self.key_prefix=public[len(core.PUBLIC):]
        self.key_prefix='Starfront/'+self.key_prefix
        self.result['publicRoot']=self.public

    def configure(self):
        source=self.stage_value('sources')
        if self.args.resume or self.result['stages']['configure']['attempt']>1:
            require(inventory(source['project'])==source['projectFiles'] and inventory(source['config'])==source['configFiles'], 'Frozen source cache changed before materialization')
        require(self.project.resolve().is_relative_to(self.output_root.resolve()),'Workspace outside runner root')
        self.project.mkdir(parents=True,exist_ok=True)
        raw=Path(source['project'])
        for directory,folders,_ in os.walk(raw):
            folders[:]=[name for name in folders if name not in ('.svn','__pycache__')]
            relative=Path(directory).relative_to(raw)
            if not relative.parts:folders[:]=[name for name in folders if name in ('Assets','Packages','ProjectSettings','ConfigResource','Tools')]
            if relative.parts and relative.parts[0] in ('Assets','Packages','ProjectSettings','ConfigResource','Tools'):
                workspace_child(self.project,relative).mkdir(parents=True,exist_ok=True)
        current={}
        for folder in ('Assets','Packages','ProjectSettings','ConfigResource','Tools'):
            current.update({folder+'/'+k:v for k,v in workspace_files(self.project/folder).items()})
        def managed(entries):
            injected=('Assets/Editor/SvnUrlPipelineAdapter.cs','Assets/Editor/SvnUrlPipelineAdapter.cs.meta')
            return {k:v for k,v in source_entries(entries).items() if k not in injected and '__pycache__' not in Path(k).parts
                    and not k.startswith('Assets/AddressableAssetsData/WebGL/') and not k.endswith(('.pyc','.log'))}
        wanted=managed(source['projectFiles'])
        synced=sync_files(self.project,{k:(Path(source['project'])/k,v['sha256']) for k,v in wanted.items()},managed(current))
        conf_path=self.project/'ConfigResource/luban.conf'
        write_changed(conf_path,remap_luban(read(conf_path),source['config'],conf_path.parent,self.project))
        platform=copy.deepcopy(source['platform']);platform['bootstrapUrl']=self.public+'bootstrap.json';platform['cdnRoot']=str(self.out/'cdn')
        platform['buildRelease']={'deployment':{'kind':'cos','bucket':core.BUCKET,'region':'ap-guangzhou',
            'projectSubdirectory':self.key_prefix.rstrip('/'),'publicRoot':self.public},'pipelineRun':str(self.run)}
        write_changed(self.project/'ProjectSettings/FrameworkPlatform.json',platform)
        copy_changed(self.tools_dir/'PipelineAdapter.cs',self.project/'Assets/Editor/SvnUrlPipelineAdapter.cs')
        module='Tools/ResourceGovernance/generated_technical_rules.py'
        copy_changed(self.tools_dir/'output_validator.py',self.project/module)
        lock_path=self.project/'Tools/ResourceGovernance/ResourceGovernance.lock.json'
        lock=read(lock_path);require(module in lock['files'],'Missing output validation lock')
        lock['files'][module]=sha(self.project/module);write_changed(lock_path,lock)
        write(self.run/'adaptations.json',{'configSource':source['config'],'platform':platform,
            'workingProject':str(self.project),'sourceSync':synced,'unityCachePresent':(self.project/'Library').is_dir(),
            'changes':['explicit Luban schema/data paths','test environment','V2 adapter','current-output validation and paired lock']})
        write(self.run/'protected-inputs.json',self.protected_inputs())
        return None,{**self.artifact(self.run/'adaptations.json'),**self.artifact(self.run/'protected-inputs.json')}

    def configuration(self):
        source=self.stage_value('sources');conf=self.project/'ConfigResource'
        output=self.out/('configuration-'+str(self.result['stages']['configuration']['attempt']))
        self.command('luban',[self.settings['dotnet'],'exec','--fx-version','8.0.34','--roll-forward','Disable',self.project/'Tools/Luban/Luban.dll',
            '-t','client','-d','json','-c','cs-simple-json','--conf',conf/'luban.conf',
            '-x','outputCodeDir='+str(output/'code'),'-x','outputDataDir='+str(output/'data')],cwd=conf)
        for path in (output/'data').glob('*.json'):read(path)
        self.code_key=self.code_identity(source,output/'code',self.base_key)
        return {'codeKey':self.code_key,'path':str(output)},self.artifact(output)

    def install_configuration(self,output):
        source=self.stage_value('sources')
        for kind,relative in [('code','Assets/Scripts/csharp/login/cfg'),('data','Assets/ConfigBin')]:
            generated=output/kind;require(generated.is_dir() and any(generated.rglob('*')),'Empty generated config '+kind)
            target=self.project/relative
            sync_tree(generated,target)
            original=Path(source['project'])/relative
            for path in list(target.rglob('*')):
                meta=original/(path.relative_to(target).as_posix()+'.meta')
                if meta.is_file():copy_changed(meta,Path(str(path)+'.meta'))

    def unity(self,stage):
        observed=self.protected_inputs();expected=read(self.run/'protected-inputs.json')
        if getattr(self,'export_meta_patch',None):
            patch=read(self.export_meta_patch);adapter='Assets/Editor/SvnUrlPipelineAdapter.cs'
            original=read(self.run/'input.json')['tools']['v2']['PipelineAdapter.cs']
            require(patch['repairComplete'] and patch['tools']==self.tool_identity and
                    expected.get(adapter)=={'sha256':original},'Unexpected protected adapter baseline')
            expected[adapter]={'sha256':self.tool_identity['v2']['PipelineAdapter.cs']}
        changed=[key for key in set(observed)|set(expected) if observed.get(key)!=expected.get(key)]
        require(not changed,'Materialized source/tool inputs changed: '+', '.join(sorted(changed)[:8]))
        self.verify_generated_configuration()
        attempt=self.result['stages']['unity-'+stage]['attempt']
        log=self.run/f'logs/unity-{stage}-{attempt}.native.log';receipt=self.run/f'logs/unity-{stage}-{attempt}.json'
        export=self.out/f'export-{attempt}'
        platform=read(self.project/'ProjectSettings/FrameworkPlatform.json');platform['cdnRoot']=str(self.out/f'cdn-{stage}-{attempt}')
        require(platform['buildRelease'].get('pipelineRun')==str(self.run),'Unity workspace belongs to another run; prepare again')
        write(self.project/'ProjectSettings/FrameworkPlatform.json',platform)
        self.command('unity-'+stage,[self.settings['unity'],'-batchmode','-nographics','-buildTarget','WebGL','-projectPath',self.project,
            '-executeMethod','SvnUrlPipelineAdapter.Run','-logFile',log,'-pipelineStage',stage,'-pipelineBase',self.base,'-pipelineRelease',self.release,
            '-pipelineRuntime',self.run/'runtime/merged/libil2cpp','-pipelineReceipt',receipt,'-pipelineManifest',self.out/'manifest.json',
            '-pipelineSource',self.stage_value('sources')['project'],
            '-pipelineExport',export,'-pipelinePublic',self.public,'-pipelineExternalGuids',','.join(self.external_guids),'-pipelineBaseManifest',
            self.run/'content-base-manifest.json' if stage=='content' else self.base_record['manifest'] if self.base_record else self.out/'manifest.json'],timeout=10800)
        parsed=read(receipt);require(parsed.get('status')=='succeeded' and parsed.get('stage')==stage,'Current Unity receipt failed')
        native=log.read_text(encoding='utf-8',errors='replace')
        require(not re.search(r'error CS\d+|Aborting batchmode',native,re.I),'Unity native failure')
        artifacts=self.artifact(receipt);value={}
        if stage in ('compile','generate'):
            compiled=self.generated_setting('hotUpdateDllCompileOutputRootDir')/'WebGL'
            target=self.out/('compiled-'+stage+'-'+str(attempt));target.mkdir(parents=True)
            for row in self.stage_value('sources')['hotAssemblies']:
                name=row['name']+'.dll';shutil.copyfile(compiled/name,target/name)
            value['compiled']=str(target);artifacts.update(self.artifact(target))
        if stage=='generate':
            artifacts.update(self.artifact(self.out/'manifest.json'))
            metadata=self.out/'base-metadata';core.copy_tree(self.project/'Assets/HotUpdateBytes/aot',metadata/'assets')
            core.copy_tree(self.generated_setting('strippedAOTDllOutputRootDir')/'WebGL',metadata/'compiler')
            shutil.copyfile(self.project/'Assets'/self.generated_setting('outputAOTGenericReferenceFile').relative_to(self.project),metadata/'AOTGenericReferences.cs')
            artifacts.update(self.artifact(metadata));value['metadata']=str(metadata)
        if stage in ('content','export'):
            cdn=Path(platform['cdnRoot']);artifacts.update(self.artifact(cdn));artifacts.update(self.artifact(self.out/'manifest.json'))
            value['cdn']=str(cdn)
            if stage=='export':value['export']=str(export);artifacts.update(self.artifact(export))
        return value,artifacts

    def capabilities(self,compiled):
        editor=Path(self.settings['unity']).parent
        mono=editor/'Data/MonoBleedingEdge/bin/mono.exe';compiler=editor/'Data/MonoBleedingEdge/lib/mono/4.5/csc.exe'
        cecil=editor/'Data/il2cpp/build/deploy/Mono.Cecil.dll'
        directory=self.run/'analyzer';directory.mkdir(exist_ok=True)
        shutil.copyfile(cecil,directory/'Mono.Cecil.dll')
        exe=directory/'InspectAssembly.exe'
        facade=editor/'Data/MonoBleedingEdge/lib/mono/4.5/Facades/netstandard.dll'
        if not exe.exists():
            self.command('compile-analyzer',[mono,compiler,'-nologo','-target:exe','-r:'+str(cecil),'-r:'+str(facade),'-out:'+str(exe),self.tools_dir/'InspectAssembly.cs'])
        names=[row['name'] for row in self.stage_value('sources')['hotAssemblies']]
        args=[mono,exe,','.join(names)]+[Path(compiled)/(name+'.dll') for name in names]
        if self.base_record:args+=['--aot='+str(Path(self.base_record['metadata'])/'compiler')]
        output=self.command('inspect-capabilities',args)
        return sorted(set(output.lstrip('\ufeff').splitlines()))

    def content_compatibility(self):
        base=self.base_record
        bridge=None
        if self.code_key==base['codeKey']:
            self.compiled=base['compiled'];self.requirements=base['capabilities'];compatible=True;missing=[]
            prior=base.get('delivery',{})
            if prior.get('compatibilityStatus')=='pending-device-validation':
                compatible=False;missing=prior['unknownRequirements']
        else:
            compiled=self.stage('unity-compile',20,lambda:self.unity('compile'))['compiled']
            self.compiled=compiled;self.requirements=self.capabilities(compiled)
            # Retain prior call evidence, supplement it with authenticated shipped
            # M2N registries, and keep symbol/callback checks independent.
            baseline=self.capabilities(base['compiled'])
            bridge=bridge_evidence.from_record(base,self.requirements,compiled=self.compiled)
            compatible,missing=capabilities_compatible(baseline,self.requirements,bridge)
        report={'compatible':compatible,'reason':'Base input hashes match; runtime symbols and native call evidence are covered' if compatible else 'Selected base is missing symbols or lacks verified bridge/callback evidence',
                'unprovenRequirements':missing,'compiled':self.compiled,'capabilities':self.requirements}
        report['state']=compatibility_state(compatible,missing,bridge)
        report['selectedBase']=base['baseVersion']
        if bridge is not None:report['bridgeEvidence']=bridge
        write(self.run/'compatibility.json',report)
        return report,self.artifact(self.run/'compatibility.json')

    def use_pending_device_candidate(self,report):
        require(report.get('state',compatibility_state(report['compatible'],report['unprovenRequirements'],report.get('bridgeEvidence')))=='unknown',
                'Known incompatibility cannot use pending device route')
        if not getattr(self.args,'allow_unproven_content',False):
            raise CompatibilityUnknown('Compatibility unknown; no new base selected. Use --allow-unproven-content only under the approved old-base device-validation policy')
        self.pending_device={'compatibilityStatus':'pending-device-validation','deviceStatus':'pending-device-validation','unknownRequirements':report['unprovenRequirements'],
                             'selectedBase':self.base_record['baseVersion']}
        self.result.update(self.pending_device)

    def seed_content(self):
        base=self.base_record
        self.verified_record(base)
        metadata=Path(base['metadata']);manifest=read(base['manifest'])
        origin=Path(base['minigameDirectory']).parents[2]
        original=read(origin/'cache-record.json')
        require(original.get('metadataChecksum')==fingerprint({k:v for k,v in original.items() if k!='metadataChecksum'}),
                'Original base metadata record checksum differs')
        require(manifest.get('baseVersion')==base['baseVersion']==original['baseVersion'] and
                base['metadata']==original['metadata'] and base['artifacts'][str(metadata)]==original['artifacts'][str(metadata)],
                'Supplemental metadata must belong to the selected original base')
        extra=sorted({value.split(':',1)[1]+'.dll' for value in self.requirements if value.startswith('generic-owner:')}-set(manifest['aot']))
        manifest['aot']+=extra
        expected=base['artifacts'][str(metadata)];sources=[]
        for name in manifest['aot']:
            require(Path(name).name==name and name.endswith('.dll'),'Unsafe base metadata name')
            asset=metadata/'assets'/(name+'.bytes')
            relative='assets/'+name+'.bytes' if asset.is_file() else 'compiler/'+name
            source=metadata/relative
            require(source.is_file() and relative in expected,'Missing original-base supplemental metadata: '+name)
            require(sha(source)==expected[relative]['sha256'],'Original-base supplemental metadata changed: '+name)
            sources.append((name,source,expected[relative]['sha256']))
        text=(metadata/'AOTGenericReferences.cs').read_text(encoding='utf-8-sig')
        section=re.search(r'// \{\{ AOT assemblies(.*?)// \}\}',text,re.S)
        require(section is not None,'Missing original AOT metadata section')
        update_reference=re.findall(r'"([^"\r\n]+\.dll)"',section.group(1))!=manifest['aot']
        if update_reference:
            replacement='// {{ AOT assemblies\npublic static readonly System.Collections.Generic.IReadOnlyList<string> PatchedAOTAssemblyList = new System.Collections.Generic.List<string> {\n'+''.join('"'+name+'",\n' for name in manifest['aot'])+'};\n// }}'
            text=re.sub(r'// \{\{ AOT assemblies.*?// \}\}',lambda _:replacement,text,count=1,flags=re.S)
        for name in ('assets','compiler'):
            source=metadata/name
            target=self.project/'Assets/HotUpdateBytes/aot' if name=='assets' else self.generated_setting('strippedAOTDllOutputRootDir')/'WebGL'
            sync_tree(source,target)
        reference=self.project/'Assets'/self.generated_setting('outputAOTGenericReferenceFile').relative_to(self.project)
        reference.parent.mkdir(parents=True,exist_ok=True)
        if update_reference:
            data=text.encode('utf-8')
            if not reference.is_file() or reference.read_bytes()!=data:reference.write_bytes(data)
        else:copy_changed(metadata/'AOTGenericReferences.cs',reference)
        for name,source,digest in sources:
            target=self.project/'Assets/HotUpdateBytes/aot'/(name+'.bytes')
            copy_changed(source,target)
            require(sha(target)==digest,'Materialized base metadata differs: '+name)
        write(self.run/'content-base-manifest.json',manifest)
        destination=self.generated_setting('hotUpdateDllCompileOutputRootDir')/'WebGL';destination.mkdir(parents=True,exist_ok=True)
        sync_tree(self.compiled,destination)

    def package(self):
        if self.route=='content':
            built=self.stage_value('unity-content');export=None
        else:
            built=self.stage_value('unity-export');export=Path(built['export'])
        manifest=read(self.out/'manifest.json')
        require(manifest['baseVersion']==self.base and manifest['release']==self.release,'Generated manifest identity differs')
        upload=self.out/('upload-'+str(self.result['stages']['package']['attempt']))
        core.copy_tree(built['cdn'],upload)
        if export:
            package=read(export/'minigame/project.config.json')
            require(package['appid']==self.stage_value('sources')['platform']['appId'],'Exported AppID differs')
            for path in (export/'webgl').iterdir():
                if path.is_dir():core.copy_tree(path,upload/path.name)
                else:shutil.copy2(core.filesystem_path(path),core.filesystem_path(upload/path.name))
            directory=export/'minigame';zip_path=self.out/'minigame-import.zip'
            shutil.make_archive(str(zip_path.with_suffix('')),'zip',directory)
        else:
            directory=Path(self.base_record['minigameDirectory']);zip_path=Path(self.base_record['zipPath'])
        write(upload/self.base/'current.json',manifest)
        if not self.base_record or self.route=='base':
            write(upload/'bootstrap.json',{'bases':[{'baseVersion':self.base,'manifestUrl':self.base+'/current.json'}]})
        index=inventory(upload);require(any(k.endswith('.bundle') for k in index),'No bundled resources')
        write(self.out/'artifact-index.json',index);write(self.out/'upload-location.json',{'path':str(upload)})
        delivery={'runId':self.run_id,'route':self.route,'baseVersion':self.base,'contentVersion':self.release,
                  'minigameDirectory':str(directory),'zipPath':str(zip_path),'bootstrapUrl':self.public+'bootstrap.json',
                  'publicRoot':self.public,'appId':self.stage_value('sources')['platform']['appId'],'deviceStatus':'not-yet-tested'}
        delivery.update(getattr(self,'pending_device',{}))
        write(self.out/'delivery.json',delivery)
        artifacts={**self.artifact(upload),**self.artifact(self.out/'artifact-index.json'),**self.artifact(self.out/'upload-location.json')}
        if export:artifacts.update(self.artifact(zip_path))
        return delivery,artifacts

    def snapshot(self):
        key=self.base+'/current.json'
        data=core.fetch(self.public+key)
        expected=None if data is None else core.digest(data)
        if self.base_record:
            require(expected==self.base_record['pointerSha256'],'Remote content changed since selected base record; refuse stale activation')
        write(self.run/'remote-baseline.json',{'key':key,'sha256':expected})
        return None,self.artifact(self.run/'remote-baseline.json')

    def activate(self):
        require(self.stage_value('remote-capability')['binding']==self.cos_binding(),'COS binding changed; stop before activation')
        index=read(self.out/'artifact-index.json');pointer=self.base+'/current.json'
        for key,entry in index.items():
            if key not in (pointer,'bootstrap.json'):self.remote_check(key,entry['sha256'])
        baseline=read(self.run/'remote-baseline.json');actual=core.fetch(self.public+pointer)
        observed=None if actual is None else core.digest(actual)
        require(observed in (baseline['sha256'],index[pointer]['sha256']),'Remote pointer changed during build; refuse overwrite')
        if not self.base_record or self.route=='base':
            self.upload_one(pointer,index[pointer]['sha256'],pointer=True)
            self.upload_one('bootstrap.json',index['bootstrap.json']['sha256'],pointer=True)
        elif observed!=index[pointer]['sha256']:
            # Only the selected test base's current pointer is mutable. No bootstrap
            # update and no public namespace writes. This is not a distributed CAS.
            path=self.upload_root()/pointer
            require(sha(path)==index[pointer]['sha256'],'Local current manifest changed before activation')
            self.command('cos-activate-test-content',[self.settings['coscli'],'cp',path,
                'cos://'+core.BUCKET+'/'+self.key_prefix+pointer,'-c',self.settings['cosConfig'],'--disable-log',
                '--process-log=false','--fail-output=false','--check-point=false','--meta','Cache-Control:no-cache,no-store,must-revalidate'],private=True)
            self.remote_check(pointer,index[pointer]['sha256'])
        write(self.run/'activation.json',{'baseVersion':self.base,'release':self.release,'baseline':baseline,'activated':core.now(),
              'scope':'selected independent test base only','crossMachineCAS':False})
        return None,self.artifact(self.run/'activation.json')

    def verify(self):
        index=read(self.out/'artifact-index.json')
        for key,entry in index.items():
            if key!='bootstrap.json':self.remote_check(key,entry['sha256'])
        boot=core.fetch(self.public+'bootstrap.json')
        if 'bootstrap.json' in index:
            require(boot is not None and core.digest(boot)==index['bootstrap.json']['sha256'],'Remote bootstrap changed')
        require(boot is not None and any(e['baseVersion']==self.base and e['manifestUrl']==self.base+'/current.json' for e in json.loads(boot)['bases']),
                'Selected base is absent from bootstrap')
        delivery=read(self.out/'delivery.json');delivery.update(remoteStatus='verified',verified=core.now(),files=len(index))
        write(self.out/'delivery.json',delivery)
        return delivery,{}

    def remember(self):
        delivery=read(self.out/'delivery.json');upload=self.upload_root();artifacts={}
        # Registry points at original files, never copies exported directories/ZIPs.
        if self.base_record and self.route=='content':
            metadata=self.base_record['metadata']
        else:metadata=self.stage_value('unity-generate')['metadata']
        for path in (upload,Path(delivery['minigameDirectory']),Path(delivery['zipPath']),Path(metadata),Path(self.compiled),self.out/'manifest.json'):
            artifacts[str(path)]=inventory(path) if path.is_dir() else sha(path)
        if self.base_record and self.route=='content':
            # Keep the original delivered payload baseline, not DevTools metadata.
            original=delivery['minigameDirectory']
            artifacts[original]=self.base_record['artifacts'][original]
        record={'schema':2,'runnerVersion':VERSION,'inputKey':self.input_key,'baseKey':self.base_key,'toolIdentity':self.tool_identity,
                'inputPolicy':INPUT_POLICY,'baseInputs':self.stage_value('plan')['baseInputs'],
                'baseVersion':self.base,'release':self.release,'publicRoot':self.public,'manifest':str(self.out/'manifest.json'),
                'metadata':str(metadata),'compiled':self.compiled,'codeKey':self.code_key,
                'capabilities':self.base_record['capabilities'] if self.base_record and self.route=='content' else self.requirements,
                'minigameDirectory':delivery['minigameDirectory'],'zipPath':delivery['zipPath'],'uploadRoot':str(upload),
                'index':str(self.out/'artifact-index.json'),'delivery':delivery,'artifacts':artifacts,
                'pointerSha256':sha(upload/self.base/'current.json'),'completed':core.now()}
        record['metadataChecksum']=fingerprint(record)
        self.registry.mkdir(parents=True,exist_ok=True);write(self.registry/(self.run_id+'.json'),record)
        write(self.run/'cache-record.json',record)

    def execute(self):
        import msvcrt
        print('Pipeline '+VERSION+' | '+str(Path(__file__).resolve())+' | run '+self.run_id,flush=True)
        self.run.mkdir(parents=True,exist_ok=bool(self.args.resume));self.out.mkdir(exist_ok=True)
        with (core.ROOT/'test-environment.lock').open('a+b') as lock:
            lock.seek(0)
            if not lock.read(1):lock.write(b'0');lock.flush()
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            try:
                environment=self.identity()
                self.tool_identity={'executables':environment['externalTools'],'modules':environment['externalTrees'],
                    'runtimePins':environment['runtimeSources'],'coreRunner':sha(core.ROOT/'runner.py'),'v2':tool_files()}
                if self.args.resume:
                    frozen=read(self.run/'input.json')
                    require(frozen['requestedUrls']=={'client':svn_url(self.args.client_url),'config':svn_url(self.args.config_url)},'Resume URLs differ')
                    verify_resume_revisions(self.args,frozen)
                    require(frozen.get('requestedNewBase',False)==bool(getattr(self.args,'new_base',False)),'Resume new-base choice differs')
                    require(frozen.get('requestedUnprovenContent',False)==bool(getattr(self.args,'allow_unproven_content',False)),'Resume device-validation policy differs')
                    require(frozen.get('userConfirmedBaseFailure')==getattr(self.args,'user_confirmed_base_failure',None),'Resume confirmed failure scope differs')
                    if frozen['runnerVersion']!=VERSION or frozen['tools']!=self.tool_identity:self.accept_export_meta_patch(frozen)
                    self.source_info=frozen['sources'];self.result=read(self.run/'result.json')
                    for name in ('error','failedStage','traceback','exitCode','ended'):self.result.pop(name,None)
                else:
                    self.source_info={'client':self.freeze_url(self.args.client_url,'client'),'config':self.freeze_url(self.args.config_url,'config')}
                    write(self.run/'input.json',{'runnerVersion':VERSION,'requestedUrls':{'client':svn_url(self.args.client_url),'config':svn_url(self.args.config_url)},
                          'sources':self.source_info,'tools':self.tool_identity,'time':core.now(),
                          'requestedNewBase':bool(getattr(self.args,'new_base',False)),
                          'requestedUnprovenContent':bool(getattr(self.args,'allow_unproven_content',False)),
                          'userConfirmedBaseFailure':getattr(self.args,'user_confirmed_base_failure',None)})
                    self.tools_dir.mkdir()
                    for name in PRODUCTION_FILES:shutil.copyfile(HERE/name,self.tools_dir/name)
                for name,expected in self.tool_identity['v2'].items():require(sha(self.tools_dir/name)==expected,'Frozen V2 tool changed')
                self.may_save=True;self.result.update(status='running',runnerVersion=VERSION,sources=self.source_info);self.save()
                if self.args.resume:self.restore_working_sources()
                if getattr(self,'export_meta_patch',None):self.repair_export_meta()
                self.stage('sources',10,self.inspect_sources)
                plan=self.stage('plan',10,self.choose)
                self.input_key=plan['inputKey'];self.base_key=plan['baseKey'];self.base_record=plan['baseRecord'];self.record=plan['exactRecord'];self.route=plan['route']
                self.external_guids=plan['externalGuids']
                if self.base_record:self.set_base(self.base_record)
                if self.route=='base':self.require_base_approval()
                if self.route=='reuse':
                    record=self.verified_record(self.record);self.release=record['release']
                    if record['delivery'].get('compatibilityStatus')=='pending-device-validation':
                        self.use_pending_device_candidate({'compatible':False,'state':'unknown','unprovenRequirements':record['delivery']['unknownRequirements']})
                    self.result['route']='reuse'
                    # Reuse all local paths as-is; only verify the already-published mapping.
                    require(core.digest(core.fetch(self.public+self.base+'/current.json') or b'')==record['pointerSha256'],
                            'Remote mapping changed; cached input must not roll it back')
                    delivery=copy.deepcopy(record['delivery']);delivery.update(runId=self.run_id,route='reuse',reusedFrom=record['delivery']['runId'])
                    write(self.out/'delivery.json',delivery)
                    write(self.out/'artifact-index.json',read(record['index']))
                    write(self.out/'upload-location.json',{'path':record['uploadRoot']})
                    self.stage('deploy',40,self.deploy,reusable=False)
                    delivery=self.stage('verify',50,self.verify,reusable=False)
                else:
                    self.select_workspace()
                    self.stage('configure',10,self.configure);cfg=self.stage('configuration',20,self.configuration);self.code_key=cfg['codeKey']
                    self.install_configuration(Path(cfg['path']))
                    if self.base_record:
                        compatibility=self.stage('compatibility',20,self.content_compatibility)
                        self.compiled=compatibility['compiled'];self.requirements=compatibility['capabilities']
                        if compatibility['compatible']:
                            self.route='content';self.seed_content()
                        elif compatibility.get('state',compatibility_state(False,compatibility['unprovenRequirements'],compatibility.get('bridgeEvidence')))=='unknown':
                            self.use_pending_device_candidate(compatibility)
                            self.route='content';self.seed_content()
                        else:
                            self.require_base_approval()
                            self.route='base';self.base_record=None;self.base='b-'+self.run_id
                            self.public=core.PUBLIC+'svn-pipeline-r1/'+self.run_id+'/'
                            self.key_prefix='Starfront/svn-pipeline-r1/'+self.run_id+'/'
                            platform=read(self.project/'ProjectSettings/FrameworkPlatform.json');platform['bootstrapUrl']=self.public+'bootstrap.json';write(self.project/'ProjectSettings/FrameworkPlatform.json',platform)
                    self.result['route']=self.route;self.result['publicRoot']=self.public;self.save()
                    self.stage('remote-baseline',40,self.snapshot)
                    self.stage('remote-capability',40,self.remote_capability,reusable=False)
                    if self.route=='base':
                        self.stage('runtime',10,self.runtime)
                        self.stage('unity-prepare',20,lambda:self.unity('prepare'))
                        generated=self.stage('unity-generate',20,lambda:self.unity('generate'));self.compiled=generated['compiled']
                        self.requirements=self.capabilities(self.compiled)
                        self.stage('unity-export',30,lambda:self.unity('export'))
                    else:self.stage('unity-content',20,lambda:self.unity('content'))
                    self.stage('package',30,self.package)
                    self.stage('deploy',40,self.deploy,reusable=False)
                    self.stage('activate',40,self.activate,reusable=False)
                    delivery=self.stage('verify',50,self.verify,reusable=False)
                    self.remember()
                self.result.update(status='succeeded',exitCode=0,ended=core.now(),delivery=delivery);self.save()
                print(json.dumps({'status':'succeeded','route':self.result['route'],'delivery':delivery},ensure_ascii=False),flush=True)
                return 0
            finally:
                lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)

    def upload_root(self):
        if self.route=='reuse':
            require(self.record is not None,'Missing original reuse record')
            root=Path(self.record['uploadRoot']).resolve()
            require(str(root) in self.record['artifacts'],'Original upload tree is not indexed')
            return root
        return super().upload_root()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client-url',required=True)
    parser.add_argument('--config-url',required=True)
    parser.add_argument('--client-revision',type=numeric_revision,help='Exact SVN numeric revision; requires --config-revision')
    parser.add_argument('--config-revision',type=numeric_revision,help='Exact SVN numeric revision; requires --client-revision')
    parser.add_argument('--resume')
    parser.add_argument('--approve-base',help='Reviewed base-necessity request ID, only after explicit user approval; requires --resume')
    parser.add_argument('--allow-unproven-content',action='store_true',help='Under explicit user policy, publish unknown-only compatibility on the selected old base for device validation; never overrides actual missing symbols/ABI')
    parser.add_argument('--user-confirmed-base-failure',help='Prior published device candidate run, only after the user confirms base capability failure under an existing conditional fallback authorization; not network/configuration failure')
    parser.add_argument('--new-base',action='store_true',help='Explicitly generate and export a new base instead of reusing a previous package')
    args=parser.parse_args();pipeline=None
    try:
        svn_url(args.client_url);svn_url(args.config_url)
        requested_revisions(args)
        require(not args.approve_base or args.resume,'Base approval requires --resume of the reviewed run')
        require(not args.user_confirmed_base_failure or (args.allow_unproven_content and args.new_base),
                'Confirmed device fallback requires --allow-unproven-content and --new-base')
        pipeline=Pipeline(args);return pipeline.execute()
    except BaseException as error:
        if isinstance(error,CompatibilityUnknown):
            pipeline.result.update(status='pending-device-validation',exitCode=13,error=str(error),ended=core.now());pipeline.save()
            print('UNKNOWN: '+str(error),file=sys.stderr);return 13
        if isinstance(error,BaseApprovalRequired):
            pipeline.result.update(status='awaiting-base-approval',exitCode=12,error=str(error),ended=core.now());pipeline.save()
            print('WAITING: '+str(error),file=sys.stderr);return 12
        code=60 if isinstance(error,KeyboardInterrupt) else pipeline.exit_code if pipeline else 10
        if pipeline and pipeline.may_save:
            pipeline.result.update(status='failed',exitCode=code,error=str(error),failedStage=pipeline.stage_name,traceback=traceback.format_exc());pipeline.save()
        print('FAILED: '+str(error),file=sys.stderr)
        if pipeline:
            write(pipeline.run/('logs/failure-'+uuid.uuid4().hex[:8]+'.json'),{'runnerVersion':VERSION,'error':str(error),
                  'traceback':traceback.format_exc(),'runId':pipeline.run_id,'time':core.now()})
            print('Run ID: '+pipeline.run_id+'; '+('resume with the same URLs and --resume '+pipeline.run_id if (pipeline.run/'input.json').exists() else 'input not frozen; retry without --resume'),file=sys.stderr)
        return code

if __name__=='__main__':sys.exit(main())
