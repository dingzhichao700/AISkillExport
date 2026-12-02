"""Validate the packaged engine in an isolated deployment, never a live run."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import manage

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--machine', type=Path, required=True)
    parser.add_argument('--pins', type=Path, required=True)
    args = parser.parse_args()
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    with tempfile.TemporaryDirectory(prefix='scripted-build-skill-') as temp:
        target = Path(temp)/'runner'
        manage.install(target, args.machine, args.pins)
        manage.verify(target)
        for directory, pattern in ((manage.SKILL/'scripts','test_manage.py'), (target/'v2','test_pipeline.py')):
            result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(directory), '-p', pattern], env=env)
            if result.returncode:
                return result.returncode
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
