"""Validate current compiler outputs; no legacy producer/path/version binding.

Installed only in the isolated pipeline copy. Other resource and retirement
rules remain unchanged and consume this same verified output list.
"""
import hashlib
import json
from pathlib import Path
import re

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def verified_outputs(project, manifest):
    root = Path(project).resolve()
    run = root.parents[2]
    if root != run / 'client/trunk/Project':
        raise ValueError('Unexpected isolated project layout')
    state = json.loads((run / 'out/manifest.json').read_text('utf-8-sig'))
    boot = json.loads((root / 'Assets/Resources/GameFrameworkHotUpdateBase.txt').read_text('utf-8-sig'))
    for key in ('baseVersion', 'release'):
        if not re.fullmatch(r'[A-Za-z0-9_-]+', state.get(key, '')):
            raise ValueError('Unsafe current build identity')
    if boot.get('baseVersion') != state['baseVersion']:
        raise ValueError('Package and generated base differ')
    if state.get('resourceRoot') != 'releases/' + state['release'] + '/' or state.get('bundleRoot') != 'bundles/':
        raise ValueError('Current build routing differs')
    settings = (root / 'ProjectSettings/HybridCLRSettings.asset').read_text('utf-8-sig')
    def setting(key):
        m = re.search(r'^  ' + key + r': ([^\r\n]+)$', settings, re.M)
        if not m:
            raise ValueError('Missing HybridCLR setting ' + key)
        value = m[1]
        if '\\' in value or ':' in value or any(p in ('', '.', '..') for p in value.split('/')):
            raise ValueError('Unsafe generated output root')
        return value
    ref = root / 'Assets' / setting('outputAOTGenericReferenceFile')
    section = re.search(r'// \{\{ AOT assemblies(.*?)// \}\}', ref.read_text('utf-8-sig'), re.S)
    if not section:
        raise ValueError('Missing generated AOT assembly list')
    aot = re.findall(r'"([^"\r\n]+\.dll)"', section[1])
    code = ['HotUpdateCore.dll', 'Login.dll', 'Main.dll']
    if not aot or len(aot) != len(set(aot)) or state.get('aot') != aot or state.get('assemblies') != code:
        raise ValueError('Build manifest and generated assembly requirements differ')
    result = {}
    for kind, names, directory in [('code', code, setting('hotUpdateDllCompileOutputRootDir')),
                                    ('aot', aot, setting('strippedAOTDllOutputRootDir'))]:
        for name in names:
            if not re.fullmatch(r'[A-Za-z0-9_.-]+\.dll', name):
                raise ValueError('Unsafe assembly name')
            source = root / directory / 'WebGL' / name
            target = root / 'Assets/HotUpdateBytes' / kind / (name + '.bytes')
            for path in (source, target):
                if not path.resolve().is_relative_to(root) or any(p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) for p in (path, *path.parents) if p != root):
                    raise ValueError('Linked or escaped generated output')
                data = path.read_bytes()
                offset = int.from_bytes(data[60:64], 'little')
                if len(data) < 128 or data[:2] != b'MZ' or data[offset:offset+4] != b'PE\0\0':
                    raise ValueError('Invalid generated PE output: ' + name)
            if sha(source) != sha(target):
                raise ValueError('Staged bytes differ from current compiler output: ' + name)
            result[target.relative_to(root).as_posix()] = dict(group='hotUpdate', address='hotupdate/' + kind + '/' + name, labels=[])
    return result

def available_outputs(project, manifest):
    try:
        return verified_outputs(project, manifest)
    except (ValueError, OSError, KeyError, TypeError, IndexError):
        return {}
