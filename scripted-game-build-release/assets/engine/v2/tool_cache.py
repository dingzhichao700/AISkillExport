"""Normal-change detection for installed tools; complete hashes remain pin-locked."""
import json
import os
import time
from pathlib import Path
import runner as core


def stamps(root):
    root=Path(core.filesystem_path(root))
    core.require(root.is_dir() and not root.is_symlink() and not root.is_junction(),'Missing or linked tool directory: '+str(root))
    result={}
    for directory,folders,files in os.walk(root,followlinks=False):
        for name in folders+files:
            path=Path(directory)/name
            core.require(not path.is_symlink() and not path.is_junction(),'Linked tool file: '+str(path))
        folders[:]=[x for x in folders if x!='.svn']
        for name in files:
            path=Path(directory)/name;info=path.stat()
            result[path.relative_to(root).as_posix()]={'size':info.st_size,'mtime_ns':info.st_mtime_ns}
    core.require(result,'Empty tool directory: '+str(root))
    return result


def summary(entries):
    values={key:{'size':row['size'],'sha256':row['sha256']} for key,row in entries.items()}
    return {'sha256':core.digest(json.dumps(values,sort_keys=True,separators=(',',':')).encode()),
            'files':len(values),'bytes':sum(row['size'] for row in values.values())}


def check_tree(path,expected,cache_dir):
    started=time.monotonic();path=Path(path).resolve();cache=Path(cache_dir)/(core.digest(str(path).encode())+'.json')
    before=stamps(path);saved=None
    try:
        candidate=core.read(cache)
        if candidate.get('schema')==1 and candidate.get('path')==str(path) and candidate.get('expected')==expected and summary(candidate['entries'])==expected:
            saved=candidate
    except (OSError,ValueError,KeyError,TypeError):pass
    old=saved['entries'] if saved else {}
    changed=sorted(key for key,row in before.items() if key not in old or any(old[key].get(k)!=v for k,v in row.items()))
    removed=sorted(set(old)-set(before));entries={}
    mode='full' if saved is None else 'changed-files' if changed or removed else 'cached'
    changed_set=set(changed)
    print('Tool check '+mode+': '+str(path)+' ('+str(len(changed))+' files to hash)',flush=True)
    last=time.monotonic()
    for number,(key,stamp) in enumerate(before.items(),1):
        digest=core.sha(path/key) if key in changed_set else old[key]['sha256']
        entries[key]={**stamp,'sha256':digest}
        if time.monotonic()-last>25:
            print('Tool check: '+str(number)+' / '+str(len(before))+' files',flush=True);last=time.monotonic()
    core.require(stamps(path)==before,'Tool directory changed during verification: '+str(path))
    actual=summary(entries)
    core.require(actual==expected,'Tool runtime/module changed: '+str(path))
    if mode!='cached':core.write(cache,{'schema':1,'path':str(path),'expected':expected,'entries':entries,'checked':core.now()})
    return actual,{'path':str(path),'mode':mode,'files':len(before),'hashed':len(changed),'removed':len(removed),'seconds':round(time.monotonic()-started,3)}
