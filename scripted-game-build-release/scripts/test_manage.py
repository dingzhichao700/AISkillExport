import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import manage

class ManageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.machine = self.root/'machine.json'; self.pins = self.root/'pins.json'
        self.machine.write_text(json.dumps({k: 'external-path' for k in ('svn','unity','dotnet','git','python','coscli','cosConfig')}))
        self.pins.write_text(json.dumps({'executables': {}, 'externalTrees': {}, 'runtimeSources': {}}))

    def test_deploy_exact_bundle_and_refuse_overwrite(self):
        target = self.root/'runner'
        manage.install(target, self.machine, self.pins)
        self.assertEqual(manage.verify(target)['status'], 'verified')
        before = {p.relative_to(target).as_posix(): p.read_bytes() for p in target.rglob('*') if p.is_file()}
        with self.assertRaisesRegex(ValueError, 'no automatic overwrite'):
            manage.install(target, self.machine, self.pins)
        self.assertEqual(before, {p.relative_to(target).as_posix(): p.read_bytes() for p in target.rglob('*') if p.is_file()})
        (target/'runner.py').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Runner differs'): manage.verify(target)

    def test_read_status_without_writing(self):
        target = self.root/'runner'; run = target/'runs'/'20261119T101854Z-46c4877c'; run.mkdir(parents=True)
        result = run/'result.json'
        self.assertEqual(manage.status(target)['status'], 'waiting-for-result')
        result.write_text(json.dumps({'runId': run.name, 'status':'running', 'stages':{}}))
        before = result.read_bytes(); stamp = result.stat().st_mtime_ns
        with patch.object(manage, 'entries', side_effect=AssertionError('Status must not verify/install bundle')):
            self.assertEqual(manage.status(target)['status'], 'running')
        self.assertEqual(result.read_bytes(), before); self.assertEqual(result.stat().st_mtime_ns, stamp)

    def test_unsafe_bundle_path_rejected(self):
        with patch.object(manage, 'read', return_value={'files': {'../../outside.py': 'bad'}}):
            with self.assertRaisesRegex(ValueError, 'Invalid bundled engine'): manage.entries()

if __name__ == '__main__': unittest.main(verbosity=2)
