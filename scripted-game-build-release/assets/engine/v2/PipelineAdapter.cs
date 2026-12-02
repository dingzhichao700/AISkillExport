#if UNITY_EDITOR && GAMEFRAMEWORK_WECHAT
using System;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using HybridCLR.Editor;
using HybridCLR.Editor.Commands;
using HybridCLR.Editor.Installer;
using HybridCLR.Editor.Settings;
using UnityEditor;
using UnityEditor.Build;
using UnityEditor.AddressableAssets;
using UnityEditor.AddressableAssets.Settings;
using UnityEditor.AddressableAssets.Settings.GroupSchemas;
using UnityEditor.AddressableAssets.Build;
using UnityEngine;
using WeChatWASM;

public static class SvnUrlPipelineAdapter {
    static string Arg(string key) {
        var args=Environment.GetCommandLineArgs();int i=Array.IndexOf(args,key);
        if(i<0 || i+1>=args.Length) throw new ArgumentException(key);
        return args[i+1];
    }
    [Serializable] class Receipt { public string stage,status,error,baseVersion,release,sdkResult; public string[] resolvedPackageAssets; }
    [Serializable] class AssemblyName { public string name; }
    [Serializable] class Catalog { public string[] m_InternalIds=Array.Empty<string>(); }
    static string[] HotNames() {
        var settings=HybridCLRSettings.Instance;
        if(settings.hotUpdateAssemblyDefinitions==null || settings.hotUpdateAssemblyDefinitions.Length==0 ||
           settings.hotUpdateAssemblyDefinitions.Any(x=>x==null) || (settings.hotUpdateAssemblies?.Length??0)!=0)
            throw new InvalidOperationException("Explicit resolvable hot assembly definitions required");
        return settings.hotUpdateAssemblyDefinitions.Select(x=>JsonUtility.FromJson<AssemblyName>(x.text).name+".dll").ToArray();
    }
    public static void Run() {
        string stage=Arg("-pipelineStage");int code=1;
        var receipt=new Receipt{stage=stage,status="failed",baseVersion=Arg("-pipelineBase"),release=Arg("-pipelineRelease")};
        try {
            if(!Application.isBatchMode || EditorUserBuildSettings.activeBuildTarget!=BuildTarget.WebGL)
                throw new InvalidOperationException("Batch WebGL required");
            FrameworkPlatformConfig.Read().ValidateWeChat();HotNames();
            receipt.resolvedPackageAssets=Arg("-pipelineExternalGuids").Split(new[]{','},StringSplitOptions.RemoveEmptyEntries).Select(guid=>{
                string path=AssetDatabase.GUIDToAssetPath(guid);
                if(string.IsNullOrEmpty(path)) throw new InvalidOperationException("Unresolved base-scene/package GUID: "+guid);
                return path;
            }).ToArray();
            EditorUserBuildSettings.development=false;
            PlayerSettings.SetApiCompatibilityLevel(BuildTargetGroup.WebGL,ApiCompatibilityLevel.NET_Unity_4_8);
            PlayerSettings.SetIl2CppCodeGeneration(NamedBuildTarget.WebGL,Il2CppCodeGeneration.OptimizeSpeed);
            if(stage=="prepare") Prepare();
            else if(stage=="generate") Generate();
            else if(stage=="compile") Compile();
            else if(stage=="content") Content();
            else if(stage=="export") receipt.sdkResult=Export();
            else throw new ArgumentException("Unknown stage");
            receipt.status="succeeded";code=0;
        } catch(Exception e) {receipt.error=e.ToString();Debug.LogException(e);}
        finally {File.WriteAllText(Arg("-pipelineReceipt"),JsonUtility.ToJson(receipt,true));EditorApplication.Exit(code);}
    }
    static void Prepare() {
        var settings=HybridCLRSettings.Instance;settings.enable=true;settings.useGlobalIl2cpp=false;HybridCLRSettings.Save();
        PlayerSettings.SetApiCompatibilityLevel(BuildTargetGroup.WebGL,ApiCompatibilityLevel.NET_Unity_4_8);
        var installer=new InstallerController();installer.InstallFromLocal(Arg("-pipelineRuntime"));
        if(!installer.HasInstalledHybridCLR()) throw new InvalidOperationException("HybridCLR install failed");
        AssetDatabase.SaveAssets();
    }
    static void Compile() {
        CompileDllCommand.CompileDll(BuildTarget.WebGL,false);
        foreach(string name in HotNames()) if(!File.Exists(Path.Combine(SettingsUtil.GetHotUpdateDllsOutputDirByTarget(BuildTarget.WebGL),name)))
            throw new FileNotFoundException("Missing compiled hot assembly",name);
    }
    static void Generate() {
        var wx=WXConvertCore.config;wx.CompileOptions.Il2CppOptimizeSize=false;EditorUtility.SetDirty(wx);
        PlayerSettings.SetIl2CppCodeGeneration(NamedBuildTarget.WebGL,Il2CppCodeGeneration.OptimizeSpeed);AssetDatabase.SaveAssets();
        PrebuildCommand.GenerateAll();
        string text=File.ReadAllText("Assets/"+HybridCLRSettings.Instance.outputAOTGenericReferenceFile);
        var section=Regex.Match(text,@"// \{\{ AOT assemblies(.*?)// \}\}",RegexOptions.Singleline);
        if(!section.Success) throw new InvalidOperationException("Missing generated AOT reference section");
        var aot=Regex.Matches(section.Groups[1].Value,"\"([^\"]+\\.dll)\"").Cast<Match>().Select(x=>x.Groups[1].Value).ToArray();
        if(aot.Length==0 || aot.Distinct().Count()!=aot.Length) throw new InvalidOperationException("Invalid AOT list");
        var manifest=new HotUpdateManifest{uiRuntimeContract=UiRuntimeHost.ContractVersion,baseVersion=Arg("-pipelineBase"),release=Arg("-pipelineRelease"),
            resourceRoot="releases/"+Arg("-pipelineRelease")+"/",bundleRoot="bundles/",aot=aot,assemblies=HotNames()};
        SaveManifest(manifest);Stage(manifest,true);
    }
    static void SaveManifest(HotUpdateManifest manifest) {
        Directory.CreateDirectory("Assets/Resources");
        File.WriteAllText("Assets/Resources/GameFrameworkHotUpdateBase.txt",JsonUtility.ToJson(new HotUpdateBootConfig{
            baseVersion=manifest.baseVersion,bootstrapUrl=FrameworkPlatformConfig.Read().GetBootstrapUrl()},true));
        File.WriteAllText(Arg("-pipelineManifest"),JsonUtility.ToJson(manifest,true));
    }
    static void Stage(HotUpdateManifest manifest,bool copyAot) {
        var settings=AddressableAssetSettingsDefaultObject.Settings;
        if(settings==null) throw new InvalidOperationException("Missing Addressables settings");
        settings.profileSettings.SetValue(settings.activeProfileId,"Remote.BuildPath","ServerData/[BuildTarget]");
        settings.profileSettings.SetValue(settings.activeProfileId,"Remote.LoadPath",HotUpdateBootstrap.BundleRoot.TrimEnd('/'));
        settings.BuildRemoteCatalog=false;settings.DisableCatalogUpdateOnStartup=true;
        foreach(var group in settings.groups.Where(x=>x!=null)) {
            var schema=group.GetSchema<BundledAssetGroupSchema>();if(schema==null)continue;
            schema.BuildPath.SetVariableByName(settings,"Remote.BuildPath");schema.LoadPath.SetVariableByName(settings,"Remote.LoadPath");EditorUtility.SetDirty(schema);
        }
        foreach(string name in manifest.assemblies) CopyAndRegister(settings,SettingsUtil.GetHotUpdateDllsOutputDirByTarget(BuildTarget.WebGL),name,"code",true);
        foreach(string name in manifest.aot) CopyAndRegister(settings,SettingsUtil.GetAssembliesPostIl2CppStripDir(BuildTarget.WebGL),name,"aot",copyAot);
        EditorUtility.SetDirty(settings);AssetDatabase.SaveAssets();
    }
    static void CopyAndRegister(AddressableAssetSettings settings,string source,string name,string kind,bool copy) {
        string target="Assets/HotUpdateBytes/"+kind+"/"+name+".bytes";Directory.CreateDirectory(Path.GetDirectoryName(target));
        if(copy) File.Copy(Path.Combine(source,name),target,true);
        if(!File.Exists(target)) throw new FileNotFoundException("Missing base-matched metadata",target);
        RestoreProducerMeta(target,Arg("-pipelineSource"));
        AssetDatabase.ImportAsset(target,ImportAssetOptions.ForceSynchronousImport);
        var group=settings.FindGroup("hotUpdate");if(group==null)throw new InvalidOperationException("Missing hotUpdate group");
        string guid=AssetDatabase.AssetPathToGUID(target);var existing=settings.FindAssetEntry(guid);
        if(existing!=null && existing.parentGroup!=group)throw new InvalidOperationException("Refuse cross-group reassignment");
        settings.CreateOrMoveEntry(guid,group).address="hotupdate/"+kind+"/"+name;
    }
    static void RestoreProducerMeta(string target,string sourceRoot) {
        if(string.IsNullOrEmpty(sourceRoot)) throw new InvalidOperationException("Missing frozen producer source");
        string original=Path.Combine(sourceRoot,target+".meta");
        if(File.Exists(original)) File.Copy(original,target+".meta",true);
        // A genuinely new generated asset has no producer meta; Unity creates it.
    }
    static void BuildResources() {
        AddressablesPrefabDependencyChecker.ValidateOrThrow();
        AddressableAssetSettings.BuildPlayerContent(out AddressablesPlayerBuildResult result);
        if(!string.IsNullOrEmpty(result.Error))throw new InvalidOperationException(result.Error);
    }
    static void Content() {
        var manifest=JsonUtility.FromJson<HotUpdateManifest>(File.ReadAllText(Arg("-pipelineBaseManifest")));
        if(manifest.baseVersion!=Arg("-pipelineBase") || manifest.uiRuntimeContract!=UiRuntimeHost.ContractVersion || !manifest.assemblies.SequenceEqual(HotNames()))
            throw new InvalidOperationException("Base runtime/assembly contract changed");
        manifest.release=Arg("-pipelineRelease");manifest.resourceRoot="releases/"+manifest.release+"/";
        SaveManifest(manifest);Stage(manifest,false);BuildResources();Candidate(manifest);
    }
    static string Export() {
        string output=Arg("-pipelineExport");if(Directory.Exists(output))throw new InvalidOperationException("Export attempt exists");
        Directory.CreateDirectory(output);BuildResources();
        var wx=WXConvertCore.config;wx.ProjectConf.Appid=FrameworkPlatformConfig.Read().appId;wx.ProjectConf.assetLoadType=1;
        wx.CompileOptions.DevelopBuild=false;
        wx.ProjectConf.CDN=Arg("-pipelinePublic").TrimEnd('/');wx.ProjectConf.relativeDST=output.Replace('\\','/');wx.ProjectConf.DST=wx.ProjectConf.relativeDST;
        wx.CompileOptions.DeleteStreamingAssets=true;wx.CompileOptions.fbslim=false;EditorUtility.SetDirty(wx);
        bool background=PlayerSettings.runInBackground;if(!background)throw new InvalidOperationException("Run In Background required");
        AssetDatabase.SaveAssets();WXConvertCore.WXExportError result;
        try {result=WXConvertCore.DoExport(true);} finally {PlayerSettings.runInBackground=background;AssetDatabase.SaveAssets();}
        if(result!=WXConvertCore.WXExportError.SUCCEED || !File.Exists(Path.Combine(output,"minigame/project.config.json")))throw new InvalidOperationException("SDK export incomplete: "+result);
        string js=Path.Combine(output,"minigame/unity-namespace.js");string text=File.ReadAllText(js);
        var pattern=new Regex(@"^unityNamespace\.isCacheableFile = function \(path\) \{[\s\S]*?^\};",RegexOptions.Multiline);
        if(pattern.Matches(text).Count!=1)throw new InvalidOperationException("SDK cache hook changed");
        File.WriteAllText(js,pattern.Replace(text,_=>File.ReadAllText("Assets/Editor/WeChatResourceCache.js.txt").Trim()));
        FrameworkWeChatStartupSkin.Apply(output);
        Candidate(JsonUtility.FromJson<HotUpdateManifest>(File.ReadAllText(Arg("-pipelineManifest"))));return result.ToString();
    }
    static void Candidate(HotUpdateManifest manifest) {
        string runtime=UnityEngine.AddressableAssets.Addressables.BuildPath;
        var rs=JsonUtility.FromJson<UnityEngine.AddressableAssets.Initialization.ResourceManagerRuntimeData>(File.ReadAllText(Path.Combine(runtime,"settings.json")));
        if(!rs.DisableCatalogUpdateOnStartup || rs.CatalogLocations.Count!=1 || rs.CatalogLocations[0].Dependencies.Length!=0 ||
           rs.CatalogLocations[0].InternalId!="{UnityEngine.AddressableAssets.Addressables.RuntimePath}/catalog.json")throw new InvalidOperationException("Catalog protocol changed");
        string cdn=FrameworkPlatformConfig.Read().GetCdnRoot();string release=Path.Combine(cdn,manifest.baseVersion,"releases",manifest.release);
        Directory.CreateDirectory(release);
        foreach(string name in new[]{"settings.json","catalog.json"})File.Copy(Path.Combine(runtime,name),Path.Combine(release,name),false);
        File.WriteAllText(Path.Combine(release,"manifest.json"),JsonUtility.ToJson(manifest,true));
        var catalog=JsonUtility.FromJson<Catalog>(File.ReadAllText(Path.Combine(runtime,"catalog.json")));int count=0;
        foreach(string id in catalog.m_InternalIds.Distinct()) {
            if(!id.EndsWith(".bundle",StringComparison.Ordinal))continue;
            if(!id.StartsWith(HotUpdateBootstrap.BundleRoot,StringComparison.Ordinal))throw new InvalidOperationException("Invalid bundle root");
            string relative=id.Substring(HotUpdateBootstrap.BundleRoot.Length);
            if(!Regex.IsMatch(relative,@"^[A-Za-z0-9_./-]+_[0-9a-f]{16,64}\.bundle$") || relative.Split('/').Any(x=>x==".."||x=="."||x.Length==0))throw new InvalidOperationException("Invalid bundle path");
            string target=Path.Combine(cdn,manifest.baseVersion,"bundles",relative);Directory.CreateDirectory(Path.GetDirectoryName(target));
            File.Copy(Path.Combine("ServerData/WebGL",relative),target,false);count++;
        }
        if(count==0)throw new InvalidOperationException("No bundles");
    }
}
#endif
