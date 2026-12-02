"""Current-output validation for base and content routes, with dynamic hot assemblies."""
import hashlib
import json
from pathlib import Path
import re

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def load(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def verified_outputs(project, manifest):
    root=Path(project).resolve();run=root.parents[2]
    if root!=run/'client/trunk/Project':raise ValueError('Unsupported isolated build layout')
    platform=load(root/'ProjectSettings/FrameworkPlatform.json')
    context=platform.get('buildRelease',{}).get('pipelineRun')
    if context:
        current=Path(context).resolve()
        if current.parent!=run.parent or not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}',current.name):raise ValueError('Invalid current run context')
        if Path(load(current/'adaptations.json')['workingProject']).resolve()!=root:raise ValueError('Run/project context mismatch')
        run=current
    state=load(run/'out/manifest.json');boot=load(root/'Assets/Resources/GameFrameworkHotUpdateBase.txt')
    if any(not re.fullmatch(r'[A-Za-z0-9_-]+',state.get(k,'')) for k in ('baseVersion','release')):raise ValueError('Unsafe manifest identity')
    if boot['baseVersion']!=state['baseVersion'] or state['resourceRoot']!='releases/'+state['release']+'/' or state['bundleRoot']!='bundles/':raise ValueError('Manifest/boot mismatch')
    settings=(root/'ProjectSettings/HybridCLRSettings.asset').read_text(encoding='utf-8-sig')
    def setting(key):
        match=re.search(r'^  '+key+r': ([^\r\n]+)$',settings,re.M)
        if not match:raise ValueError('Missing output setting')
        value=match[1]
        if '\\' in value or ':' in value or any(p in ('','.','..') for p in value.split('/')):raise ValueError('Unsafe output path')
        return value
    definitions=re.search(r'^  hotUpdateAssemblyDefinitions:\s*\n(.*?)(?=^  \w|\Z)',settings,re.M|re.S)
    if not definitions:raise ValueError('No hot definitions')
    wanted=re.findall(r'guid: ([0-9a-f]{32})',definitions[1]);names={}
    for path in (root/'Assets').rglob('*.asmdef'):
        meta=Path(str(path)+'.meta')
        match=re.search(r'^guid: ([0-9a-f]{32})$',meta.read_text(encoding='utf-8-sig'),re.M) if meta.exists() else None
        if match:names[match[1]]=load(path)['name']+'.dll'
    code=[names[g] for g in wanted]
    if not code or set(code)!=set(state['assemblies']) or len(set(code))!=len(code) or len(set(state['assemblies']))!=len(state['assemblies']):raise ValueError('Hot assembly contract differs')
    # For a content route the AOT reference and metadata are seeded from the
    # matching immutable base; source/target equality remains mandatory.
    ref=root/'Assets'/setting('outputAOTGenericReferenceFile')
    section=re.search(r'// \{\{ AOT assemblies(.*?)// \}\}',ref.read_text(encoding='utf-8-sig'),re.S)
    if not section:raise ValueError('Missing base AOT requirements')
    aot=re.findall(r'"([^"\r\n]+\.dll)"',section[1])
    if not aot or aot!=state['aot'] or len(set(aot))!=len(aot):raise ValueError('AOT requirements differ')
    outputs={}
    for kind,items,directory in [('code',code,setting('hotUpdateDllCompileOutputRootDir')),('aot',aot,setting('strippedAOTDllOutputRootDir'))]:
        for name in items:
            if not re.fullmatch(r'[A-Za-z0-9_.-]+\.dll',name):raise ValueError('Unsafe assembly')
            source=root/directory/'WebGL'/name;target=root/'Assets/HotUpdateBytes'/kind/(name+'.bytes')
            for path in (source,target):
                if not path.resolve().is_relative_to(root) or any(p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()) for p in (path,*path.parents) if p!=root):raise ValueError('Linked/escaped output')
                data=path.read_bytes();offset=int.from_bytes(data[60:64],'little')
                if len(data)<128 or data[:2]!=b'MZ' or data[offset:offset+4]!=b'PE\0\0':raise ValueError('Invalid PE')
            if sha(source)!=sha(target):raise ValueError('Staged bytes differ from current compiler/base output')
            outputs[target.relative_to(root).as_posix()]={'group':'hotUpdate','address':'hotupdate/'+kind+'/'+name,'labels':[]}
    return outputs

def available_outputs(project,manifest):
    try:return verified_outputs(project,manifest)
    except (ValueError,OSError,KeyError,TypeError,IndexError):return {}
