"""Exercise compatibility entry forwarding and generator copy in temporary projects."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='build-compat-'); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.project = self.root/'Project'; self.project.mkdir()
        (self.root/'Tools').mkdir()
        self.wrapper = self.root/'Tools/Build-WeChatHotUpdate.ps1'
        shutil.copy2(ROOT/'assets/Build-WeChatHotUpdate.ps1', self.wrapper)

    def powershell(self, *args):
        value = subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass',*map(str,args)], capture_output=True, encoding='utf-8')
        self.assertEqual(value.returncode, 0, value.stdout+value.stderr)
        return value.stdout

    def test_real_inspect_uses_new_installed_skill_without_request(self):
        settings = self.project/'ProjectSettings'; settings.mkdir()
        (settings/'FrameworkPlatform.json').write_text(json.dumps({'platform':'WeChat','bootstrapUrl':'https://example.invalid/bootstrap.json','cdnRoot':'unused'}))
        result = self.powershell('-File',self.wrapper,'-Action','inspect')
        data = json.loads(result)
        self.assertEqual(Path(data['project']),self.project)
        self.assertEqual(data['platform'],'WeChat')
        self.assertFalse((self.project/'Library').exists())

    def test_actions_parameters_and_whatif_forward_unchanged(self):
        stub = self.root/'stub/scripts/project'; stub.mkdir(parents=True)
        (stub/'Invoke-GameBuild.ps1').write_text('''[CmdletBinding(SupportsShouldProcess=$true)]
param([string]$ProjectPath,[string]$Action,[string]$TransactionId,[string]$Owner,[string]$PythonExecutable)
[ordered]@{project=$ProjectPath;action=$Action;transaction=$TransactionId;owner=$Owner;python=$PythonExecutable;whatif=[bool]$WhatIfPreference}|ConvertTo-Json
''')
        for action in ('inspect','prepare','generate','export','content','publish'):
            result = json.loads(self.powershell('-File',self.wrapper,'-Action',action,'-BuildReleaseSkillPath',stub.parents[1],
                '-TransactionId','fixture-id','-Owner','fixture-owner','-PythonExecutable','fixture-python','-WhatIf'))
            self.assertEqual(result['action'],'publish-local' if action=='publish' else action)
            self.assertEqual(result['transaction'],'fixture-id'); self.assertEqual(result['owner'],'fixture-owner')
            self.assertEqual(result['python'],'fixture-python'); self.assertTrue(result['whatif'])

    def test_generator_release_copy_in_isolation(self):
        generator = ROOT.parent/'game-framework-toolchain/Tools/Generate-GameFrameworkProject.ps1'
        # Execute the actual three generator statements, not a second copy of their logic.
        text = generator.read_text(encoding='utf-8-sig')
        start = text.index('    $releaseWrapper = ')
        end = text.index('\n\n', start)
        statements = text[start:end]
        harness = self.root/'copy.ps1'
        harness.write_text("$ErrorActionPreference='Stop'\n$RepoRoot='"+str(generator.parents[1])+"'\n$StageProjectRoot='"+str(self.root)+"'\n"+statements,encoding='utf-8-sig')
        self.wrapper.unlink()
        self.powershell('-File',harness)
        self.assertEqual(self.wrapper.read_bytes(),(ROOT/'assets/Build-WeChatHotUpdate.ps1').read_bytes())

if __name__ == '__main__': unittest.main(verbosity=2)
