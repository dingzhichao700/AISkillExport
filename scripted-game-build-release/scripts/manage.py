"""Local deployment and read-only evidence. Never launches the build runner."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
from datetime import datetime

SKILL = Path(__file__).resolve().parents[1]

def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def entries():
    rows = read(SKILL / 'engine-manifest.json')['files']
    base = (SKILL / 'assets/engine').resolve()
    for name, expected in rows.items():
        path = (base / name).resolve()
        if not path.is_relative_to(base) or path == base or sha(path) != expected:
            raise ValueError('Invalid bundled engine: ' + name)
    return rows

def verify(root):
    rows = entries()
    changed = [name for name, expected in rows.items()
               if not (root / name).is_file() or sha(root / name) != expected]
    if changed:
        raise ValueError('Runner differs: ' + ', '.join(changed))
    return {'status': 'verified', 'engineVersion': '2.3.14', 'files': len(rows)}

def install(root, machine, pins):
    rows = entries()
    config = read(machine); lock = read(pins)
    required = {'svn', 'unity', 'dotnet', 'git', 'python', 'coscli', 'cosConfig'}
    if not required.issubset(config) or not {'executables', 'externalTrees', 'runtimeSources'}.issubset(lock):
        raise ValueError('Incomplete project/machine configuration')
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError('Target must be a new or empty directory; no automatic overwrite')
    root.mkdir(parents=True, exist_ok=True)
    for name in rows:
        target = root / name; target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SKILL / 'assets/engine' / name, target)
    shutil.copy2(machine, root / 'machine.json')
    shutil.copy2(pins, root / 'pins.json')
    return {'status': 'installed', 'runnerRoot': str(root), 'files': len(rows),
            'note': 'No tools installed, no build or deployment executed'}

def status(root):
    runs = root / 'runs'
    latest = sorted((p for p in runs.iterdir() if p.is_dir()), reverse=True) if runs.exists() else []
    if not latest:
        return {'status': 'no-runs'}
    run = latest[0]
    try:
        data = read(run / 'result.json')
    except (FileNotFoundError, json.JSONDecodeError):
        return {'status': 'waiting-for-result', 'runId': run.name}
    stages = []
    for name, value in data.get('stages', {}).items():
        row = {'stage': name, 'status': value.get('status'), 'started': value.get('started'), 'ended': value.get('ended')}
        if row['started'] and row['ended']:
            row['seconds'] = (datetime.fromisoformat(row['ended']) - datetime.fromisoformat(row['started'])).total_seconds()
        stages.append(row)
    result = {key: data.get(key) for key in ('runId', 'runnerVersion', 'status', 'started', 'ended', 'sources', 'error')}
    result['stages'] = stages
    if data.get('started') and data.get('ended'):
        result['seconds'] = (datetime.fromisoformat(data['ended']) - datetime.fromisoformat(data['started'])).total_seconds()
    delivery = run / 'out/delivery.json'
    if delivery.exists():
        try:
            result['delivery'] = read(delivery)
        except (FileNotFoundError, json.JSONDecodeError):
            result['deliveryStatus'] = 'being-written'
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('verify', 'install', 'status'))
    parser.add_argument('--runner-root', type=Path, required=True)
    parser.add_argument('--machine', type=Path)
    parser.add_argument('--pins', type=Path)
    args = parser.parse_args()
    if args.action == 'install' and (not args.machine or not args.pins):
        parser.error('install requires --machine and --pins')
    try:
        root = args.runner_root.resolve()
        value = install(root, args.machine, args.pins) if args.action == 'install' else verify(root) if args.action == 'verify' else status(root)
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())



