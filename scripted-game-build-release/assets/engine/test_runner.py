import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import runner as r
import generated_technical_rules as generated

class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='svn-pipeline-fixture-')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.runner = r.Runner(argparse.Namespace(resume=None, revision=6, platform='WeChat', environment='test'))
        self.runner.run = self.root
        self.runner.out = self.root / 'out'
        self.runner.out.mkdir()

    def test_path_escape_rejected(self):
        for path in ('../bootstrap.json', '/bootstrap.json', 'a//b', 'a/./b', 'C:/x', 'a\\b', 'a?x'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                r.safe_child(self.root, path)

    def test_windows_long_path_copy_and_inventory(self):
        if sys.platform != 'win32':
            self.skipTest('Windows-specific regression')
        source=self.root/'long-source';relative='/'.join(['segment_'+'a'*40]*6)+'/bundle_0123456789abcdef.bundle'
        destination=self.root/'long-copy-destination'
        def cleanup_long_paths():
            import shutil
            for path in (source,destination):
                self.assertTrue(path.resolve().is_relative_to(self.root.resolve()))
                if path.exists():
                    shutil.rmtree(r.filesystem_path(path))
        self.addCleanup(cleanup_long_paths)
        file=source/relative
        Path(r.filesystem_path(file.parent)).mkdir(parents=True)
        with open(r.filesystem_path(file),'wb') as out:
            out.write(b'long-path-bundle')
        r.copy_tree(source,destination)
        self.assertGreater(len(str(destination/relative)),260)
        self.assertEqual(r.inventory(source),r.inventory(destination))
        self.assertEqual(r.sha(file),r.sha(destination/relative))

    def test_output_root_outside_approved_workspace_refused(self):
        with self.assertRaisesRegex(ValueError, 'Output root'):
            r.Runner(argparse.Namespace(resume=None, revision=6, platform='WeChat', environment='test', output_root=self.root / 'other'))

    def test_inventory_detects_modified_artifact(self):
        target = self.root / 'artifact'
        target.mkdir()
        (target / 'data').write_text('original')
        self.runner.stage('fixture', 20, lambda: ('value', self.runner.artifact(target)))
        (target / 'data').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.runner.stage('fixture', 20, lambda: self.fail('must not rerun'))

    def test_failed_stage_retry_reuses_good_artifact(self):
        target = self.root / 'good.json'
        r.write(target, {'good': True})
        self.runner.stage('first', 20, lambda: ('kept', self.runner.artifact(target)))
        with self.assertRaises(r.ChildFailed):
            self.runner.stage('second', 20, lambda: (_ for _ in ()).throw(r.ChildFailed(17, 'injected native failure')))
        self.assertEqual(r.read(self.root / 'result.json')['stages']['second']['nativeExitCode'], 17)
        self.assertEqual(self.runner.stage('first', 20, lambda: self.fail('rebuilt valid stage')), 'kept')
        self.runner.stage('second', 20, lambda: ('recovered', {}))
        self.assertEqual(self.runner.result['stages']['second']['attempt'], 2)

    def test_native_process_exit_is_not_log_success(self):
        with self.assertRaises(r.ChildFailed) as error:
            self.runner.command('fixture-process', [sys.executable, '-c', 'print("completed"); raise SystemExit(19)'])
        self.assertEqual(error.exception.code, 19)
        receipt = next((self.root / 'logs').glob('*.process.json'))
        self.assertEqual(r.read(receipt)['exitCode'], 19)

    def remote_fixture(self):
        upload = self.runner.out / 'upload-1'
        upload.mkdir()
        keys = ['base/bundles/abc_0123456789abcdef.bundle', 'base/releases/base/manifest.json',
                self.runner.base + '/current.json', 'bootstrap.json']
        for key in keys:
            target = upload / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(('fixture-' + key).encode())
        r.write(self.runner.out / 'upload-location.json', {'path': str(upload)})
        r.write(self.runner.out / 'artifact-index.json', r.inventory(upload))
        r.write(self.runner.out / 'delivery.json', {'runId': self.runner.run_id})
        return upload, keys

    def test_foreign_remote_file_refused_without_command(self):
        upload, keys = self.remote_fixture()
        key = keys[0]
        with patch.object(r, 'fetch', return_value=b'foreign'), patch.object(self.runner, 'command') as cmd:
            with self.assertRaisesRegex(ValueError, 'changed'):
                self.runner.upload_one(key, r.sha(upload / key))
            cmd.assert_not_called()

    def test_upload_is_create_only_and_private(self):
        upload, keys = self.remote_fixture()
        key = keys[0]
        with patch.object(r, 'fetch', side_effect=[None, (upload / key).read_bytes()]), patch.object(self.runner, 'command') as cmd:
            self.runner.upload_one(key, r.sha(upload / key))
            args, kw = cmd.call_args
            self.assertIn('--forbid-overwrite', args[1])
            self.assertTrue(kw['private'])
            self.assertIn('/Starfront/svn-pipeline-r1/', str(args[1][3]))

    def test_activation_failure_retry_order_and_idempotency(self):
        upload, keys = self.remote_fixture()
        online = {self.runner.public + k: (upload / k).read_bytes() for k in keys[:2]}
        calls = []
        fail_once = [True]
        def fetch(url):
            return online.get(url)
        def upload_command(label, args, **kw):
            destination = str(args[3])
            key = destination.split(self.runner.key_prefix, 1)[1]
            calls.append(key)
            if key == 'bootstrap.json' and fail_once[0]:
                fail_once[0] = False
                raise r.ChildFailed(23, 'injected upload failure')
            self.assertNotIn(self.runner.public + key, online)
            online[self.runner.public + key] = Path(args[2]).read_bytes()
        with patch.object(r, 'fetch', side_effect=fetch), patch.object(self.runner, 'command', side_effect=upload_command):
            with self.assertRaises(r.ChildFailed):
                self.runner.activate()
            self.assertNotIn(self.runner.public + 'bootstrap.json', online)
            self.runner.activate()
            self.assertEqual(calls, [self.runner.base + '/current.json', 'bootstrap.json', 'bootstrap.json'])
            self.runner.verify()
        self.assertEqual(r.read(self.root / 'activation.json')['mapping'][-1], 'bootstrap.json')

    def test_activation_checks_immutable_before_mapping(self):
        upload, keys = self.remote_fixture()
        with patch.object(self.runner, 'remote_check', side_effect=ValueError('immutable corrupt')), patch.object(self.runner, 'upload_one') as cmd:
            with self.assertRaisesRegex(ValueError, 'immutable corrupt'):
                self.runner.activate()
            cmd.assert_not_called()

    def test_remote_read_is_namespace_confined(self):
        for url in (r.PUBLIC + 'bootstrap.json', 'https://example.com/test'):
            with self.assertRaisesRegex(ValueError, 'outside test'):
                r.fetch(url)

    def test_versioned_cos_response_rejected(self):
        with patch.object(r.urllib.request, 'build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.headers = {'x-cos-version-id': 'enabled-bucket-object-version'}
            with self.assertRaisesRegex(ValueError, 'versioning is enabled'):
                r.fetch(self.runner.public + 'probe.txt')

    def test_unexpected_or_changed_mapping_refused(self):
        upload, keys = self.remote_fixture()
        with patch.object(self.runner, 'remote_check'), patch.object(r, 'fetch', return_value=b'other mapping'), patch.object(self.runner, 'upload_one') as cmd:
            with self.assertRaisesRegex(ValueError, 'mapping changed'):
                self.runner.activate()
            cmd.assert_not_called()

    def test_unsafe_upload_root_refused(self):
        r.write(self.runner.out / 'upload-location.json', {'path': str(self.root.parent)})
        with self.assertRaisesRegex(ValueError, 'escapes run'):
            self.runner.upload_root()

    def test_cos_capability_requires_real_rejection_and_original_survival(self):
        online = {}
        def fetch(url):
            return online.get(url)
        def command(label, args, **kwargs):
            key = str(args[3]).split(self.runner.key_prefix, 1)[1]
            url = self.runner.public + key
            if url in online:
                raise r.ChildFailed(1, 'expected conflict')
            online[url] = Path(args[2]).read_bytes()
        with patch.object(r, 'fetch', side_effect=fetch), patch.object(self.runner, 'command', side_effect=command):
            receipt, artifacts = self.runner.remote_capability()
        self.assertEqual(receipt['expectedRejectedNativeExitCode'], 1)
        self.assertTrue(receipt['originalUnchanged'])
        self.assertEqual(len(online), 1)

    def test_cos_capability_stops_when_cli_allows_overwrite(self):
        online = {}
        def command(label, args, **kwargs):
            key = str(args[3]).split(self.runner.key_prefix, 1)[1]
            online[self.runner.public + key] = Path(args[2]).read_bytes()
        with patch.object(r, 'fetch', side_effect=lambda url: online.get(url)), patch.object(self.runner, 'command', side_effect=command):
            with self.assertRaisesRegex(ValueError, 'capability failed'):
                self.runner.remote_capability()

    def test_resume_identity_rejection_preserves_previous_result(self):
        self.runner.args.resume = self.runner.run_id
        r.write(self.root / 'input.json', {'identity': 'original'})
        r.write(self.root / 'result.json', {'sentinel': 'keep previous result'})
        before = (self.root / 'result.json').read_bytes()
        with patch.object(r, 'ROOT', self.root), patch.object(self.runner, 'identity', return_value={'identity': 'changed'}):
            with self.assertRaisesRegex(ValueError, 'identity changed'):
                self.runner.execute()
        self.assertFalse(self.runner.may_save)
        self.assertEqual((self.root / 'result.json').read_bytes(), before)

    def test_config_generation_discards_stale_and_preserves_matching_meta(self):
        self.runner.project = self.root / 'client/trunk/Project'
        self.runner.source = self.root / 'source'
        source_project = self.runner.source / 'client/trunk/Project'
        self.runner.result['stages']['configuration'] = {'attempt': 1}
        for root in (self.runner.project, source_project):
            (root / 'Tools/Luban').mkdir(parents=True)
            (root / 'ConfigResource').mkdir()
            (root / 'Tools/Luban/Luban.dll').write_bytes(b'fixture-generator')
            r.write(root / 'Tools/Luban.lock.json', {'version': 'fixture', 'files': [{'path': 'Luban.dll', 'sha256': r.sha(root / 'Tools/Luban/Luban.dll')}]})
            data = root / 'Assets/ConfigBin'
            code = root / 'Assets/Scripts/csharp/login/cfg'
            data.mkdir(parents=True)
            code.mkdir(parents=True)
            (data / 'table.json').write_text('[]')
            (data / 'table.json.meta').write_text('stable-guid')
            (data / 'removed.json').write_text('[]')
            (code / 'Tables.cs').write_text('// old generated')
        def generate(label, args, **kw):
            for arg in args:
                if str(arg).startswith('outputCodeDir='):
                    p = Path(str(arg).split('=', 1)[1]); p.mkdir(parents=True)
                    (p / 'Tables.cs').write_text('// regenerated')
                if str(arg).startswith('outputDataDir='):
                    p = Path(str(arg).split('=', 1)[1]); p.mkdir(parents=True)
                    (p / 'table.json').write_text('[1]')
        with patch.object(self.runner, 'command', side_effect=generate):
            value, artifacts = self.runner.config_generate()
        self.assertEqual(value['jsonFiles'], 1)
        data = self.runner.project / 'Assets/ConfigBin'
        self.assertEqual((data / 'table.json.meta').read_text(), 'stable-guid')
        self.assertFalse((data / 'removed.json').exists())
        self.assertTrue((self.runner.out / 'previous-configuration-1-data/removed.json').exists())

class GeneratedOutputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pipeline-generated-')
        self.addCleanup(self.temp.cleanup)
        self.run = Path(self.temp.name)
        self.project = self.run / 'client/trunk/Project'
        (self.project / 'ProjectSettings').mkdir(parents=True)
        (self.project / 'Assets/Resources').mkdir(parents=True)
        (self.project / 'Assets/Editor').mkdir(parents=True)
        (self.project / 'ProjectSettings/HybridCLRSettings.asset').write_text(
            '  outputAOTGenericReferenceFile: Editor/AOT.cs\n  hotUpdateDllCompileOutputRootDir: Generated/Code\n  strippedAOTDllOutputRootDir: Generated/AOT\n')
        (self.project / 'Assets/Editor/AOT.cs').write_text('// {{ AOT assemblies\n// "Example.dll",\n// }}\n')
        self.state = dict(baseVersion='independent-v2', release='content-v3',resourceRoot='releases/content-v3/',bundleRoot='bundles/',
                          aot=['Example.dll'],assemblies=['HotUpdateCore.dll','Login.dll','Main.dll'])
        r.write(self.run / 'out/manifest.json', self.state)
        r.write(self.project / 'Assets/Resources/GameFrameworkHotUpdateBase.txt', {'baseVersion':'independent-v2'})
        data=bytearray(256);data[:2]=b'MZ';data[60:64]=(128).to_bytes(4,'little');data[128:132]=b'PE\0\0'
        for kind, names, directory in [('code',self.state['assemblies'],'Code'),('aot',self.state['aot'],'AOT')]:
            for name in names:
                source=self.project / 'Generated' / directory / 'WebGL' / name
                target=self.project / 'Assets/HotUpdateBytes' / kind / (name+'.bytes')
                source.parent.mkdir(parents=True,exist_ok=True);target.parent.mkdir(parents=True,exist_ok=True)
                source.write_bytes(data);target.write_bytes(data)

    def test_accepts_current_outputs_without_old_generator_state_or_timestamp(self):
        self.assertEqual(len(generated.verified_outputs(self.project, {})), 4)

    def test_modified_staged_code_rejected(self):
        path=self.project/'Assets/HotUpdateBytes/code/Login.dll.bytes'
        path.write_bytes(path.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError,'differ'):
            generated.verified_outputs(self.project,{})

    def test_modified_aot_rejected(self):
        path=self.project/'Assets/HotUpdateBytes/aot/Example.dll.bytes'
        path.write_bytes(path.read_bytes()+b'changed')
        self.assertEqual(generated.available_outputs(self.project,{}),{})

    def test_missing_compiler_output_rejected(self):
        (self.project/'Generated/Code/WebGL/Main.dll').unlink()
        self.assertEqual(generated.available_outputs(self.project,{}),{})

    def test_manifest_and_boot_mismatch_rejected(self):
        r.write(self.project/'Assets/Resources/GameFrameworkHotUpdateBase.txt',{'baseVersion':'other'})
        with self.assertRaisesRegex(ValueError,'base differ'):
            generated.verified_outputs(self.project,{})

    def test_generated_requirement_mismatch_rejected(self):
        self.state['aot']=['Different.dll'];r.write(self.run/'out/manifest.json',self.state)
        with self.assertRaisesRegex(ValueError,'requirements differ'):
            generated.verified_outputs(self.project,{})

    def upgrade_fixture(self):
        runner = r.Runner(argparse.Namespace(resume=None,revision=6,platform='WeChat',environment='test'))
        runner.run=self.run;runner.out=self.run/'out';runner.project=self.project;runner.source=self.run/'source'
        release=self.run/'release';release.mkdir()
        (release/'runner.py').write_text('new runner fixture')
        import shutil
        shutil.copyfile(r.ROOT/'generated_technical_rules.py',release/'generated_technical_rules.py')
        (self.run/'tools').mkdir();(self.run/'tools/runner.py').write_text('old runner fixture')
        relative='Tools/ResourceGovernance/generated_technical_rules.py'
        target=self.project/relative;target.parent.mkdir(parents=True);target.write_text('old verifier fixture')
        r.write(target.parent/'ResourceGovernance.lock.json', {'toolVersion':'1.0.0','apiVersion':'1.0','files':{relative:r.sha(target),'unchanged-file':'keep-this-hash'}})
        source=runner.source/'client/trunk/Project'/relative;source.parent.mkdir(parents=True);source.write_text('old verifier fixture')
        r.write(self.run/'build-immutable-input.json',{relative:r.sha(target)})
        previous={'runnerVersion':'svn-pipeline-r1.1','revision':6,'toolFiles':{'runner.py':r.sha(self.run/'tools/runner.py')}}
        current={'runnerVersion':r.VERSION,'revision':6,'toolFiles':{p.name:r.sha(p) for p in release.iterdir()}}
        r.write(self.run/'input.json',previous)
        r.write(self.run/'result.json',{'status':'failed','failedStage':'unity-export','stages':{
            'unity-generate':{'status':'succeeded','artifacts':{'out/manifest.json':r.sha(self.run/'out/manifest.json')}},
            'unity-export':{'status':'failed'}}})
        return runner,release,previous,current,target

    def test_export_repair_preserves_original_input_and_generated_checkpoint(self):
        runner,release,previous,current,target=self.upgrade_fixture()
        before=(self.run/'input.json').read_bytes();generated_hash=r.sha(self.run/'out/manifest.json')
        with patch.object(r,'ROOT',release):
            runner.upgrade_failed_export(previous,current)
        self.assertEqual((self.run/'input.json').read_bytes(),before)
        self.assertEqual(r.sha(self.run/'out/manifest.json'),generated_hash)
        self.assertEqual(r.sha(target),current['toolFiles']['generated_technical_rules.py'])
        self.assertTrue((self.run/'upgrades/r1.3/result-before.json').exists())
        self.assertEqual(r.read(self.run/'input-r1.3.json'),current)
        lock=r.read(target.parent/'ResourceGovernance.lock.json')
        self.assertEqual(lock['files']['Tools/ResourceGovernance/generated_technical_rules.py'],r.sha(target))
        self.assertEqual(lock['files']['unchanged-file'],'keep-this-hash')

    def test_export_repair_refuses_source_revision_change(self):
        runner,release,previous,current,target=self.upgrade_fixture();current['revision']=7
        with patch.object(r,'ROOT',release),self.assertRaisesRegex(ValueError,'Source/dependency'):
            runner.upgrade_failed_export(previous,current)
        self.assertFalse((self.run/'input-r1.3.json').exists())

    def test_export_repair_refuses_altered_compiler_checkpoint(self):
        runner,release,previous,current,target=self.upgrade_fixture()
        (self.run/'out/manifest.json').write_text('{}')
        with patch.object(r,'ROOT',release),self.assertRaisesRegex(ValueError,'Checkpoint artifact changed'):
            runner.upgrade_failed_export(previous,current)
        self.assertFalse((self.run/'input-r1.3.json').exists())

    def test_upgrade_from_r12_preserves_its_snapshot(self):
        runner,release,previous,current,target=self.upgrade_fixture()
        previous['runnerVersion']='svn-pipeline-r1.2'
        import shutil
        shutil.copytree(self.run/'tools',self.run/'tools-r1.2')
        before=(self.run/'tools-r1.2/runner.py').read_bytes()
        with patch.object(r,'ROOT',release):
            runner.upgrade_failed_export(previous,current)
        self.assertEqual((self.run/'tools-r1.2/runner.py').read_bytes(),before)
        self.assertEqual(r.read(self.run/'upgrades/r1.3/upgrade.json')['from'],'svn-pipeline-r1.2')

    def package_upgrade_fixture(self):
        runner,release,old,current,target=self.upgrade_fixture()
        import shutil
        frozen=self.run/'tools-r1.3';shutil.copytree(self.run/'tools',frozen)
        shutil.copyfile(release/'generated_technical_rules.py',frozen/'generated_technical_rules.py')
        previous={'runnerVersion':'svn-pipeline-r1.3','revision':6,'toolFiles':{p.name:r.sha(p) for p in frozen.iterdir()}}
        r.write(self.run/'input-r1.3.json',previous)
        exported=self.run/'out/export-3';exported.mkdir();(exported/'result.txt').write_text('valid exported bytes')
        r.write(self.run/'result.json',{'status':'failed','failedStage':'package','stages':{
            'unity-export':{'status':'succeeded','attempt':3,'value':{'export':str(exported),'cdn':str(self.run/'out/cdn-3')},'artifacts':{'out/export-3':r.inventory(exported)}},
            'package':{'status':'failed'}}})
        return runner,release,previous,current,exported

    def test_package_upgrade_reuses_export_without_project_changes(self):
        runner,release,previous,current,exported=self.package_upgrade_fixture()
        original=(self.run/'input-r1.3.json').read_bytes();before=r.inventory(exported)
        with patch.object(r,'ROOT',release):
            runner.upgrade_failed_package(previous,current)
        self.assertEqual((self.run/'input-r1.3.json').read_bytes(),original)
        self.assertEqual(r.inventory(exported),before)
        self.assertEqual(r.read(self.run/'input-r1.6.json'),current)
        self.assertIn('unity-export',runner._verified_checkpoints)

    def test_package_upgrade_refuses_export_tampering(self):
        runner,release,previous,current,exported=self.package_upgrade_fixture()
        (exported/'result.txt').write_text('corrupted')
        with patch.object(r,'ROOT',release),self.assertRaisesRegex(ValueError,'Checkpoint artifact changed'):
            runner.upgrade_failed_package(previous,current)
        self.assertFalse((self.run/'input-r1.6.json').exists())

    def test_execute_selects_package_upgrade_and_reuses_export(self):
        runner,release,previous,current,exported=self.package_upgrade_fixture()
        saved=r.read(self.run/'result.json')
        for name in ('checkout','runtime','configure','configuration','unity-prepare','unity-generate'):
            saved['stages'][name]={'status':'succeeded','artifacts':{}}
        r.write(self.run/'result.json',saved);runner.args.resume=runner.run_id
        original_stage=runner.stage
        class StopBeforeDeploy(Exception):pass
        def stage(name,code,action,reusable=True):
            if name=='remote-capability':return None
            if name=='deploy':raise StopBeforeDeploy()
            if name=='package':
                def local_package():
                    return {'offline':True},{}
                return original_stage(name,code,local_package,reusable)
            return original_stage(name,code,action,reusable)
        with patch.object(r,'ROOT',release),patch.object(runner,'identity',return_value=current),patch.object(runner,'stage',side_effect=stage):
            with self.assertRaises(StopBeforeDeploy):runner.execute()
        self.assertEqual(r.read(self.run/'result.json')['stages']['package']['status'],'succeeded')
        self.assertTrue((self.run/'input-r1.6.json').exists())

    def test_legacy_inventory_correction_requires_catalog_and_original_bytes(self):
        cdn=self.run/('long-root-'+'a'*120)/('b'*80)
        bundle='independent-v2/bundles/asset_0123456789abcdef.bundle'
        catalog='independent-v2/releases/content-v3/catalog.json'
        r.write(cdn/catalog,{'m_InternalIds':[r.VIRTUAL+'asset_0123456789abcdef.bundle']})
        original=self.project/'ServerData/WebGL/asset_0123456789abcdef.bundle'
        original.parent.mkdir(parents=True);original.write_bytes(b'actual compiler bundle')
        target=Path(r.filesystem_path(cdn/bundle));target.parent.mkdir(parents=True);target.write_bytes(original.read_bytes())
        expected={catalog:r.inventory(cdn)[catalog]}
        fixed,proof=r.complete_legacy_bundle_inventory(cdn,expected,self.project)
        self.assertEqual(len(fixed),2);self.assertEqual(len(proof),1)
        original.write_bytes(b'different compiler output')
        with self.assertRaisesRegex(ValueError,'differs from compiler'):
            r.complete_legacy_bundle_inventory(cdn,expected,self.project)
        import shutil
        shutil.rmtree(r.filesystem_path(self.run/('long-root-'+'a'*120)))

if __name__ == '__main__':
    unittest.main(verbosity=2)
