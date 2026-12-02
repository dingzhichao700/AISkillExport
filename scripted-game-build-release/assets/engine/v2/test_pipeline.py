import argparse
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile
import unittest
from unittest.mock import patch

import contracts as c
import pipeline as p
import runner as core
import tool_cache
import workspace

class ExactRevisionTests(unittest.TestCase):
    def args(self,client=None,config=None):
        return argparse.Namespace(client_revision=client,config_revision=config)

    def instance(self,args,response_revision='105'):
        obj=object.__new__(p.Pipeline);obj.args=args;obj.settings={'svn':'svn'}
        obj.command=lambda name,command: self.capture(command,response_revision)
        return obj

    def capture(self,command,revision):
        self.command=command
        return '<info><entry kind="dir" revision="'+revision+'"><repository><uuid>uuid</uuid><root>https://example.org/svn</root></repository><relative-url>^/client</relative-url></entry></info>'

    def test_numeric_only_and_pair_required(self):
        self.assertEqual(p.numeric_revision('105'),105)
        for invalid in ('HEAD','-1','1.5','1x',''):
            with self.assertRaises(argparse.ArgumentTypeError):p.numeric_revision(invalid)
        with self.assertRaisesRegex(ValueError,'both'):p.requested_revisions(self.args(105))

    def test_exact_operative_and_peg_are_numeric_not_head(self):
        obj=self.instance(self.args(105,102))
        actual=obj.freeze_url('https://example.org/svn/client','client')
        self.assertEqual(actual['revision'],105)
        self.assertEqual(actual['url'],'https://example.org/svn/client')
        self.assertEqual(self.command[-3:],['-r','105','https://example.org/svn/client@105'])
        obj=self.instance(self.args(105,102),'102')
        self.assertEqual(obj.freeze_url('https://example.org/svn/config','config')['revision'],102)
        self.assertEqual(self.command[-3:],['-r','102','https://example.org/svn/config@102'])

    def test_mismatched_or_unavailable_revision_rejected(self):
        with self.assertRaisesRegex(ValueError,'revision differs'):
            self.instance(self.args(105,102),'106').freeze_url('https://example.org/svn/client','client')
        obj=self.instance(self.args(105,102))
        def missing(*args):raise ValueError('svn: No such revision 105')
        obj.command=missing
        with self.assertRaisesRegex(ValueError,'No such revision'):obj.freeze_url('https://example.org/svn/client','client')

    def test_unspecified_keeps_existing_head_behavior(self):
        self.instance(self.args()).freeze_url('https://example.org/svn/client','client')
        self.assertEqual(self.command[-1],'https://example.org/svn/client@')
        self.assertNotIn('-r',self.command)

    def test_resume_does_not_change_frozen_inputs(self):
        frozen={'sources':{'client':{'revision':105},'config':{'revision':102}}};before=copy.deepcopy(frozen)
        p.verify_resume_revisions(self.args(),frozen)
        p.verify_resume_revisions(self.args(105,102),frozen)
        for args in (self.args(106,102),self.args(105,103)):
            with self.assertRaisesRegex(ValueError,'Resume revision differs'):p.verify_resume_revisions(args,frozen)
        self.assertEqual(frozen,before)

    def test_real_svn_older_revision_survives_newer_head(self):
        svn=Path('E:/TortoiseSVN/bin/svn.exe');admin=svn.with_name('svnadmin.exe')
        if not admin.exists():self.skipTest('Local SVN tools unavailable')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);repo=root/'repo'
            def run(command):return subprocess.check_output([str(x) for x in command],encoding='utf-8',stderr=subprocess.STDOUT)
            run([admin,'create',repo]);url=repo.as_uri()
            run([svn,'mkdir',url+'/client',url+'/config','-m','first'])
            run([svn,'mkdir',url+'/later','-m','newer HEAD'])
            obj=self.instance(self.args(1,1));obj.settings={'svn':str(svn)};obj.command=lambda label,command:run(command)
            # File transport is fixture-only; production URL policy is unchanged.
            with patch.object(p,'svn_url',side_effect=lambda value:value):
                frozen={label:obj.freeze_url(url+'/'+label,label) for label in ('client','config')}
                self.assertEqual([info['revision'] for info in frozen.values()],[1,1])
                core.write(root/'input.json',{'sources':frozen})
                self.assertEqual(core.read(root/'input.json')['sources'],frozen)
                obj.args=self.args(99,99)
                with self.assertRaises(subprocess.CalledProcessError):obj.freeze_url(url+'/client','client')

    def test_powershell_forwards_pair_and_rejects_invalid_input(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'v2').mkdir()
            shutil.copyfile(p.HERE.parent/'Start-UrlPipeline.ps1',root/'Start-UrlPipeline.ps1')
            core.write(root/'machine.json',{'python':sys.executable})
            (root/'v2/pipeline.py').write_text('import sys,json;print(json.dumps(sys.argv[1:]))')
            prefix=['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(root/'Start-UrlPipeline.ps1'),
                    '-ClientUrl','https://example.org/client','-ConfigUrl','https://example.org/config']
            result=subprocess.run(prefix+['-ClientRevision','105','-ConfigRevision','102'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)[-4:],['--client-revision','105','--config-revision','102'])
            result=subprocess.run(prefix+['-Resume','reviewed-run','-ApproveBase','a'*64],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)[-4:],['--resume','reviewed-run','--approve-base','a'*64])
            result=subprocess.run(prefix+['-AllowUnprovenContent'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)[-1],'--allow-unproven-content')
            for extra in (['-ClientRevision','105'],['-ClientRevision','HEAD','-ConfigRevision','102'],['-UnknownRevision','105']):
                self.assertNotEqual(subprocess.run(prefix+extra,capture_output=True).returncode,0)
            self.assertNotEqual(subprocess.run(prefix+['-ApproveBase','a'*64],capture_output=True).returncode,0)

class ManagedDelegateDirectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mono=Path('E:/Unity/Editor/2022.3.62f3/Editor/Data/MonoBleedingEdge/bin/mono.exe')
        cls.csc=cls.mono.parent.parent/'lib/mono/4.5/csc.exe'
        cls.cecil=Path('E:/Unity/Editor/2022.3.62f3/Editor/Data/il2cpp/build/deploy/Mono.Cecil.dll')
        if not cls.cecil.exists():raise unittest.SkipTest('Local Cecil compiler unavailable')
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name);cls.addClassCleanup(cls.temp.cleanup)
        shutil.copyfile(cls.cecil,cls.root/'Mono.Cecil.dll')
        cls.aot=cls.root/'aot';cls.aot.mkdir();shutil.copyfile(cls.csc.parent/'mscorlib.dll',cls.aot/'mscorlib.dll')
        source=cls.root/'Fixture.cs'
        source.write_text(r'''
using System;using System.IO;using System.Linq;using Mono.Cecil;using Mono.Cecil.Cil;
class Fixture {
static void Main(string[] args){
var resolver=new DefaultAssemblyResolver();resolver.AddSearchDirectory(args[0]);
var core=ModuleDefinition.ReadModule(Path.Combine(args[0],"mscorlib.dll"),new ReaderParameters{AssemblyResolver=resolver});
var stream=core.GetType("System.IO.Stream");var dispose=stream.Methods.Single(m=>m.Name=="Dispose"&&m.Parameters.Count==0);
var action=core.GetType("System.Action");var ctor=action.Methods.Single(m=>m.IsConstructor&&m.Parameters.Count==2);
foreach(var mode in new[]{"managed","raw","generic","unresolved","internal","wrongctor"}){
var asm=AssemblyDefinition.CreateAssembly(new AssemblyNameDefinition("FixtureHot",new Version(1,0)),"FixtureHot",ModuleKind.Dll);var mod=asm.MainModule;
var type=new TypeDefinition("","Hot",TypeAttributes.Public|TypeAttributes.Class,mod.TypeSystem.Object);mod.Types.Add(type);
var method=new MethodDefinition("Test",MethodAttributes.Public|MethodAttributes.Static,mod.TypeSystem.Void);type.Methods.Add(method);
method.Parameters.Add(new ParameterDefinition("stream",ParameterAttributes.None,mod.ImportReference(stream)));
MethodReference target=mod.ImportReference(dispose);
if(mode=="generic"){var resize=core.GetType("System.Array").Methods.Single(m=>m.Name=="Resize"&&m.HasGenericParameters);var generic=new GenericInstanceMethod(mod.ImportReference(resize));generic.GenericArguments.Add(mod.TypeSystem.Byte);target=generic;}
if(mode=="unresolved")target=new MethodReference("NoSuchRetainedMethod",mod.TypeSystem.Void,mod.ImportReference(stream)){HasThis=true};
if(mode=="internal")target=mod.ImportReference(core.GetType("System.Environment").Methods.First(m=>m.IsInternalCall&&m.Parameters.Count==0));
var il=method.Body.GetILProcessor();il.Emit(OpCodes.Ldarg_0);if(mode=="managed")il.Emit(OpCodes.Dup);
il.Emit(OpCodes.Ldvirtftn,target);if(mode!="raw")il.Emit(OpCodes.Newobj,mod.ImportReference(mode=="wrongctor"?core.GetType("System.Object").Methods.Single(m=>m.IsConstructor&&m.Parameters.Count==0):ctor));il.Emit(OpCodes.Pop);il.Emit(OpCodes.Ret);
asm.Write(Path.Combine(args[1],mode+".dll"));
}}
}''',encoding='utf-8')
        facade=cls.csc.parent/'Facades/netstandard.dll'
        def compile(source,target):subprocess.check_output([str(cls.mono),str(cls.csc),'-nologo','-target:exe','-r:'+str(cls.root/'Mono.Cecil.dll'),'-r:'+str(facade),'-out:'+str(target),str(source)],stderr=subprocess.STDOUT)
        compile(source,cls.root/'Fixture.exe');compile(p.HERE/'InspectAssembly.cs',cls.root/'InspectAssembly.exe')
        subprocess.check_output([str(cls.mono),str(cls.root/'Fixture.exe'),str(cls.aot),str(cls.root)])

    def requirements(self,mode):
        return subprocess.check_output([str(self.mono),str(self.root/'InspectAssembly.exe'),'FixtureHot',str(self.root/(mode+'.dll')),'--aot='+str(self.aot)],encoding='utf-8').splitlines()

    def test_managed_non_generic_delegate_still_requires_actual_symbol_and_bridge(self):
        rows=self.requirements('managed')
        self.assertTrue(any(x.startswith('managed-delegate-target:') for x in rows))
        self.assertFalse(any(x.startswith('native-function-pointer:') for x in rows))
        self.assertIn('required-bridge:instance:void()',rows)
        self.assertIn('m2n-call:required-bridge:instance:void()\tv|u',rows)

    def test_raw_function_pointer_stays_unproven(self):
        self.assertTrue(any(x.startswith('native-function-pointer:') for x in self.requirements('raw')))

    def test_generic_target_not_silently_proved_by_constructor_pattern(self):
        self.assertTrue(any(x.startswith('native-function-pointer:') for x in self.requirements('generic')))

    def test_missing_symbol_still_rejected(self):
        rows=self.requirements('unresolved')
        self.assertTrue(any(x.startswith('missing:') for x in rows))
        self.assertTrue(any(x.startswith('native-function-pointer:') for x in rows))

    def test_internal_native_target_not_reclassified(self):
        self.assertTrue(any(x.startswith('native-function-pointer:') for x in self.requirements('internal')))

    def test_non_delegate_constructor_does_not_prove_direction(self):
        self.assertTrue(any(x.startswith('native-function-pointer:') for x in self.requirements('wrongctor')))

class BaseApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        obj=object.__new__(p.Pipeline);obj.run=Path(self.temp.name);obj.run_id='reviewed-run'
        obj.args=argparse.Namespace(resume=None,approve_base=None);obj.tool_identity={'fixture':'tool'}
        obj.result={'stages':{}};self.plan={'baseKey':'base','baseInputChanges':[{'input':'Boot.cs','change':'changed'}]}
        obj.stage_value=lambda label:self.plan;core.write(obj.run/'input.json',{'sources':{'client':132,'config':130},'tools':obj.tool_identity})
        self.obj=obj

    def request(self):
        with self.assertRaises(p.BaseApprovalRequired):self.obj.require_base_approval()
        return core.read(self.obj.run/'base-necessity.json')['requestId']

    def test_exact_reviewed_approval_only_on_resume(self):
        token=self.request();self.obj.args.approve_base=token
        with self.assertRaisesRegex(ValueError,'resume'):self.obj.require_base_approval()
        self.obj.args.resume=self.obj.run_id;self.obj.require_base_approval()
        self.assertEqual(core.read(self.obj.run/'base-approval-used.json')['requestId'],token)

    def test_unknown_or_changed_input_tool_reason_cannot_reuse_approval(self):
        self.obj.args.approve_base='unknown';self.request()
        token=self.request();self.obj.args.resume=self.obj.run_id;self.obj.args.approve_base=token
        for mutate in (lambda:core.write(self.obj.run/'input.json',{'sources':'different'}),
                       lambda:self.obj.tool_identity.update(fixture='different'),
                       lambda:self.plan.update(baseInputChanges=[{'input':'Plugin','change':'added'}]),
                       lambda:self.obj.result['stages'].update(compatibility={'value':{'compatible':False,'reason':'missing ABI'}})):
            mutate()
            with self.assertRaises(p.BaseApprovalRequired):self.obj.require_base_approval()
            self.assertFalse((self.obj.run/'base-approval-used.json').exists())
            self.obj.args.approve_base=core.read(self.obj.run/'base-necessity.json')['requestId']

    def test_main_records_waiting_status_and_exit_12(self):
        self.obj.may_save=True;self.obj.save=lambda:None
        with patch.object(self.obj,'execute',side_effect=self.obj.require_base_approval),patch.object(p,'Pipeline',return_value=self.obj),\
             patch.object(sys,'argv',['pipeline.py','--client-url','svn://host/client','--config-url','svn://host/config']):
            self.assertEqual(p.main(),12)
        self.assertEqual(self.obj.result['status'],'awaiting-base-approval')

    def test_unknown_not_conflated_with_actual_missing(self):
        self.assertEqual(p.compatibility_state(False,['required-bridge:generic']), 'unknown')
        self.assertEqual(p.compatibility_state(False,['missing:core:Method']), 'incompatible')
        self.assertEqual(p.compatibility_state(False,['required-bridge:known'],{'rejected':['required-bridge:known']}), 'incompatible')

    def test_pending_policy_cannot_override_real_missing(self):
        self.obj.args.allow_unproven_content=True
        with self.assertRaisesRegex(ValueError,'Known incompatibility'):
            self.obj.use_pending_device_candidate({'compatible':False,'state':'incompatible','unprovenRequirements':['missing:core:Method']})

    def test_confirmed_capability_failure_uses_existing_conditional_authorization(self):
        run_id='20261127T100000Z-1234abcd';prior=self.obj.run/'runs'/run_id
        core.write(prior/'result.json',{'status':'succeeded','delivery':{'compatibilityStatus':'pending-device-validation'}})
        core.write(prior/'input.json',core.read(self.obj.run/'input.json'))
        self.obj.args.allow_unproven_content=True;self.obj.args.new_base=True;self.obj.args.user_confirmed_base_failure=run_id
        with patch.object(core,'ROOT',self.obj.run):self.obj.require_base_approval()
        self.assertEqual(core.read(self.obj.run/'base-necessity.json')['status'],'authorized-conditional-device-fallback')
        # A changed input or an unpublished/non-candidate run cannot borrow it.
        core.write(prior/'input.json',{'sources':'different','tools':self.obj.tool_identity})
        with patch.object(core,'ROOT',self.obj.run),self.assertRaisesRegex(ValueError,'identity differs'):self.obj.require_base_approval()
        core.write(prior/'result.json',{'status':'failed'})
        with patch.object(core,'ROOT',self.obj.run),self.assertRaisesRegex(ValueError,'successfully published'):self.obj.require_base_approval()

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.source=self.root/'source';self.target=self.root/'target';self.source.mkdir();self.target.mkdir()

    def test_unchanged_code_timestamp_and_meta_survive_data_update(self):
        (self.source/'Code.cs').write_text('stable');(self.source/'data.json').write_text('1')
        workspace.sync_tree(self.source,self.target)
        (self.target/'Code.cs.meta').write_text('guid: stable')
        stamp=(self.target/'Code.cs').stat().st_mtime_ns
        (self.source/'data.json').write_text('2');report=workspace.sync_tree(self.source,self.target)
        self.assertEqual(report['copied'],1);self.assertEqual((self.target/'Code.cs').stat().st_mtime_ns,stamp)
        self.assertTrue((self.target/'Code.cs.meta').exists())

    def test_removed_output_and_meta_are_deleted(self):
        (self.source/'old.json').write_text('old');workspace.sync_tree(self.source,self.target)
        (self.target/'old.json.meta').write_text('guid: old');(self.source/'old.json').unlink()
        workspace.sync_tree(self.source,self.target)
        self.assertFalse((self.target/'old.json').exists());self.assertFalse((self.target/'old.json.meta').exists())

    def test_path_escape_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'escapes'):workspace.child(self.target,'../outside')

    def test_retained_subdirectory_meta_is_not_recreated(self):
        (self.source/'cfg').mkdir();(self.source/'cfg/A.cs').write_text('code')
        workspace.sync_tree(self.source,self.target);(self.target/'cfg.meta').write_text('guid: original')
        report=workspace.sync_tree(self.source,self.target)
        self.assertEqual(report['copied'],0);self.assertEqual(report['deleted'],0)
        self.assertEqual((self.target/'cfg.meta').read_text(),'guid: original')

class ImportedPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.directory=self.root/'minigame';self.directory.mkdir()
        core.write(self.directory/'project.config.json',{'appid':'wx0','setting':{},'packOptions':{'ignore':[]}})
        (self.directory/'game.js').write_text('original runtime')
        archive=self.root/'original.zip'
        with zipfile.ZipFile(archive,'w') as z:
            for file in self.directory.iterdir():z.write(file,file.name)
        self.record={'minigameDirectory':str(self.directory),'zipPath':str(archive),
                     'artifacts':{str(self.directory):core.inventory(self.directory),str(archive):core.sha(archive)}}

    def test_devtools_added_local_defaults_do_not_invalidate_original_package(self):
        config=core.read(self.directory/'project.config.json');config['editorSetting']={};config['setting']['disableSWC']=True
        core.write(self.directory/'project.config.json',config);core.write(self.directory/'project.private.config.json',{'projectname':'local'})
        p.verify_artifacts(self.record)

    def test_runtime_or_appid_or_unknown_setting_change_is_still_rejected(self):
        for file,value in [('game.js','changed runtime'),('project.config.json',json.dumps({'appid':'other'})),
                           ('project.config.json',json.dumps({'appid':'wx0','setting':{'unknownFlag':True},'packOptions':{'ignore':[]}}))]:
            with zipfile.ZipFile(self.record['zipPath']) as z:
                for name in z.namelist():(self.directory/name).write_bytes(z.read(name))
            (self.directory/file).write_text(value)
            with self.assertRaisesRegex(ValueError,'changed'):p.verify_artifacts(self.record)

class ToolCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.tools=self.root/'tools';self.tools.mkdir();(self.tools/'a.bin').write_bytes(b'first');(self.tools/'b.bin').write_bytes(b'second')
        self.cache=self.root/'cache';self.expected=core.tree_summary(self.tools)

    def test_cold_full_then_unchanged_without_hashing(self):
        actual,cold=tool_cache.check_tree(self.tools,self.expected,self.cache)
        self.assertEqual(actual,self.expected);self.assertEqual(cold['hashed'],2)
        with patch.object(tool_cache.core,'sha',side_effect=AssertionError('unchanged tool should not be read')):
            actual,warm=tool_cache.check_tree(self.tools,self.expected,self.cache)
        self.assertEqual(warm['mode'],'cached');self.assertEqual(warm['hashed'],0)

    def test_timestamp_only_checks_affected_file(self):
        tool_cache.check_tree(self.tools,self.expected,self.cache)
        import os
        path=self.tools/'a.bin';info=path.stat();os.utime(path,ns=(info.st_atime_ns,info.st_mtime_ns+10000000))
        _,report=tool_cache.check_tree(self.tools,self.expected,self.cache)
        self.assertEqual(report['hashed'],1)

    def test_actual_change_is_rejected_and_cache_not_accepted(self):
        tool_cache.check_tree(self.tools,self.expected,self.cache);(self.tools/'a.bin').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'runtime/module changed'):tool_cache.check_tree(self.tools,self.expected,self.cache)

    def test_added_removed_files_are_rejected(self):
        tool_cache.check_tree(self.tools,self.expected,self.cache);(self.tools/'a.bin').unlink();(self.tools/'c.bin').write_bytes(b'first')
        with self.assertRaisesRegex(ValueError,'runtime/module changed'):tool_cache.check_tree(self.tools,self.expected,self.cache)

    def test_upgrade_pin_and_corrupt_cache_force_full_check(self):
        tool_cache.check_tree(self.tools,self.expected,self.cache);(self.tools/'a.bin').write_bytes(b'upgraded')
        _,upgrade=tool_cache.check_tree(self.tools,core.tree_summary(self.tools),self.cache)
        self.assertEqual(upgrade['mode'],'full');self.assertEqual(upgrade['hashed'],2)
        next(self.cache.glob('*.json')).write_text('broken')
        _,repair=tool_cache.check_tree(self.tools,core.tree_summary(self.tools),self.cache)
        self.assertEqual(repair['mode'],'full')

class ContractsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='url-pipeline-')
        self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.project=self.root/'Project';self.config=self.root/'arbitrary-original-tables'
        self.config.mkdir();self.project.mkdir()
        self.hot=[]
        def text(relative,value):
            path=self.project/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(value,encoding='utf-8');return path
        text('ProjectSettings/HybridCLRSettings.asset','  hotUpdateAssemblyDefinitions:\n  - {fileID: 1, guid: '+('1'*32)+', type: 3}\n  hotUpdateAssemblies: []\n')
        text('Assets/Logic/Business/Gameplay.asmdef',json.dumps({'name':'Gameplay'}))
        text('Assets/Logic/Business/Gameplay.asmdef.meta','guid: '+('1'*32)+'\n')
        text('Assets/Logic/Business/Game.cs','public class Game { public int Value=1; }')
        text('Assets/Core/Boot.cs','public class Boot {}')
        text('ProjectSettings/EditorBuildSettings.asset','%YAML 1.1\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Scenes/Boot.unity\n')
        text('Assets/Scenes/Boot.unity','%YAML 1.1\n--- !u!1 &1\nGameObject: {}\n')
        text('Assets/Remote/item.png','image')
        text('Packages/manifest.json','{}')
        text('ConfigResource/Defines/placeholder.xml','schema')
        (self.config/'__tables__.xlsx').write_bytes(b'tables')
        self.text=text

    def base(self):
        return c.identity(c.base_inputs(core.inventory(self.project),self.project,c.hot_assemblies(self.project),{'tool':'same'},{'platform':'WeChat','appId':'wx0'}))

    def test_only_unreferenced_empty_theme_folder_meta_is_ignored(self):
        before=self.base();folder=self.project/'Assets/WeChatStartup/ThemeAssets';folder.mkdir(parents=True)
        meta=self.text('Assets/WeChatStartup/ThemeAssets.meta','folderAsset: yes\nguid: '+('a'*32)+'\n')
        self.assertEqual(self.base(),before)
        self.text('Assets/WeChatStartup/ThemeAssets/start.png','real startup image')
        self.assertNotEqual(self.base(),before)
        (folder/'start.png').unlink()
        self.text('Assets/Scenes/Boot.unity','%YAML 1.1\nref: {fileID: 1, guid: '+('a'*32)+', type: 3}\n')
        self.assertFalse(c.empty_theme_folder_meta(core.inventory(self.project),self.project))
        self.text('Assets/Scenes/Boot.unity','%YAML 1.1\n--- !u!1 &1\nGameObject: {}\n')
        meta.write_text('guid: '+('a'*32)+'\n')
        self.assertNotEqual(self.base(),before)

    def test_arbitrary_branch_and_repository_names(self):
        for url in ('svn://host/repos/random/alpha42/Client','https://host/other/beta/custom-tables','svn+ssh://host/repository/trunk'):
            self.assertEqual(c.svn_url(url+'/'),url)

    def test_password_and_non_url_rejected(self):
        for url in ('https://user:password@host/repos','C:/Project','http://host/unprotected','https://host/repo/../other'):
            with self.assertRaises(ValueError):c.svn_url(url)

    def test_hot_assembly_guids_resolve_without_directory_names(self):
        self.assertEqual(c.hot_assemblies(self.project)[0]['root'],'Assets/Logic/Business')

    def test_hot_code_and_remote_art_do_not_change_base(self):
        before=self.base();self.text('Assets/Logic/Business/Game.cs','public class Game { public int Value=2; }')
        self.text('Assets/Remote/item.png','new image')
        self.assertEqual(self.base(),before)

    def test_generated_asset_meta_is_source_identity_not_generated_payload(self):
        entries={'Assets/HotUpdateBytes/code/Main.dll.bytes':{'sha256':'generated'},
                 'Assets/HotUpdateBytes/code/Main.dll.bytes.meta':{'sha256':'canonical-guid'}}
        selected=c.source_entries(entries)
        self.assertNotIn('Assets/HotUpdateBytes/code/Main.dll.bytes',selected)
        self.assertIn('Assets/HotUpdateBytes/code/Main.dll.bytes.meta',selected)

    def test_aot_code_changes_base(self):
        before=self.base();self.text('Assets/Core/Boot.cs','public class Boot { public int Changed; }')
        self.assertNotEqual(self.base(),before)

    def test_resources_changes_base(self):
        before=self.base();self.text('Assets/Resources/Startup.txt','new package data')
        self.assertNotEqual(self.base(),before)

    def test_tool_change_changes_base(self):
        hot=c.hot_assemblies(self.project);index=core.inventory(self.project)
        left=c.base_inputs(index,self.project,hot,{'tool':'one'},{})
        right=c.base_inputs(index,self.project,hot,{'tool':'two'},{})
        self.assertNotEqual(c.identity(left),c.identity(right))

    def test_config_url_mapping_has_no_sibling_requirement(self):
        conf={'schemaFiles':[{'fileName':'../../some/alpha/__tables__.xlsx'},{'fileName':'Defines'}],'dataDir':'../../wrong'}
        mapped=c.remap_luban(conf,self.config,self.project/'ConfigResource',self.project)
        self.assertEqual(mapped['dataDir'],str(self.config.resolve()))
        self.assertEqual(mapped['schemaFiles'][0]['fileName'],str(self.config/'__tables__.xlsx'))
        self.assertEqual(conf['dataDir'],'../../wrong')

    def test_schema_ambiguity_rejected(self):
        (self.config/'nested').mkdir();(self.config/'nested/__tables__.xlsx').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            c.remap_luban({'schemaFiles':[{'fileName':'__tables__.xlsx'}]},self.config,self.project/'ConfigResource',self.project)

    def test_new_native_requirement_is_not_silently_accepted(self):
        self.assertEqual(c.capabilities_compatible(['api:a'],['api:a']), (True,[]))
        self.assertEqual(c.capabilities_compatible(['api:a'],['api:a','generic:new','dynamic:changed','layout:new']), (True,[]))
        self.assertEqual(c.capabilities_compatible(['api:a'],['missing:Foundation:NewMethod']), (False,['missing:Foundation:NewMethod']))

    def test_editor_review_and_remote_shader_do_not_change_base(self):
        before=self.base();self.text('Assets/Editor/BusinessReview.cs','// editor-only review')
        self.text('Assets/Remote/Effect.hlsl','// remote shader')
        self.text('ProjectSettings/VersionControlSettings.asset','editor prefs')
        self.assertEqual(self.base(),before)

    def test_native_plugin_and_export_template_change_base(self):
        before=self.base();self.text('Assets/Plugins/Native.jslib','plugin')
        self.assertNotEqual(self.base(),before)
        before=self.base();self.text('Assets/WebGLTemplates/WXTemplate2022/index.html','template')
        self.assertNotEqual(self.base(),before)

    def test_ide_package_only_does_not_change_base(self):
        self.text('Packages/manifest.json',json.dumps({'dependencies':{'com.unity.ide.visualstudio':'1.0'}}))
        before=self.base()
        self.text('Packages/manifest.json',json.dumps({'dependencies':{'com.unity.ide.visualstudio':'2.0'}}))
        self.assertEqual(self.base(),before)

    def test_delivery_tool_change_does_not_change_base(self):
        old={'executables':{'unity':{'sha256':'u'},'coscli':{'sha256':'old'}},'v2':{'pipeline.py':'old','PipelineAdapter.cs':'same'}}
        new=copy.deepcopy(old);new['v2']['pipeline.py']='new';new['executables']['coscli']['sha256']='new'
        self.assertEqual(c.build_tools(old,True),c.build_tools(new,True))

    def test_missing_bridge_and_native_callback_require_new_base(self):
        self.assertEqual(c.capabilities_compatible(['bridge:static:void()'],['required-bridge:static:void()']), (True,[]))
        self.assertFalse(c.capabilities_compatible([],['required-bridge:static:void()'])[0])
        self.assertFalse(c.capabilities_compatible([],['pinvoke:NewNative'])[0])

    def test_startup_scene_dependency_and_meta_are_base_inputs(self):
        self.text('Assets/Audio/main.mixer','%YAML 1.1\nAudioMixer: {}')
        self.text('Assets/Audio/main.mixer.meta','guid: '+('2'*32))
        self.text('Assets/Scenes/Boot.unity','%YAML 1.1\nref: {fileID: 1, guid: '+('2'*32)+'}')
        before=self.base();self.text('Assets/Audio/main.mixer','%YAML 1.1\nAudioMixer: {changed: 1}')
        self.assertNotEqual(self.base(),before)

    def test_mixer_internal_parameter_guid_is_not_external_asset(self):
        internal='735c27bc4b29cdf4fb960be85d0b614b'
        text='%YAML 1.1\nm_ExposedParameters:\n- guid: '+internal+'\n  name: effect\nm_Volume: '+internal
        self.assertEqual(c.asset_reference_guids(text),[])

    def test_real_missing_asset_reference_is_still_checked(self):
        guid='3'*32
        self.text('Assets/Scenes/Boot.unity','%YAML 1.1\nm_Script: {fileID: 11500000, guid: '+guid+', type: 3}')
        selected=c.base_inputs(core.inventory(self.project),self.project,c.hot_assemblies(self.project),{}, {})
        self.assertIn('external-guid:'+guid,selected)

    def test_multiline_external_reference_is_preserved(self):
        guid='4'*32
        self.assertEqual(c.asset_reference_guids('ref: {guid: '+guid+',\n fileID: 123, type: 3}'),[guid])

    def test_missing_base_dependency_rejected(self):
        self.text('ProjectSettings/EditorBuildSettings.asset','%YAML 1.1\n  - enabled: 1\n    path: Assets/Missing.unity\n')
        with self.assertRaisesRegex(ValueError,'Missing base-scene'):self.base()

    def test_cached_artifacts_are_verified_and_paths_preserved(self):
        original=self.root/'original.zip';original.write_bytes(b'zip')
        record={'artifacts':{str(original):core.sha(original)},'zipPath':str(original)}
        self.assertEqual(p.verify_artifacts(record)['zipPath'],str(original))
        original.write_bytes(b'corrupted')
        with self.assertRaisesRegex(ValueError,'changed'):p.verify_artifacts(record)

class PipelineBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='url-pipeline-behavior-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.runner=p.Pipeline(argparse.Namespace(client_url='svn://host/client/alpha1.01/Project',config_url='svn://other/config/beta2',resume=None))
        self.runner.run=self.root/'run';self.runner.run.mkdir();self.runner.out=self.runner.run/'out';self.runner.out.mkdir()
        self.runner.project=self.runner.run/'client/trunk/Project'
        self.runner.output_root=self.root
        self.runner.registry=self.root/'records';self.runner.registry.mkdir()
        self.runner.tool_identity={'tool':'same'}

    def test_url_freeze_records_different_repositories_revisions(self):
        xml='<info><entry kind="dir" revision="23"><repository><uuid>other-repo</uuid><root>svn://host/repo</root></repository><relative-url>^/anything</relative-url></entry></info>'
        with patch.object(self.runner,'command',return_value=xml) as cmd:
            frozen=self.runner.freeze_url('svn://host/repo/custom/config','config')
        self.assertEqual(frozen['revision'],23);self.assertEqual(frozen['uuid'],'other-repo')
        self.assertEqual(cmd.call_args.args[1][-1],'svn://host/repo/custom/config@')

    def source_value(self):
        return {'project':str(self.root),'projectFiles':{'Assets/x':{'size':1,'sha256':'same'}},'configFiles':{'table.xlsx':{'size':1,'sha256':'same'}},
                'hotAssemblies':[],'platform':{}}

    def test_identical_input_selects_reuse_without_export_copy(self):
        source=self.source_value();original=self.root/'original.zip';original.write_bytes(b'zip')
        key=c.identity({'project':c.source_entries(source['projectFiles']),'config':source['configFiles'],'tools':self.runner.tool_identity})
        record={'inputKey':key,'baseKey':'x','toolIdentity':self.runner.tool_identity,'artifacts':{str(original):core.sha(original)},
                'baseVersion':'known-base','publicRoot':core.PUBLIC+'svn-pipeline-r1/known/','zipPath':str(original)}
        record['schema']=2;record['inputPolicy']=p.INPUT_POLICY;record['metadataChecksum']=c.identity(record)
        core.write(self.runner.registry/'record.json',record)
        with patch.object(self.runner,'stage_value',return_value=source),patch.object(p,'base_inputs',return_value={}),patch.object(p.shutil,'copytree') as copying:
            value,_=self.runner.choose()
        self.assertEqual(value['route'],'reuse');copying.assert_not_called()
        self.assertEqual(value['exactRecord']['zipPath'],str(original))

    def test_aot_change_selects_new_base(self):
        with patch.object(self.runner,'stage_value',return_value=self.source_value()),patch.object(p,'base_inputs',return_value={'AOT':'changed'}):
            value,_=self.runner.choose()
        self.assertEqual(value['route'],'base')

    def test_explicit_new_base_does_not_read_or_delete_cached_records(self):
        path=self.runner.registry/'old.json';path.write_text('unusable previous record')
        self.runner.args.new_base=True
        with patch.object(self.runner,'stage_value',return_value=self.source_value()),patch.object(p,'base_inputs',return_value={}):
            value,_=self.runner.choose()
        self.assertEqual(value['route'],'base');self.assertTrue(value['requestedNewBase']);self.assertIsNone(value['baseRecord'])
        self.assertEqual(path.read_text(),'unusable previous record')

    def test_export_meta_patch_rejects_unknown_previous_version(self):
        with self.assertRaisesRegex(ValueError,'Tool configuration changed'):
            self.runner.accept_export_meta_patch({'runnerVersion':'unknown','requestedNewBase':True})

    def test_export_meta_patch_does_not_accept_changed_external_tools(self):
        old={'executables':{'unity':'old'},'v2':{'pipeline.py':'99331df434c7ac0380cc85e69077e31b2c0b9f2fc2b6390baca7aeb2d1beaa48',
             'contracts.py':'caa0a15f259f4b0cef8bc3059802441efd65958adceb861aa26dfa38d428c534'}}
        self.runner.tool_identity={'executables':{'unity':'changed'},'v2':old['v2']}
        with self.assertRaisesRegex(ValueError,'External tools changed|Tool configuration changed'):
            self.runner.accept_export_meta_patch({'runnerVersion':'svn-url-pipeline-2.3.1','requestedNewBase':True,'tools':old})

    def test_static_base_match_selects_content_compatibility_check(self):
        source=self.source_value();record={'inputKey':'different-content','baseKey':c.identity({}),'toolIdentity':self.runner.tool_identity,
            'artifacts':{},'baseVersion':'same-base','publicRoot':core.PUBLIC+'svn-pipeline-r1/known/'}
        record['schema']=2;record['inputPolicy']=p.INPUT_POLICY;record['metadataChecksum']=c.identity(record)
        core.write(self.runner.registry/'record.json',record)
        with patch.object(self.runner,'stage_value',return_value=source),patch.object(p,'base_inputs',return_value={}):
            value,_=self.runner.choose()
        self.assertEqual(value['route'],'check-content')

    def test_latest_completion_wins_over_random_run_id_order(self):
        for filename,completed,base in [('zz-old.json','2026-11-18T01:00:00+00:00','old'),('aa-new.json','2026-11-18T01:00:01+00:00','new')]:
            record={'schema':2,'inputPolicy':p.INPUT_POLICY,'inputKey':'other','baseKey':c.identity({}),
                    'baseInputs':{},'toolIdentity':self.runner.tool_identity,'artifacts':{},'publicRoot':core.PUBLIC+'svn-pipeline-r1/known/',
                    'baseVersion':base,'completed':completed}
            record['metadataChecksum']=c.identity(record);core.write(self.runner.registry/filename,record)
        with patch.object(self.runner,'stage_value',return_value=self.source_value()),patch.object(p,'base_inputs',return_value={}):
            value,_=self.runner.choose()
        self.assertEqual(value['baseRecord']['baseVersion'],'new')

    def test_config_only_skips_hot_compilation(self):
        self.runner.base_record={'codeKey':'same-code','compiled':'original-dlls','capabilities':['api:a']};self.runner.code_key='same-code'
        with patch.object(self.runner,'stage') as stage,patch.object(p.bridge_evidence,'from_record') as bridge:
            value,_=self.runner.content_compatibility()
        bridge.assert_not_called()
        self.assertTrue(value['compatible']);stage.assert_not_called();self.assertEqual(value['compiled'],'original-dlls')

    def test_hot_compile_with_new_api_reports_incompatible(self):
        self.runner.base_record={'codeKey':'old','compiled':'old-dlls','capabilities':['api:a']};self.runner.code_key='changed'
        with patch.object(self.runner,'stage',return_value={'compiled':'new-dlls'}),patch.object(self.runner,'capabilities',return_value=['api:a','missing:Foundation:NewMethod']):
            value,_=self.runner.content_compatibility()
        self.assertFalse(value['compatible']);self.assertEqual(value['unprovenRequirements'],['missing:Foundation:NewMethod'])

    def test_new_existing_api_generic_and_reflection_are_content(self):
        self.runner.base_record={'codeKey':'old','compiled':'old-dlls','capabilities':['api:a']};self.runner.code_key='changed'
        with patch.object(self.runner,'stage',return_value={'compiled':'new-dlls'}),patch.object(self.runner,'capabilities',side_effect=[['member:ExistingApi','generic:new','dynamic:new','layout:new'],['member:OtherExistingApi']]):
            value,_=self.runner.content_compatibility()
        self.assertTrue(value['compatible'])

    def test_changed_online_mapping_rejected_before_overwrite(self):
        self.runner.base_record={'pointerSha256':'expected'}
        with patch.object(p.core,'fetch',return_value=b'foreign-change'):
            with self.assertRaisesRegex(ValueError,'Remote content changed'):self.runner.snapshot()

    def test_missing_unknown_or_other_base_pointer_cannot_refresh_snapshot(self):
        self.runner.base='selected';expected=b'known same-base head'
        self.runner.base_record={'pointerSha256':core.digest(expected)}
        for actual in (None,b'unknown concurrent change',b'pointer for other base'):
            with patch.object(core,'fetch',return_value=actual),self.assertRaisesRegex(ValueError,'Remote content changed'):
                self.runner.snapshot()
        with patch.object(core,'fetch',return_value=expected):self.runner.snapshot()

    def test_missing_or_changed_archived_meta_does_not_create_proof(self):
        key='Assets/WeChatStartup/ThemeAssets.meta';data=b'folderAsset: yes\nguid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n'
        entry={'size':len(data),'sha256':core.digest(data)};origin=self.root/'historical'
        core.write(origin/'result.json',{'status':'succeeded','stages':{'sources':{'value':{'projectFiles':{key:entry}}}}})
        record={'baseInputs':{key:entry},'manifest':str(origin/'out/manifest.json')};self.runner.cache=self.root/'proof-cache'
        with self.assertRaisesRegex(ValueError,'Missing archived'):self.runner.project_empty_theme_base_identity(record,{})
        archive=self.runner.cache/'source-proofs'/(entry['sha256']+'.meta');archive.parent.mkdir(parents=True);archive.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'proof changed'):self.runner.project_empty_theme_base_identity(record,{})

    def test_reuse_immutable_download_shared_but_pointer_checks_fresh(self):
        self.runner.route='reuse';self.runner.base='base';self.runner.upload_root=lambda:self.root
        with patch.object(core,'fetch',return_value=b'data') as fetch:
            for _ in range(2):self.runner.remote_check('base/bundles/x.bundle',core.digest(b'data'))
            self.assertEqual(fetch.call_count,1)
            for _ in range(2):self.runner.remote_check('base/current.json',core.digest(b'data'))
            self.assertEqual(fetch.call_count,3)
        self.runner.route='content'
        self.runner._remote_checks.clear()
        with patch.object(core,'fetch',return_value=b'data') as fetch:
            for _ in range(2):self.runner.remote_check('base/bundles/x.bundle',core.digest(b'data'))
            self.assertEqual(fetch.call_count,1)

    def test_same_artifacts_checked_once_and_changed_file_rechecked(self):
        path=self.root/'original.zip';path.write_bytes(b'zip')
        record={'artifacts':{str(path):core.sha(path)}}
        with patch.object(p,'verify_artifacts',wraps=p.verify_artifacts) as check:
            self.runner.verified_record(record);self.runner.verified_record(record)
            self.assertEqual(check.call_count,1)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):self.runner.verified_record(record)
            self.assertEqual(check.call_count,2)

    def test_content_remote_write_invalidates_only_written_object(self):
        self.runner.route='content';self.runner.upload_root=lambda:self.root
        with patch.object(core,'fetch',return_value=b'data') as fetch,patch.object(core.Runner,'command',return_value=''):
            self.runner.remote_check('a.bundle',core.digest(b'data'))
            self.runner.remote_check('b.bundle',core.digest(b'data'))
            self.runner.command('cos-upload',['coscli','cp','local','cos://'+core.BUCKET+'/'+self.runner.key_prefix+'a.bundle'])
            self.runner.remote_check('a.bundle',core.digest(b'data'));self.runner.remote_check('b.bundle',core.digest(b'data'))
            self.assertEqual(fetch.call_count,3)

    def test_changed_cos_binding_blocks_activation_before_remote_writes(self):
        self.runner.result['stages']['remote-capability']={'value':{'binding':{'configuration':'old'}}}
        with patch.object(self.runner,'cos_binding',return_value={'configuration':'new'}),patch.object(self.runner,'command') as command:
            with self.assertRaisesRegex(ValueError,'binding changed'):self.runner.activate()
            command.assert_not_called()

    def test_pointer_conflict_still_blocks_content_activation(self):
        self.runner.base='base';self.runner.route='content';self.runner.base_record={'baseVersion':'base'}
        core.write(self.runner.out/'artifact-index.json',{'base/current.json':{'sha256':'target'}})
        core.write(self.runner.run/'remote-baseline.json',{'key':'base/current.json','sha256':'before'})
        self.runner.result['stages']['remote-capability']={'value':{'binding':{'configuration':'same'}}}
        with patch.object(self.runner,'cos_binding',return_value={'configuration':'same'}),patch.object(core,'fetch',return_value=b'other version'),patch.object(self.runner,'command') as command:
            with self.assertRaisesRegex(ValueError,'pointer changed'):self.runner.activate()
            command.assert_not_called()

    def make_old_workspace(self,library=True):
        origin=self.root/'origin';project=origin/'client/trunk/Project';project.mkdir(parents=True)
        if library:(project/'Library').mkdir()
        core.write(project/'ProjectSettings/FrameworkPlatform.json',{'buildRelease':{}})
        core.write(origin/'adaptations.json',{'workingProject':str(project)})
        self.runner.base_record={'manifest':str(origin/'out/manifest.json')}
        return project

    def test_workspace_keeps_absolute_path_and_library(self):
        project=self.make_old_workspace();(project/'Library/cache.bin').write_bytes(b'cache')
        self.runner.select_workspace();self.assertEqual(self.runner.project,project)
        self.assertEqual((project/'Library/cache.bin').read_bytes(),b'cache')

    def test_missing_library_or_invalid_configuration_uses_fresh_directory(self):
        original=self.runner.project;project=self.make_old_workspace(False)
        self.runner.select_workspace();self.assertEqual(self.runner.project,original)
        (project/'Library').mkdir();(project/'ProjectSettings/FrameworkPlatform.json').write_text('broken')
        self.runner.select_workspace();self.assertEqual(self.runner.project,original)

    def test_resume_cannot_silently_use_another_runs_current_workspace(self):
        project=self.make_old_workspace();other=self.root/'other'
        core.write(other/'result.json',{'status':'succeeded'})
        core.write(project/'ProjectSettings/FrameworkPlatform.json',{'buildRelease':{'pipelineRun':str(other)}})
        core.write(self.runner.run/'adaptations.json',{'workingProject':str(project)})
        self.runner.args.resume='resume';self.runner.result['stages']['configure']={'status':'succeeded'}
        self.runner.select_workspace()
        self.assertEqual(self.runner.result['stages']['configure']['status'],'stale')

    def metadata_fixture(self):
        metadata=self.root/'metadata';(metadata/'assets').mkdir(parents=True);(metadata/'compiler').mkdir()
        (metadata/'compiler/Extra.dll').write_bytes(b'original base DLL')
        (metadata/'assets/Base.dll.bytes').write_bytes(b'base bytes')
        (metadata/'AOTGenericReferences.cs').write_text('// {{ AOT assemblies\n// "Base.dll"\n// }}')
        compiled=self.root/'compiled';compiled.mkdir();(compiled/'Hot.dll').write_bytes(b'hot')
        origin=self.root/'original-base';manifest=origin/'out/manifest.json';core.write(manifest,{'baseVersion':'base','aot':['Base.dll']})
        mini=origin/'out/export-1/minigame';mini.mkdir(parents=True)
        original={'schema':2,'baseVersion':'base','minigameDirectory':str(mini),'metadata':str(metadata),
                  'compiled':str(compiled),'manifest':str(manifest),'artifacts':{str(metadata):core.inventory(metadata)}}
        original['metadataChecksum']=c.identity(original);core.write(origin/'cache-record.json',original)
        self.runner.base_record=copy.deepcopy(original)
        self.runner.compiled=str(compiled);self.runner.requirements=['generic-owner:Extra']
        self.runner.generated_setting=lambda field:self.runner.project/('AOT' if field=='strippedAOTDllOutputRootDir' else 'Editor/AOTGenericReferences.cs' if field=='outputAOTGenericReferenceFile' else 'Hot')
        return metadata,manifest

    def test_new_generic_can_add_original_base_metadata_without_export(self):
        metadata,manifest=self.metadata_fixture()
        self.runner.seed_content()
        self.assertEqual(core.read(self.runner.run/'content-base-manifest.json')['aot'],['Base.dll','Extra.dll'])
        self.assertEqual((self.runner.project/'Assets/HotUpdateBytes/aot/Extra.dll.bytes').read_bytes(),b'original base DLL')
        self.assertEqual(core.read(manifest)['aot'],['Base.dll'])

    def test_second_content_restores_already_registered_supplement_from_original_compiler(self):
        metadata,manifest=self.metadata_fixture();self.runner.seed_content()
        latest=self.root/'latest-manifest.json';core.write(latest,core.read(self.runner.run/'content-base-manifest.json'))
        self.runner.base_record['manifest']=str(latest)
        self.runner.base_record['metadataChecksum']=c.identity({k:v for k,v in self.runner.base_record.items() if k!='metadataChecksum'})
        self.runner.requirements=[] # no newly-added owner is necessary to reproduce
        (self.runner.project/'Assets/HotUpdateBytes/aot/Extra.dll.bytes').unlink()
        before=core.sha(metadata/'compiler/Extra.dll');self.runner.seed_content()
        self.assertEqual((self.runner.project/'Assets/HotUpdateBytes/aot/Extra.dll.bytes').read_bytes(),b'original base DLL')
        reference=self.runner.project/'Assets/Editor/AOTGenericReferences.cs'
        self.assertIn('"Extra.dll"',reference.read_text())
        self.assertEqual(core.sha(metadata/'compiler/Extra.dll'),before)
        self.assertFalse((metadata/'assets/Extra.dll.bytes').exists())

    def test_missing_original_supplement_or_foreign_base_is_rejected(self):
        metadata,manifest=self.metadata_fixture()
        original_copy=core.read(Path(self.runner.base_record['minigameDirectory']).parents[2]/'cache-record.json')
        # A genuine absence: both historical expected metadata inventories lack it.
        (metadata/'compiler/Extra.dll').unlink()
        origin=Path(self.runner.base_record['minigameDirectory']).parents[2]
        for record in (original_copy,self.runner.base_record):
            record['artifacts'][str(metadata)]=core.inventory(metadata)
            record['metadataChecksum']=c.identity({k:v for k,v in record.items() if k!='metadataChecksum'})
        core.write(origin/'cache-record.json',original_copy)
        with self.assertRaisesRegex(ValueError,'Missing original-base supplemental'):self.runner.seed_content()
        changed=core.read(manifest);changed['baseVersion']='other-base';core.write(manifest,changed)
        with self.assertRaisesRegex(ValueError,'selected original base'):self.runner.seed_content()

    def test_ordinary_content_keeps_original_metadata_and_reference_bytes(self):
        metadata,manifest=self.metadata_fixture();self.runner.requirements=[]
        self.runner.seed_content();reference=self.runner.project/'Assets/Editor/AOTGenericReferences.cs'
        stamp=reference.stat().st_mtime_ns;self.runner.seed_content()
        self.assertEqual(reference.read_bytes(),(metadata/'AOTGenericReferences.cs').read_bytes())
        self.assertEqual(reference.stat().st_mtime_ns,stamp)
        self.assertEqual((self.runner.project/'Assets/HotUpdateBytes/aot/Base.dll.bytes').read_bytes(),b'base bytes')

    def test_metadata_from_another_base_directory_cannot_be_borrowed(self):
        metadata,manifest=self.metadata_fixture();foreign=self.root/'foreign-base-metadata';shutil.copytree(metadata,foreign)
        self.runner.base_record.update(metadata=str(foreign),artifacts={str(foreign):core.inventory(foreign)})
        self.runner.base_record['metadataChecksum']=c.identity({k:v for k,v in self.runner.base_record.items() if k!='metadataChecksum'})
        with self.assertRaisesRegex(ValueError,'selected original base'):self.runner.seed_content()

    def test_content_packaging_returns_original_directory_and_zip(self):
        self.runner.route='content';self.runner.base='base';self.runner.release='content'
        original=self.root/'original-minigame';original.mkdir();(original/'game.js').write_text('unchanged')
        zip_path=self.root/'original.zip';zip_path.write_bytes(b'original zip')
        self.runner.base_record={'minigameDirectory':str(original),'zipPath':str(zip_path)}
        manifest={'baseVersion':'base','release':'content','assemblies':['Main.dll'],'aot':['a.dll']}
        core.write(self.runner.out/'manifest.json',manifest)
        cdn=self.root/'cdn';bundle=cdn/'base/bundles/asset_0123456789abcdef.bundle';bundle.parent.mkdir(parents=True);bundle.write_bytes(b'bundle')
        self.runner.result['stages']['package']={'attempt':1}
        def stage(name):
            return {'cdn':str(cdn)} if name=='unity-content' else {'platform':{'appId':'wx0000000000000000'}}
        with patch.object(self.runner,'stage_value',side_effect=stage),patch.object(p.shutil,'make_archive') as zipper:
            delivery,_=self.runner.package()
        self.assertEqual(delivery['minigameDirectory'],str(original));self.assertEqual(delivery['zipPath'],str(zip_path));zipper.assert_not_called()
        self.assertEqual(zip_path.read_bytes(),b'original zip')
        self.assertFalse((self.runner.out/'minigame-import.zip').exists())

class FullRouteTests(unittest.TestCase):
    """Real execute/package/cache/deploy control flow; native tools and COS simulated."""
    def setUp(self):
        ContractsTests.setUp(self)
        self.events=[];self.online={};self.counter=0;self.cache=self.root/'shared-cache'
        self.text('ProjectSettings/ProjectVersion.txt','m_EditorVersion: 2022.3.62f3\n')
        self.text('ProjectSettings/FrameworkPlatform.json',json.dumps({'platform':'WeChat','appId':'wx0000000000000000','enableGM':True,
            'bootstrapUrl':core.PUBLIC+'bootstrap.json','cdnRoot':'unused','buildRelease':{'deployment':{'kind':'cos','bucket':core.BUCKET,'region':'ap-guangzhou','projectSubdirectory':'Starfront'}}}))
        self.text('Packages/manifest.json',json.dumps({'dependencies':{'com.code-philosophy.hybridclr':'https://host/sdk.git#'+p.read(p.HERE/'profile.json')['hybridclrUnityCommit']}}))
        self.text('ConfigResource/luban.conf',json.dumps({'schemaFiles':[{'fileName':'../../wrong/__tables__.xlsx'},{'fileName':'Defines'}],'dataDir':'../../wrong'}))
        generator=self.text('Tools/Luban/Luban.dll','fixture generator')
        self.text('Tools/Luban.lock.json',json.dumps({'version':'fixture','files':[{'path':'Luban.dll','sha256':core.sha(generator)}]}))
        validator=self.text('Tools/ResourceGovernance/generated_technical_rules.py','fixture original')
        self.text('Tools/ResourceGovernance/ResourceGovernance.lock.json',json.dumps({'files':{'Tools/ResourceGovernance/generated_technical_rules.py':core.sha(validator)}}))
        (self.project/'Assets/Editor').mkdir(exist_ok=True)
        self.text('ProjectSettings/HybridCLRSettings.asset',(self.project/'ProjectSettings/HybridCLRSettings.asset').read_text()+
            '  hotUpdateDllCompileOutputRootDir: HybridCLRData/HotUpdateDlls\n  strippedAOTDllOutputRootDir: HybridCLRData/AssembliesPostIl2CppStrip\n  outputAOTGenericReferenceFile: Editor/HybridCLRGenerate/AOTGenericReferences.cs\n')
        (self.config/'table.xlsx').write_bytes(b'1')

    def execute(self,new_base=False,approve=True,allow_unknown=False,failing_stage=None):
        self.counter+=1
        obj=p.Pipeline(argparse.Namespace(client_url='svn://host/arbitrary/project',config_url='svn://other/tables/release-x',resume=None,new_base=new_base))
        obj.args.allow_unproven_content=allow_unknown
        obj.run=self.root/('run-'+str(self.counter));obj.out=obj.run/'out';obj.project=obj.run/'client/trunk/Project';obj.source=obj.run/'source'
        obj.output_root=self.root
        obj.tools_dir=obj.run/'tools-v2';obj.cache=self.cache;obj.registry=self.cache/'records'
        if approve:
            original_gate=obj.require_base_approval
            def reviewed_fixture_approval():
                try:original_gate()
                except p.BaseApprovalRequired:
                    obj.args.approve_base=core.read(obj.run/'base-necessity.json')['requestId']
                    obj.args.resume=obj.run_id
                    try:original_gate()
                    finally:obj.args.resume=None
            obj.require_base_approval=reviewed_fixture_approval
        obj.freeze_url=lambda url,label:{'url':url,'revision':self.counter,'uuid':label,'repositoryRoot':'svn://host','relativeUrl':'^/'+label}
        obj.frozen_source=lambda info,label:(self.project,core.inventory(self.project)) if label=='client' else (self.config,core.inventory(self.config))
        obj.runtime=lambda:(None,{})
        obj.cos_binding=lambda:{'fixture':'same'}
        obj.remote_capability=lambda:(self.events.append('capability') or {'binding':obj.cos_binding()},{})
        def configuration():
            output=obj.out/'configuration';core.write(output/'data/table.json',{'value':(self.config/'table.xlsx').read_text()})
            (output/'code').mkdir();(output/'code/Tables.cs').write_text('stable generated schema')
            obj.code_key=c.identity({'body':(obj.project/'Assets/Logic/Business/Game.cs').read_text(),'schema':'stable','base':obj.base_key})
            return {'codeKey':obj.code_key,'path':str(output)},obj.artifact(output)
        obj.configuration=configuration
        def capabilities(path):
            body=(Path(path)/'Gameplay.dll').read_text()
            return ['api:base','bridge:void()']+(['missing:Foundation:NewApi'] if 'NewApi' in body else [])+(['required-bridge:unknown-generic'] if 'UnprovenApi' in body else [])
        obj.capabilities=capabilities
        def unity(stage):
            self.events.append(stage)
            if stage==failing_stage:raise core.ChildFailed(1,'isolated native failure')
            value={};artifacts={}
            if stage in ('compile','generate'):
                compiled=obj.out/('compiled-'+stage);compiled.mkdir()
                (compiled/'Gameplay.dll').write_text((obj.project/'Assets/Logic/Business/Game.cs').read_text())
                value['compiled']=str(compiled);artifacts.update(obj.artifact(compiled))
            if stage=='generate':
                (obj.project/'Library').mkdir(exist_ok=True)
                metadata=obj.out/'metadata';(metadata/'assets').mkdir(parents=True);(metadata/'compiler').mkdir()
                (metadata/'assets/Aot.dll.bytes').write_bytes(b'base metadata');(metadata/'compiler/Aot.dll').write_bytes(b'base metadata')
                (metadata/'AOTGenericReferences.cs').write_text('// {{ AOT assemblies\n// "Aot.dll"\n// }}')
                value['metadata']=str(metadata);artifacts.update(obj.artifact(metadata))
            if stage in ('generate','export','content'):
                core.write(obj.out/'manifest.json',{'baseVersion':obj.base,'release':obj.release,'resourceRoot':'releases/'+obj.release+'/',
                    'bundleRoot':'bundles/','aot':['Aot.dll'],'assemblies':['Gameplay.dll'],'uiRuntimeContract':1})
            if stage in ('export','content'):
                cdn=obj.out/('cdn-'+stage);content=(obj.project/'Assets/Logic/Business/Game.cs').read_bytes()+(self.config/'table.xlsx').read_bytes()
                bundle=cdn/obj.base/'bundles'/('asset_'+core.digest(content)[:32]+'.bundle');bundle.parent.mkdir(parents=True);bundle.write_bytes(content)
                release=cdn/obj.base/'releases'/obj.release;core.write(release/'manifest.json',core.read(obj.out/'manifest.json'))
                value['cdn']=str(cdn);artifacts.update(obj.artifact(cdn))
                if stage=='export':
                    export=obj.out/'export';mini=export/'minigame';mini.mkdir(parents=True);(mini/'game.js').write_text('original game')
                    core.write(mini/'project.config.json',{'appid':'wx0000000000000000'})
                    web=export/'webgl';web.mkdir();(web/'native.wasm').write_bytes(b'base wasm')
                    value['export']=str(export);artifacts.update(obj.artifact(export))
            return value,artifacts
        obj.unity=unity
        def command(label,args,**kwargs):
            self.assertTrue(label.startswith('cos-'),'Unexpected external execution: '+label)
            self.events.append('upload:'+label)
            key=str(args[3]).split('/Starfront/',1)[1]
            url=core.PUBLIC+key
            if '--forbid-overwrite' in args and url in self.online:raise core.ChildFailed(1,'forbidden overwrite')
            self.online[url]=Path(args[2]).read_bytes();return ''
        obj.command=command
        environment={'externalTools':{'fixture':'tools'},'externalTrees':{},'runtimeSources':{}}
        with patch.object(p.Pipeline,'identity',return_value=environment),patch.object(core,'fetch',side_effect=lambda url:self.online.get(url)):
            self.assertEqual(obj.execute(),0)
        return obj,core.read(obj.out/'delivery.json')

    def test_base_identical_config_content_and_hot_content(self):
        first,base=self.execute();self.assertEqual(base['route'],'base')
        code_stamp=(first.project/'Assets/Scripts/csharp/login/cfg/Tables.cs').stat().st_mtime_ns
        self.assertEqual(self.events.count('export'),1)
        before=list(self.events);second,reused=self.execute()
        self.assertEqual(reused['route'],'reuse');self.assertEqual(self.events,before)
        self.assertEqual(reused['zipPath'],base['zipPath']);self.assertEqual(reused['minigameDirectory'],base['minigameDirectory'])
        (self.config/'table.xlsx').write_bytes(b'2');third,data=self.execute()
        self.assertEqual(third.project,first.project)
        self.assertEqual((third.project/'Assets/Scripts/csharp/login/cfg/Tables.cs').stat().st_mtime_ns,code_stamp)
        self.assertEqual(self.events.count('capability'),2) # one in each publishing run, none in reuse
        self.assertEqual(data['route'],'content');self.assertEqual(data['baseVersion'],base['baseVersion'])
        self.assertEqual(data['zipPath'],base['zipPath']);self.assertEqual(self.events.count('compile'),0);self.assertEqual(self.events.count('export'),1)
        self.text('Assets/Logic/Business/Game.cs','public class Game { public int Value=2; }');_,hot=self.execute()
        self.assertEqual(hot['route'],'content');self.assertEqual(hot['baseVersion'],base['baseVersion'])
        self.assertEqual(self.events.count('compile'),1);self.assertEqual(self.events.count('export'),1)

    def test_superseded_exact_record_uses_latest_same_base_head(self):
        _,original=self.execute()
        (self.config/'table.xlsx').write_bytes(b'2');_,newer=self.execute()
        (self.config/'table.xlsx').write_bytes(b'1');_,rebuilt=self.execute()
        self.assertEqual(rebuilt['route'],'content')
        self.assertEqual(rebuilt['baseVersion'],original['baseVersion'])
        self.assertNotEqual(rebuilt['contentVersion'],newer['contentVersion'])
        self.assertEqual(self.events.count('export'),1)

    def test_archived_empty_meta_proof_survives_mutable_workspace_deletion(self):
        key='Assets/WeChatStartup/ThemeAssets.meta'
        self.text(key,'fileFormatVersion: 2\nguid: '+('a'*32)+'\nfolderAsset: yes\n')
        first,original=self.execute();entry=core.inventory(self.project)[key]
        archive=self.cache/'source-proofs'/(entry['sha256']+'.meta');archive.parent.mkdir(parents=True)
        archive.write_bytes((self.project/key).read_bytes())
        record_path=self.cache/'records'/(first.run_id+'.json');record=core.read(record_path)
        # A fixture-only historical record from before the empty-meta correction.
        record['baseInputs'][key]=entry;record['baseKey']=c.identity(record['baseInputs'])
        record['metadataChecksum']=c.identity({k:v for k,v in record.items() if k!='metadataChecksum'})
        core.write(record_path,record);before=core.sha(record_path)
        (self.project/key).unlink();(first.project/key).unlink()
        (self.config/'table.xlsx').write_bytes(b'2');_,delivery=self.execute()
        self.assertEqual(delivery['route'],'content');self.assertEqual(delivery['baseVersion'],original['baseVersion'])
        self.assertEqual(self.events.count('export'),1)
        self.assertEqual(core.sha(record_path),before)

    def test_unproven_aot_api_builds_new_base(self):
        _,base=self.execute()
        self.text('Assets/Logic/Business/Game.cs','public class Game { public void NewApi() {} }')
        _,new=self.execute()
        self.assertEqual(new['route'],'base');self.assertNotEqual(new['baseVersion'],base['baseVersion'])
        self.assertEqual(self.events.count('export'),2)

    def test_base_without_approval_stops_before_prepare_generate_export_and_remote(self):
        with self.assertRaises(p.BaseApprovalRequired):self.execute(approve=False)
        self.assertFalse(any(x in self.events for x in ('prepare','generate','export','capability')))

    def test_new_base_flag_alone_is_not_user_approval(self):
        with self.assertRaises(p.BaseApprovalRequired):self.execute(new_base=True,approve=False)
        self.assertNotIn('generate',self.events);self.assertNotIn('export',self.events)

    def test_unknown_can_publish_on_original_base_with_pending_marker(self):
        _,original=self.execute();exports=self.events.count('export')
        self.text('Assets/Logic/Business/Game.cs','public class Game { public void UnprovenApi() {} }')
        obj,delivery=self.execute(approve=False,allow_unknown=True)
        self.assertEqual(delivery['baseVersion'],original['baseVersion'])
        self.assertEqual(delivery['minigameDirectory'],original['minigameDirectory'])
        self.assertEqual(delivery['compatibilityStatus'],'pending-device-validation')
        self.assertEqual(delivery['deviceStatus'],'pending-device-validation')
        self.assertFalse(core.read(obj.run/'compatibility.json')['compatible'])
        self.assertEqual(self.events.count('export'),exports)
        self.assertFalse((obj.run/'base-necessity.json').exists())
        _,reused=self.execute(approve=False,allow_unknown=True)
        self.assertEqual(reused['compatibilityStatus'],'pending-device-validation')
        self.assertEqual(reused['unknownRequirements'],delivery['unknownRequirements'])

    def test_unknown_without_policy_does_not_automatically_select_new_base(self):
        self.execute();exports=self.events.count('export')
        self.text('Assets/Logic/Business/Game.cs','public class Game { public void UnprovenApi() {} }')
        with self.assertRaises(p.CompatibilityUnknown):self.execute(approve=False)
        self.assertEqual(self.events.count('export'),exports)

    def test_real_missing_is_not_overridden_by_unknown_policy(self):
        self.execute();exports=self.events.count('export')
        self.text('Assets/Logic/Business/Game.cs','public class Game { public void NewApi() {} }')
        with self.assertRaises(p.BaseApprovalRequired):self.execute(approve=False,allow_unknown=True)
        self.assertEqual(self.events.count('export'),exports)

    def test_pending_policy_never_swallows_compiler_or_content_export_failure(self):
        self.execute();published=dict(self.online)
        self.text('Assets/Logic/Business/Game.cs','public class Game { public void UnprovenApi() {} }')
        for stage in ('compile','content'):
            with self.assertRaises(core.ChildFailed):self.execute(approve=False,allow_unknown=True,failing_stage=stage)
            self.assertEqual(self.online,published)

    def test_incompatible_without_approval_stops_before_new_base_generation(self):
        self.execute();before={name:self.events.count(name) for name in ('prepare','generate','export')}
        self.text('Assets/Logic/Business/Game.cs','public class Game { public void NewApi() {} }')
        with self.assertRaises(p.BaseApprovalRequired):self.execute(approve=False)
        self.assertEqual(before,{name:self.events.count(name) for name in before})

    def test_identical_inputs_can_explicitly_export_a_new_base(self):
        _,old=self.execute();second,new=self.execute(new_base=True)
        self.assertEqual(new['route'],'base');self.assertNotEqual(new['baseVersion'],old['baseVersion'])
        self.assertNotEqual(new['minigameDirectory'],old['minigameDirectory'])
        self.assertNotEqual(new['zipPath'],old['zipPath']);self.assertEqual(self.events.count('export'),2)
        self.assertTrue(core.read(second.run/'input.json')['requestedNewBase'])

class IncrementalSvnTests(unittest.TestCase):
    def test_real_in_place_update_deletion_and_restore(self):
        svn=Path('E:/TortoiseSVN/bin/svn.exe');admin=svn.with_name('svnadmin.exe')
        if not admin.exists():self.skipTest('Local SVN tools unavailable')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);repo=root/'repo';author=root/'author'
            def run(args,cwd=None):
                return subprocess.check_output([str(x) for x in args],cwd=cwd,encoding='utf-8')
            run([admin,'create',repo]);url=repo.as_uri()
            run([svn,'checkout',url,author]);(author/'keep.txt').write_text('stable')
            (author/'old.txt').write_text('old');run([svn,'add','keep.txt','old.txt'],author)
            run([svn,'commit','-m','first'],author)
            obj=object.__new__(p.Pipeline);obj.cache=root/'cache';obj.settings={'svn':str(svn)};events=[]
            def command(label,args,cwd=None,**kwargs):
                events.append(label);return run(args,cwd)
            obj.command=command
            def info(rev):
                entry=p.ET.fromstring(run([svn,'info','--xml','-r',str(rev),url])).find('entry')
                return {'url':url,'revision':rev,'uuid':entry.findtext('repository/uuid'),
                        'repositoryRoot':url,'relativeUrl':'^/'}
            old,index=obj.frozen_source(info(1),'client')
            # Adopt a pre-upgrade cache without cloning it, including on first use.
            legacy=obj.cache/'sources'/'legacy';legacy.mkdir(parents=True)
            shutil.move(str(old),str(legacy/'tree'));old=legacy/'tree'
            core.write(legacy/'source.json',{'input':info(1),'files':index})
            for receipt in (obj.cache/'working-sources').glob('*.json'):receipt.unlink()
            run([svn,'delete','old.txt'],author);(author/'new.txt').write_text('new')
            run([svn,'add','new.txt'],author);run([svn,'commit','-m','second'],author)
            with patch.object(core,'copy_tree',side_effect=AssertionError('Whole source copy forbidden')):
                new,new_index=obj.frozen_source(info(2),'client')
            self.assertEqual(events.count('svn-checkout-client'),1)
            self.assertEqual(events.count('svn-update-client'),1)
            self.assertEqual(new,old)
            self.assertIn('new.txt',new_index);self.assertNotIn('old.txt',new_index)
            self.assertEqual((new/'keep.txt').read_text(),'stable')
            obj.frozen_source(info(2),'client');self.assertEqual(events.count('svn-update-client'),1)
            obj.source_info={'client':info(1),'config':info(1)}
            obj.result={'stages':{'sources':{'status':'succeeded','value':{
                'project':str(old),'projectFiles':index,'config':str(old),'configFiles':index}}}}
            obj.restore_working_sources()
            self.assertEqual(core.inventory(old),index)
            new,_=obj.frozen_source(info(2),'client')
            (new/'keep.txt').write_text('tampered')
            with self.assertRaisesRegex(ValueError,'not clean'):obj.frozen_source(info(2),'client')

if __name__=='__main__':unittest.main(verbosity=2)
