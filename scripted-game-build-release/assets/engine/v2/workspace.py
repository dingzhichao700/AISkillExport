"""Small file sync helpers. Unity owns Library; this module never repairs it."""
from pathlib import Path
import os
import shutil
import runner as core


def files(root):
    if not Path(root).exists():return {}
    try:return core.inventory(root)
    except ValueError as error:
        if str(error).startswith('Empty artifact tree:'):return {}
        raise


def child(root,relative):
    root=Path(root).resolve();path=root/relative
    core.require(not Path(relative).is_absolute() and '..' not in Path(relative).parts and path.resolve().is_relative_to(root),'Sync path escapes workspace')
    for item in (path,*path.parents):
        core.require(not item.is_symlink() and not item.is_junction(),'Linked workspace path')
        if item==root:break
    return path


def copy_changed(source,target,expected=None):
    source,target=Path(source),Path(target)
    if target.is_file() and core.sha(target)==(expected or core.sha(source)):return False
    target.parent.mkdir(parents=True,exist_ok=True)
    temporary=target.with_name(target.name+'.pipeline-tmp')
    shutil.copyfile(core.filesystem_path(source),core.filesystem_path(temporary));os.replace(core.filesystem_path(temporary),core.filesystem_path(target))
    return True


def write_changed(path,value):
    import json
    text=json.dumps(value,ensure_ascii=False,indent=2)+'\n';path=Path(path)
    if path.is_file() and path.read_bytes()==text.encode('utf-8'):return
    core.write(path,value)


def sync(root,sources,current=None):
    """sources maps relative names to (original path, SHA256). Keep Unity .meta
    beside retained files; delete removed files and their obsolete .meta only.
    """
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    current=files(root) if current is None else current
    parents={p.as_posix() for name in sources for p in Path(name).parents if p.as_posix()!='.'}
    copied=deleted=0;removed=[]
    for relative in sorted(current):
        if relative in sources or (relative.endswith('.meta') and (relative[:-5] in sources or relative[:-5] in parents)):continue
        path=child(root,relative);path.unlink();removed.append(path.parent);deleted+=1
    for directory in sorted(set(removed),key=lambda p:len(p.parts),reverse=True):
        while directory!=root:
            try:directory.rmdir()
            except OSError:break
            directory=directory.parent
    for relative,(source,digest) in sources.items():
        if current.get(relative,{}).get('sha256')==digest:continue
        copy_changed(source,child(root,relative),digest);copied+=1
    return {'copied':copied,'deleted':deleted,'unchanged':len(sources)-copied}


def sync_tree(source,target):
    return sync(target,{relative:(Path(source)/relative,row['sha256']) for relative,row in files(source).items()})
