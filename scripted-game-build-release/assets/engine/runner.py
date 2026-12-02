"""SVN-BUILD-PIPELINE-01/R1. Standalone runner; Python standard library only.

No imports from the production build/release toolchain. All writes are confined
to the selected run and its unique, fixed COS namespace. Never prints credentials.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
VERSION = "svn-pipeline-r1.6"
UUID = "ccf28309-ed00-4f9c-923b-be985ba82221"
SVN_URL = "svn://159.75.169.174/gameDevProject/StartFront"
PUBLIC = "https://game-res-cdn-1518403929.cos.ap-guangzhou.myqcloud.com/Starfront/"
BUCKET = "game-res-cdn-1518403929"
APPID = "wx1448519cc265ac08"
VIRTUAL = "http://framework-content.invalid/"

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def require(ok, message):
    if not ok:
        raise ValueError(message)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def filesystem_path(path):
    value = os.path.abspath(os.fspath(path))
    if os.name != 'nt' or value.startswith('\\\\?\\'):
        return value
    return '\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value

def copy_tree(source, destination, **kwargs):
    return shutil.copytree(filesystem_path(source), filesystem_path(destination), **kwargs)

def complete_legacy_bundle_inventory(cdn, expected, project):
    """Correct only omitted long-path bundles, anchored to unchanged catalog/output."""
    actual=inventory(cdn)
    require(all(actual.get(k)==v for k,v in expected.items()), 'Existing export file missing or changed')
    additions=sorted(set(actual)-set(expected))
    if not additions:
        return actual, []
    catalogs=[k for k in expected if '/releases/' in k and k.endswith('/catalog.json')]
    require(len(catalogs)==1, 'Ambiguous frozen catalog for inventory correction')
    catalog=read(Path(cdn)/catalogs[0]);base=catalogs[0].split('/')[0]
    proof=[]
    for key in additions:
        require(len(str(Path(cdn).resolve()/key))>=260, 'Unexplained new short-path artifact')
        prefix=base+'/bundles/'
        require(key.startswith(prefix) and key.endswith('.bundle'), 'Unexpected omitted artifact kind')
        relative=key[len(prefix):]
        require(VIRTUAL+relative in catalog['m_InternalIds'], 'Omitted bundle is not in frozen catalog')
        native=safe_child(Path(project)/'ServerData/WebGL',relative)
        require(sha(native)==actual[key]['sha256'], 'Omitted bundle differs from compiler output')
        proof.append({'path':key,'sha256':actual[key]['sha256'],'size':actual[key]['size'],
                      'catalog':catalogs[0],'compilerOutput':str(native),'reason':'legacy inventory omitted Windows long path'})
    return actual, proof

def sha(path):
    h = hashlib.sha256()
    with open(filesystem_path(path), "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def read(path):
    return json.loads(Path(filesystem_path(path)).read_text(encoding="utf-8-sig"))

def write(path, value):
    path = Path(filesystem_path(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)

def inventory(root):
    root = Path(filesystem_path(root))
    require(root.is_dir(), "Missing artifact tree: " + str(root))
    result = {}
    last_progress = time.monotonic()
    for p in sorted(root.rglob("*")):
        require(not p.is_symlink() and not p.is_junction(), "Links forbidden in inputs/artifacts")
        if p.is_file() and ".svn" not in p.relative_to(root).parts:
            result[p.relative_to(root).as_posix()] = {"size": p.stat().st_size, "sha256": sha(p)}
            if time.monotonic() - last_progress > 25:
                print(f"Hashing {root}: {len(result)} files checked", flush=True)
                last_progress = time.monotonic()
    require(result, "Empty artifact tree: " + str(root))
    return result

def tree_summary(path):
    entries = inventory(path)
    return {"sha256": digest(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()),
            "files": len(entries), "bytes": sum(x["size"] for x in entries.values())}

def safe_child(root, relative):
    require(isinstance(relative, str) and re.fullmatch(r"[A-Za-z0-9_./-]+", relative), "Unsafe object path")
    require(all(x not in ("", ".", "..") for x in relative.split("/")), "Unsafe relative path")
    path = (Path(root) / relative).resolve()
    require(path.is_relative_to(Path(root).resolve()), "Path escapes run")
    return path

def install_output_validator(project, tools):
    """Install the approved module and update only its paired lock entry."""
    project, tools = Path(project), Path(tools)
    relative = 'Tools/ResourceGovernance/generated_technical_rules.py'
    lock_path = project / 'Tools/ResourceGovernance/ResourceGovernance.lock.json'
    lock = read(lock_path)
    require(relative in lock.get('files', {}), 'Missing generated-output validator lock entry')
    source = tools / 'generated_technical_rules.py'
    temporary = project / (relative + '.tmp')
    shutil.copyfile(source, temporary)
    os.replace(temporary, project / relative)
    lock['files'][relative] = sha(source)
    write(lock_path, lock)
    return {relative: sha(project / relative), 'Tools/ResourceGovernance/ResourceGovernance.lock.json': sha(lock_path)}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Remote redirect refused")

def fetch(url):
    require(url.startswith(PUBLIC + "svn-pipeline-r1/"), "Read outside test namespace")
    request = urllib.request.Request(url + "?verify=" + uuid.uuid4().hex,
                                     headers={"Cache-Control": "no-cache", "Accept-Encoding": "identity"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=90) as response:
            require(response.headers.get("x-cos-version-id") in (None, "null"),
                    "COS versioning is enabled; create-only protection is not supported")
            return response.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise

class ChildFailed(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

class Runner:
    def __init__(self, args):
        self.args = args
        self.settings = read(ROOT / "machine.json")
        self.pins = read(ROOT / "pins.json")
        self.run_id = args.resume or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", self.run_id), "Invalid run ID")
        self.output_root = Path(getattr(args, "output_root", ROOT / "runs")).resolve()
        require(self.output_root == (ROOT / "runs").resolve(), "Output root must be the approved runner/runs directory")
        self.run = self.output_root / self.run_id
        self.source = self.run / "source"
        self.project = self.run / "client/trunk/Project"
        self.out = self.run / "out"
        self.public = PUBLIC + "svn-pipeline-r1/" + self.run_id + "/"
        self.key_prefix = "Starfront/svn-pipeline-r1/" + self.run_id + "/"
        self.base = "svn6-" + self.run_id
        self.result = {"schema": 1, "runnerVersion": VERSION, "runId": self.run_id, "started": now(),
                       "status": "running", "stages": {}, "sourceRevision": 6, "publicRoot": self.public}
        self.stage_name = "preflight"
        self.exit_code = 10
        self.children = []
        self.may_save = False

    def command(self, label, command, cwd=None, timeout=3600, private=False):
        logs = self.run / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        stem = label + "-" + uuid.uuid4().hex[:8]
        record = {"label": label, "started": now(), "timeoutSeconds": timeout,
                  "executable": str(command[0]), "arguments": "[private COSCLI invocation]" if private else list(map(str, command[1:]))}
        log = logs / (stem + ".log")
        env = dict(os.environ)
        env["DOTNET_ROOT"] = str(Path(self.settings["dotnet"]).parent)
        env["PATH"] = str(Path(self.settings["git"]).parent) + os.pathsep + env["DOTNET_ROOT"] + os.pathsep + env.get("PATH", "")
        started = time.monotonic()
        with log.open("wb") as f:
            p = subprocess.Popen(list(map(str, command)), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL if private else f, stderr=subprocess.DEVNULL if private else subprocess.STDOUT)
            record["pid"] = p.pid
            write(log.with_suffix(".process.json"), record)
            try:
                while True:
                    try:
                        code = p.wait(timeout=30)
                        break
                    except subprocess.TimeoutExpired:
                        print(f"[{now()}] {label}: running ({int(time.monotonic()-started)}s)", flush=True)
                        if time.monotonic() - started >= timeout:
                            # Only this runner's child is terminated. No process-name matching.
                            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                            p.wait()
                            record["timedOut"] = True
                            code = p.returncode
                            break
            except KeyboardInterrupt:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                p.wait()
                record.update(ended=now(), exitCode=p.returncode, interrupted=True)
                write(log.with_suffix(".process.json"), record)
                raise
        record.update(ended=now(), exitCode=code, seconds=round(time.monotonic()-started, 2), log=str(log))
        write(log.with_suffix(".process.json"), record)
        self.children.append(record)
        require(not record.get("timedOut"), "Child timed out; see process receipt")
        if code:
            raise ChildFailed(code, f"{label} failed (native exit {code}); see {log}")
        return log.read_text(encoding="utf-8", errors="replace") if not private else ""

    def stage(self, name, code, action, reusable=True):
        self.stage_name, self.exit_code = name, code
        old = self.result["stages"].get(name)
        if reusable and old and old["status"] == "succeeded":
            artifacts = {} if name in getattr(self, '_verified_checkpoints', set()) else old.get('artifacts', {})
            for path, expected in artifacts.items():
                p = self.run / path
                actual = inventory(p) if isinstance(expected, dict) else sha(p)
                require(actual == expected, "Saved stage artifact changed: " + path)
            print(f"[{now()}] {name}: reusing verified artifacts", flush=True)
            return old.get("value")
        print(f"[{now()}] {name}: starting", flush=True)
        entry = {"status": "running", "started": now(), "attempt": (old or {}).get("attempt", 0) + 1}
        self.result["stages"][name] = entry
        self.save()
        before = len(self.children)
        try:
            value, artifacts = action()
            entry.update(status="succeeded", ended=now(), value=value, artifacts=artifacts)
            return value
        except BaseException as e:
            entry.update(status="failed", ended=now(), error=str(e), nativeExitCode=getattr(e, "code", None))
            raise
        finally:
            entry["processes"] = self.children[before:]
            self.save()

    def save(self):
        write(self.run / "result.json", self.result)

    def artifact(self, path):
        path = Path(path)
        return {path.relative_to(self.run).as_posix(): inventory(path) if path.is_dir() else sha(path)}

    def identity(self):
        tool_files = {p.name: sha(p) for p in ROOT.iterdir() if p.suffix in (".py", ".cs", ".ps1", ".cmd", ".json")}
        external = {}
        for key in ("svn", "unity", "dotnet", "coscli", "git", "python"):
            path = Path(self.settings[key])
            require(path.is_file(), "Missing dependency: " + key)
            external[key] = {"path": str(path), "sha256": sha(path)}
            require(external[key]["sha256"] == self.pins["executables"][key], "Dependency hash changed: " + key)
        trees = {}
        for path, expected in self.pins.get("externalTrees", {}).items():
            print("Checking locked tool files: " + path, flush=True)
            trees[path] = tree_summary(path)
            require(trees[path] == expected, "Tool runtime/module changed: " + path)
        require(Path(self.settings["cosConfig"]).is_file(), "COS encrypted configuration missing")
        require((Path(self.settings["unity"]).parent / "Data/PlaybackEngines/WebGLSupport").is_dir(), "WebGL module missing")
        require(shutil.disk_usage(ROOT).free >= 30 * 1024**3, "At least 30GiB free disk required")
        return {"runnerVersion": VERSION, "revision": self.args.revision, "platform": self.args.platform,
                "outputRoot": str(self.output_root),
                "environment": self.args.environment, "repositoryUrl": SVN_URL, "repositoryUUID": UUID,
                "toolFiles": tool_files, "externalTools": external, "runtimeSources": self.pins["runtimeSources"],
                "externalTrees": trees,
                "publicRoot": self.public, "appId": APPID, "baseVersion": self.base,
                "optimization": {"fbslim": False, "reason": "SDK asynchronous optional optimization excluded"}}

    def checkout(self):
        self.source.mkdir(exist_ok=True)
        for relative in ("client/trunk/Project", "config/trunk", "client/trunk/文档"):
            target = self.source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            self.command("svn-checkout-" + ("docs" if "文档" in relative else relative.split("/")[0]),
                         [self.settings["svn"], "checkout", "--non-interactive", "--ignore-externals", "-r", "6",
                          SVN_URL + "/" + relative + "@6", target], timeout=3600)
            info = ET.fromstring(self.command("svn-info", [self.settings["svn"], "info", "--xml", target]))
            require(info.find("entry").attrib["revision"] == "6" and info.findtext("entry/repository/uuid") == UUID, "SVN identity mismatch")
            status = ET.fromstring(self.command("svn-status", [self.settings["svn"], "status", "--xml", "--no-ignore", target]))
            require(not status.findall(".//entry"), "Checkout is not clean")
        raw = self.source / "client/trunk/Project"
        for path, expected in self.pins["projectFiles"].items():
            require(sha(raw / path) == expected, "r6 critical input mismatch: " + path)
        for d, expected in self.pins["projectTrees"].items():
            require(inventory(raw / d) == expected, "r6 locked tool/SDK tree mismatch: " + d)
        source_index = inventory(self.source)
        write(self.run / "source-index.json", source_index)
        return {"files": len(source_index)}, self.artifact(self.source)

    def runtime(self):
        runtime = self.run / "runtime"
        runtime.mkdir(exist_ok=True)
        for name, pin in self.pins["runtimeSources"].items():
            dest = runtime / name
            self.command("git-init-" + name, [self.settings["git"], "init", dest])
            remotes = self.command("git-remotes-" + name, [self.settings["git"], "-C", dest, "remote"]).splitlines()
            if "origin" not in remotes:
                self.command("git-remote-" + name, [self.settings["git"], "-C", dest, "remote", "add", "origin", pin["url"]])
            require(self.command("git-url", [self.settings["git"], "-C", dest, "remote", "get-url", "origin"]).strip() == pin["url"], "Runtime repository origin changed")
            self.command("git-fetch-" + name, [self.settings["git"], "-C", dest, "fetch", "--depth=1", "origin", pin["commit"]])
            self.command("git-checkout-" + name, [self.settings["git"], "-C", dest, "checkout", "--detach", pin["commit"]])
            require(self.command("git-head", [self.settings["git"], "-C", dest, "rev-parse", "HEAD"]).strip() == pin["commit"], "Runtime source commit mismatch")
        merged = runtime / "merged/libil2cpp"
        if merged.exists():
            merged.rename(runtime / ("incomplete-merge-" + uuid.uuid4().hex[:8]))
        shutil.copytree(runtime / "il2cpp_plus/libil2cpp", merged)
        shutil.copytree(runtime / "hybridclr/hybridclr", merged / "hybridclr")
        return str(merged), self.artifact(merged)

    def remote_capability(self):
        # No bucket-administration permission required. A fresh object reveals the
        # current versioning mode via the GET response. A second, differing write
        # must fail and the first bytes must survive. Only this run's probe key is touched.
        probe = self.run / ("probe-" + uuid.uuid4().hex[:12])
        probe.mkdir()
        key = "_pipeline-probes/" + probe.name + ".txt"
        first, second = probe / "first.txt", probe / "second.txt"
        first.write_bytes(b"SVN-PIPELINE-R1 original probe\n")
        second.write_bytes(b"SVN-PIPELINE-R1 overwrite must be rejected\n")
        require(fetch(self.public + key) is None, "Probe key collision")
        def command(path, label):
            return self.command(label, [self.settings["coscli"], "cp", path,
                "cos://" + BUCKET + "/" + self.key_prefix + key, "-c", self.settings["cosConfig"],
                "--disable-log", "--process-log=false", "--fail-output=false", "--check-point=false",
                "--forbid-overwrite", "--meta", "Cache-Control:no-cache,no-store"], private=True)
        command(first, "cos-capability-create")
        write(probe / "receipt.json", {"key": key, "firstSha256": sha(first), "state": "created-awaiting-verification", "created": now()})
        # fetch rejects an enabled-versioning response, before any overwrite probe.
        require(fetch(self.public + key) == first.read_bytes(), "Probe upload/anonymous read failed")
        rejected = None
        try:
            command(second, "cos-capability-expected-rejection")
        except ChildFailed as e:
            rejected = e.code
        observed = fetch(self.public + key)
        unchanged = observed == first.read_bytes()
        receipt = {"key": key, "firstSha256": sha(first), "expectedRejectedNativeExitCode": rejected,
                   "originalUnchanged": unchanged, "checked": now(), "scope": "current run test prefix only; bucket settings unchanged"}
        receipt["observedSha256"] = digest(observed) if observed is not None else None
        write(probe / "receipt.json", receipt)
        require(rejected is not None and unchanged, "COSCLI forbid-overwrite capability failed; deployment stopped")
        return receipt, self.artifact(probe / "receipt.json")

    def configure(self):
        # Preserve incomplete, runner-owned copies before retrying materialization.
        if self.project.exists():
            self.project.rename(self.run / ("incomplete-project-" + uuid.uuid4().hex[:8]))
        if (self.run / "config/trunk").exists():
            (self.run / "config/trunk").rename(self.run / ("incomplete-config-" + uuid.uuid4().hex[:8]))
        shutil.copytree(self.source / "client/trunk/Project", self.project, ignore=shutil.ignore_patterns(".svn"))
        shutil.copytree(self.source / "config/trunk", self.run / "config/trunk", ignore=shutil.ignore_patterns(".svn"))
        config_path = self.project / "ProjectSettings/FrameworkPlatform.json"
        config = read(config_path)
        require(config["appId"] == APPID and config["bootstrapUrl"] == PUBLIC + "bootstrap.json", "Unexpected r6 deployment identity")
        config["bootstrapUrl"] = self.public + "bootstrap.json"
        config["cdnRoot"] = str(self.out / "cdn")
        # Independent test environment; no production transaction binding is inherited.
        config["buildRelease"] = {"deployment": {"kind": "cos", "bucket": BUCKET, "region": "ap-guangzhou",
            "projectSubdirectory": self.key_prefix.rstrip("/"), "publicRoot": self.public}}
        write(config_path, config)
        adapter = self.project / "Assets/Editor/SvnPipelineAdapter.cs"
        shutil.copyfile(self.run / "tools/PipelineAdapter.cs", adapter)
        install_output_validator(self.project, self.run / 'tools')
        write(self.run / "adaptations.json", {"frameworkConfig": config, "adapterSha256": sha(adapter), "changes": ["test-only URLs/local CDN", "versioned Editor adapter", "current-output validator and paired governance lock entry"], "originalProject": str(self.source)})
        immutable = {}
        for folder in ("Assets/Scripts", "Packages", "ConfigResource", "Tools"):
            for relative, entry in inventory(self.project / folder).items():
                if folder == "Assets/Scripts" and relative.startswith("csharp/login/cfg/"):
                    continue
                immutable[folder + "/" + relative] = entry["sha256"]
        for path in ("Assets/Editor/SvnPipelineAdapter.cs", "Assets/Editor/FrameworkPlatformConfig.cs", "Assets/Editor/FrameworkWeChatStartupSkin.cs", "Assets/Editor/WeChatResourceCache.js.txt"):
            immutable[path] = sha(self.project / path)
        write(self.run / "build-immutable-input.json", immutable)
        return None, {**self.artifact(self.run / "adaptations.json"), **self.artifact(self.run / "build-immutable-input.json")}

    def config_generate(self):
        conf = self.project / "ConfigResource"
        lock = read(self.project / "Tools/Luban.lock.json")
        for item in lock["files"]:
            require(sha(self.project / "Tools/Luban" / item["path"]).upper() == item["sha256"].upper(), "Luban lock mismatch")
        attempt = self.result["stages"]["configuration"]["attempt"]
        snapshot = self.out / f"configuration-{attempt}"
        self.command("luban", [self.settings["dotnet"], "exec", "--fx-version", "8.0.34", "--roll-forward", "Disable", self.project / "Tools/Luban/Luban.dll", "-t", "client", "-d", "json", "-c", "cs-simple-json",
                     "--conf", conf / "luban.conf", "-x", "outputCodeDir=" + str(snapshot / "code"),
                     "-x", "outputDataDir=" + str(snapshot / "data")], cwd=conf)
        data = snapshot / "data"
        files = list(data.glob("*.json"))
        require(files, "No generated configuration data")
        for p in files:
            read(p)
        for kind, relative in (("data", "Assets/ConfigBin"), ("code", "Assets/Scripts/csharp/login/cfg")):
            target = self.project / relative
            if target.exists():
                target.rename(self.out / f"previous-configuration-{attempt}-{kind}")
            shutil.copytree(snapshot / kind, target)
            original = self.source / "client/trunk/Project" / relative
            for p in target.rglob("*"):
                if not p.is_file():
                    continue
                meta = original / (p.relative_to(target).as_posix() + ".meta")
                if meta.is_file():
                    shutil.copyfile(meta, Path(str(p) + ".meta"))
            for p in original.rglob("*.meta"):
                if p.name.endswith(".cs.meta") or p.name.endswith(".json.meta"):
                    continue
                dest = target / p.relative_to(original)
                if dest.parent.exists():
                    shutil.copyfile(p, dest)
        return {"jsonFiles": len(files), "generator": lock["version"]}, self.artifact(snapshot)

    def upgrade_failed_export(self, previous, current):
        """Narrow R1.1 export repair; preserve original inputs/results and valid artifacts.
        All previous successful outputs and all build inputs are reverified first.
        Only the approved current-output verifier is replaced in the build copy.
        """
        saved = read(self.run / 'result.json')
        require(previous.get('runnerVersion') in ('svn-pipeline-r1.1', 'svn-pipeline-r1.2') and current.get('runnerVersion') == VERSION,
                'Input/tool identity changed; unsupported upgrade')
        require(saved.get('status') == 'failed' and saved.get('failedStage') == 'unity-export', 'Only failed export can be repaired')
        require(saved['stages'].get('unity-generate', {}).get('status') == 'succeeded', 'No valid generated checkpoint')
        require(not any(saved['stages'].get(k, {}).get('status') == 'succeeded' for k in ('unity-export', 'package', 'deploy', 'activate', 'verify')), 'Published/exported checkpoint cannot be upgraded')
        require({k:v for k,v in previous.items() if k not in ('runnerVersion','toolFiles')} ==
                {k:v for k,v in current.items() if k not in ('runnerVersion','toolFiles')}, 'Source/dependency/environment changed; refuse upgrade')
        allowed = {'runner.py', 'test_runner.py', 'selfcheck.py', 'generated_technical_rules.py'}
        for name in set(previous['toolFiles']) | set(current['toolFiles']):
            if previous['toolFiles'].get(name) != current['toolFiles'].get(name):
                require(name in allowed, 'Unrelated tool changed: ' + name)
        previous_tools = self.run / ('tools-r1.2' if previous['runnerVersion'] == 'svn-pipeline-r1.2' else 'tools')
        for name, expected in previous['toolFiles'].items():
            require(sha(previous_tools / name) == expected, 'Original frozen tool changed: ' + name)
        for name, entry in saved['stages'].items():
            if entry['status'] != 'succeeded':
                continue
            for relative, expected in entry.get('artifacts', {}).items():
                path = (self.run / relative).resolve()
                require(path.is_relative_to(self.run.resolve()), 'Checkpoint path escaped run')
                require((inventory(path) if isinstance(expected, dict) else sha(path)) == expected,
                        'Checkpoint artifact changed: ' + relative)
        self._verified_checkpoints = {name for name, entry in saved['stages'].items() if entry['status'] == 'succeeded'}
        relative = 'Tools/ResourceGovernance/generated_technical_rules.py'
        expected_inputs = read(self.run / 'build-immutable-input.json')
        replacement_hash = current['toolFiles']['generated_technical_rules.py']
        for path, expected in expected_inputs.items():
            actual = sha(self.project / path)
            require(actual == expected or (path == relative and actual == replacement_hash), 'Existing build input changed: ' + path)
        # Independently recheck current DLL/AOT bytes before accepting checkpoint reuse.
        import importlib.util
        spec = importlib.util.spec_from_file_location('pipeline_output_validation', ROOT / 'generated_technical_rules.py')
        validator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        outputs = validator.verified_outputs(self.project, {})
        destination = self.run / 'upgrades/r1.3'
        destination.mkdir(parents=True, exist_ok=True)
        if not (destination / 'result-before.json').exists():
            shutil.copyfile(self.run / 'result.json', destination / 'result-before.json')
            shutil.copyfile(self.source / 'client/trunk/Project' / relative, destination / 'generated_technical_rules.before.py')
            shutil.copyfile(self.project / 'Tools/ResourceGovernance/ResourceGovernance.lock.json', destination / 'ResourceGovernance.lock.before.json')
        tools = self.run / 'tools-r1.3'
        tools.mkdir(exist_ok=True)
        for name, expected in current['toolFiles'].items():
            require(sha(ROOT / name) == expected, 'Tool changed during upgrade')
            shutil.copyfile(ROOT / name, tools / name)
        changed = install_output_validator(self.project, tools)
        write(destination / 'upgrade.json', {'from': previous['runnerVersion'], 'to': VERSION, 'approvedScope': 'User-approved minimal validation repair',
              'originalInputSha256': sha(self.run / 'input.json'), 'changedProjectFileHashes': changed, 'verifiedCompilerOutputs': len(outputs),
              'reuse': 'checkout/runtime/configuration/prepare/generate retained after artifact verification', 'time': now()})
        write(self.run / 'input-r1.3.json', current)

    def upgrade_failed_package(self, previous, current):
        """R1.3 -> R1.4: packaging-only correction, no Unity/project edits."""
        saved = read(self.run / 'result.json')
        require(previous.get('runnerVersion') in ('svn-pipeline-r1.3','svn-pipeline-r1.4','svn-pipeline-r1.5') and current.get('runnerVersion') == VERSION, 'Unsupported package upgrade')
        require(saved.get('status') == 'failed' and saved.get('failedStage') == 'package' and
                saved['stages'].get('unity-export', {}).get('status') == 'succeeded', 'No successful export checkpoint')
        require(not any(saved['stages'].get(k, {}).get('status') == 'succeeded' for k in ('package','deploy','activate','verify')), 'Deployable/published result cannot be upgraded')
        require({k:v for k,v in previous.items() if k not in ('runnerVersion','toolFiles')} ==
                {k:v for k,v in current.items() if k not in ('runnerVersion','toolFiles')}, 'Source/dependency/environment changed')
        for name in set(previous['toolFiles']) | set(current['toolFiles']):
            if previous['toolFiles'].get(name) != current['toolFiles'].get(name):
                require(name in {'runner.py','test_runner.py'}, 'Unrelated package tool changed: ' + name)
        previous_suffix=previous['runnerVersion'].removeprefix('svn-pipeline-')
        for name, expected in previous['toolFiles'].items():
            require(sha(self.run/('tools-'+previous_suffix)/name) == expected, 'Previous frozen tool changed')
        inventory_corrections=[]
        for name, entry in saved['stages'].items():
            if entry['status'] != 'succeeded':
                continue
            for relative, expected in entry.get('artifacts', {}).items():
                path=(self.run/relative).resolve()
                require(path.is_relative_to(self.run.resolve()), 'Checkpoint escapes run')
                actual=inventory(path) if isinstance(expected,dict) else sha(path)
                cdn_artifact='out/cdn-'+str(saved['stages']['unity-export']['attempt'])
                if actual != expected and name=='unity-export' and relative==cdn_artifact:
                    print('Validating omitted long-path bundles in '+relative,flush=True)
                    actual,proof=complete_legacy_bundle_inventory(path,expected,self.project)
                    inventory_corrections.append({'artifact':relative,'previous':expected,'corrected':actual,'proof':proof})
                else:
                    require(actual == expected, 'Checkpoint artifact changed: '+relative)
        self._verified_checkpoints={name for name, entry in saved['stages'].items() if entry['status']=='succeeded'}
        destination=self.run/'upgrades/r1.6';destination.mkdir(parents=True,exist_ok=True)
        if not (destination/'result-before.json').exists():
            shutil.copyfile(self.run/'result.json',destination/'result-before.json')
        tools=self.run/'tools-r1.6';tools.mkdir(exist_ok=True)
        for name,expected in current['toolFiles'].items():
            require(sha(ROOT/name)==expected,'Tool changed during package upgrade')
            shutil.copyfile(ROOT/name,tools/name)
        write(destination/'upgrade.json',{'from':previous['runnerVersion'],'to':VERSION,'time':now(),
              'scope':'Windows long-path packaging only; no project/source/Unity changes','reusedExport':saved['stages']['unity-export']['value'],
              'previousInputSha256':sha(self.run/('input-'+previous_suffix+'.json'))})
        if inventory_corrections:
            write(destination/'inventory-correction.json',inventory_corrections)
            for correction in inventory_corrections:
                saved['stages']['unity-export']['artifacts'][correction['artifact']]=correction['corrected']
            saved['inventoryCorrection']='upgrades/r1.6/inventory-correction.json'
            write(self.run/'result.json',saved)
        write(self.run/'input-r1.6.json',current)

    def unity(self, stage):
        for relative, expected in read(self.run / "build-immutable-input.json").items():
            if (self.run / 'input-r1.3.json').exists():
                expected = read(self.run / 'upgrades/r1.3/upgrade.json')['changedProjectFileHashes'].get(relative, expected)
            elif (self.run / 'input-r1.2.json').exists() and relative == 'Tools/ResourceGovernance/generated_technical_rules.py':
                expected = read(self.run / 'input-r1.2.json')['toolFiles']['generated_technical_rules.py']
            require(sha(self.project / relative) == expected, "Build input changed: " + relative)
        cfg_artifacts = self.result["stages"]["configuration"]["artifacts"]
        snapshot = self.run / next(iter(cfg_artifacts))
        for kind, relative, ext in (("data", "Assets/ConfigBin", ".json"), ("code", "Assets/Scripts/csharp/login/cfg", ".cs")):
            expected = {p.relative_to(snapshot / kind).as_posix(): sha(p) for p in (snapshot / kind).rglob("*" + ext)}
            actual = {p.relative_to(self.project / relative).as_posix(): sha(p) for p in (self.project / relative).rglob("*" + ext)}
            require(actual == expected, "Generated config changed or stale files remain")
        attempt = self.result["stages"]["unity-" + stage]["attempt"]
        receipt = self.run / f"logs/unity-{stage}-{attempt}.json"
        log = self.run / f"logs/unity-{stage}-{attempt}.native.log"
        export = self.out / f"export-{attempt}"
        # Failed export attempts are retained; each retry gets a fresh local CDN.
        if stage == "export":
            config = read(self.project / "ProjectSettings/FrameworkPlatform.json")
            config["cdnRoot"] = str(self.out / f"cdn-{attempt}")
            write(self.project / "ProjectSettings/FrameworkPlatform.json", config)
        self.command("unity-" + stage, [self.settings["unity"], "-batchmode", "-nographics", "-buildTarget", "WebGL", "-projectPath", self.project,
                     "-executeMethod", "SvnPipelineAdapter.Run", "-logFile", log, "-pipelineStage", stage, "-pipelineBase", self.base,
                     "-pipelineRuntime", self.run / "runtime/merged/libil2cpp", "-pipelineReceipt", receipt,
                     "-pipelineManifest", self.out / "manifest.json", "-pipelineExport", export, "-pipelinePublic", self.public], timeout=10800)
        require(receipt.exists() and read(receipt).get("status") == "succeeded" and read(receipt).get("stage") == stage, "Missing current Unity success receipt")
        native = log.read_text(encoding="utf-8", errors="replace")
        require(not re.search(r"error CS\d+|Aborting batchmode|executeMethod.*(not found|failed)", native, re.I), "Unity native log contains failure")
        artifacts = self.artifact(receipt)
        if stage == "generate":
            artifacts.update(self.artifact(self.out / "manifest.json"))
            # Exact generated outputs retained for subsequent independent audit.
            snapshot = self.out / f"generated-{attempt}"
            shutil.copytree(self.project / "Assets/HotUpdateBytes", snapshot / "HotUpdateBytes", dirs_exist_ok=True)
            shutil.copytree(self.project / "Assets/Editor/HybridCLRGenerate", snapshot / "HybridCLRGenerate", dirs_exist_ok=True)
            artifacts.update(self.artifact(snapshot))
        if stage == "export":
            artifacts.update(self.artifact(export))
            artifacts.update(self.artifact(self.out / f"cdn-{attempt}"))
            return {"export": str(export), "cdn": str(self.out / f"cdn-{attempt}")}, artifacts
        return None, artifacts

    def package(self):
        exported = self.result["stages"]["unity-export"]["value"]
        export, cdn = Path(exported["export"]), Path(exported["cdn"])
        manifest = read(self.out / "manifest.json")
        require(manifest["baseVersion"] == self.base and manifest["release"] == self.base, "Base/content mismatch")
        require(manifest["resourceRoot"] == "releases/" + self.base + "/" and manifest["bundleRoot"] == "bundles/", "Unexpected runtime protocol")
        require(manifest["aot"] and set(manifest["assemblies"]) == {"HotUpdateCore.dll", "Login.dll", "Main.dll"}, "Assembly manifest incomplete")
        package = read(export / "minigame/project.config.json")
        require(package["appid"] == APPID, "Exported AppID mismatch")
        boot = read(self.project / "Assets/Resources/GameFrameworkHotUpdateBase.txt")
        require(boot == {"baseVersion": self.base, "bootstrapUrl": self.public + "bootstrap.json"}, "Package boot input mismatch")
        game_js = (export / "minigame/game.js").read_text(encoding="utf-8-sig")
        require(re.search(r"DATA_CDN\s*:\s*['\"]" + re.escape(self.public.rstrip('/')) + r"/?['\"]", game_js), "SDK CDN does not match test root")
        require(any((export / "minigame").rglob("*.wasm*")), "No wasm in import package")
        require(any((export / "webgl").rglob("*.webgl.data.unityweb.bin*")) or any((export / "minigame/data-package").glob("*")), "No first data package")
        attempt = self.result["stages"]["package"]["attempt"]
        upload = self.out / f"upload-{attempt}"
        copy_tree(cdn, upload)
        # The SDK places data packages and audio in webgl/, loaded relative to CDN.
        # Keep the complete WebGL export so SDK-specific files are not guessed away.
        for src in (export / "webgl").iterdir():
            if src.is_dir():
                copy_tree(src, upload / src.name, dirs_exist_ok=False)
            else:
                shutil.copy2(filesystem_path(src), filesystem_path(upload / src.name))
        pointer = upload / self.base / "current.json"
        write(pointer, manifest)
        write(upload / "bootstrap.json", {"bases": [{"baseVersion": self.base, "manifestUrl": self.base + "/current.json"}]})
        index = inventory(upload)
        require(any(x.endswith(".bundle") for x in index), "No bundles staged")
        write(self.out / "artifact-index.json", index)
        write(self.out / "upload-location.json", {"path": str(upload)})
        write(self.out / "delivery.json", {"runId": self.run_id, "sourceRevision": 6, "baseVersion": self.base, "contentVersion": self.base,
            "minigameDirectory": str(export / "minigame"), "bootstrapUrl": self.public + "bootstrap.json", "appId": APPID,
            "deviceStatus": "not-yet-tested", "immutableIndex": str(self.out / "artifact-index.json")})
        # Import directory also remains available; archive is a convenience artifact.
        shutil.make_archive(str(self.out / "minigame-import"), "zip", export / "minigame")
        return read(self.out / "delivery.json"), {**self.artifact(upload), **self.artifact(self.out / "upload-location.json"), **self.artifact(self.out / "artifact-index.json"),
                                                **self.artifact(self.out / "minigame-import.zip")}

    def remote_check(self, key, expected, allow_missing=False):
        safe_child(self.upload_root(), key)
        data = fetch(self.public + key)
        if data is None and allow_missing:
            return False
        require(data is not None and digest(data) == expected, "Remote missing or changed: " + key)
        return True

    def upload_one(self, key, expected, pointer=False):
        path = safe_child(self.upload_root(), key)
        require(sha(path) == expected, "Local artifact changed: " + key)
        if self.remote_check(key, expected, allow_missing=True):
            return "reused"
        # All objects (including test mapping) are create-only. Existing changed
        # objects are refused; no remote overwrite command exists in this runner.
        self.command("cos-upload-" + digest(key.encode())[:12], [self.settings["coscli"], "cp", path,
            "cos://" + BUCKET + "/" + self.key_prefix + key, "-c", self.settings["cosConfig"], "--disable-log",
            "--process-log=false", "--fail-output=false", "--check-point=false", "--forbid-overwrite",
            "--meta", "Cache-Control:" + ("no-cache,no-store,must-revalidate" if pointer else "public,max-age=31536000,immutable")], private=True)
        self.remote_check(key, expected)
        return "uploaded"

    def upload_root(self):
        path = Path(read(self.out / "upload-location.json")["path"]).resolve()
        require(path.is_relative_to(self.out.resolve()), "Upload root escapes run")
        return path

    def deploy(self):
        index = read(self.out / "artifact-index.json")
        pointers = {"bootstrap.json", self.base + "/current.json"}
        receipt = {}
        for key, entry in index.items():
            if key in pointers:
                continue
            receipt[key] = {"sha256": entry["sha256"], "action": self.upload_one(key, entry["sha256"])}
            write(self.run / "remote-index.json", receipt)
        return {"files": len(receipt)}, self.artifact(self.run / "remote-index.json")

    def activate(self):
        index = read(self.out / "artifact-index.json")
        pointers = [self.base + "/current.json", "bootstrap.json"]
        # Verify every immutable file immediately before exposing the mapping.
        for key, entry in index.items():
            if key not in pointers:
                self.remote_check(key, entry["sha256"])
        baseline = {}
        for key in pointers:
            data = fetch(self.public + key)
            baseline[key] = None if data is None else digest(data)
            require(baseline[key] in (None, index[key]["sha256"]), "Test mapping changed; refuse activation")
        if not (self.run / "mapping-baseline.json").exists():
            write(self.run / "mapping-baseline.json", baseline)
        write(self.run / ("mapping-observation-" + uuid.uuid4().hex[:8] + ".json"), baseline)
        for key in pointers:
            self.upload_one(key, index[key]["sha256"], pointer=True)
        write(self.run / "activation.json", {"activated": now(), "baseline": baseline, "mapping": pointers,
              "recovery": "Re-run --resume with the same input; verified identical mapping is idempotent. Changed mapping is refused."})
        return None, self.artifact(self.run / "activation.json")

    def verify(self):
        index = read(self.out / "artifact-index.json")
        for key, entry in index.items():
            self.remote_check(key, entry["sha256"])
        delivery = read(self.out / "delivery.json")
        delivery.update(remoteStatus="verified", verified=now(), files=len(index))
        write(self.out / "delivery.json", delivery)
        return delivery, self.artifact(self.out / "delivery.json")

    def execute(self):
        print('Pipeline '+VERSION+' | '+str(Path(__file__).resolve())+' | run '+self.run_id,flush=True)
        require(self.args.revision == 6 and self.args.platform == "WeChat" and self.args.environment == "test", "Only approved r6 / WeChat / test is supported")
        if self.args.resume:
            require(self.run.is_dir(), "Unknown run")
        else:
            self.run.mkdir(parents=True, exist_ok=False)
        self.out.mkdir(exist_ok=True)
        # OS-held byte-range lock. Kernel releases it after crash, file retained.
        import msvcrt
        lock_path = ROOT / "test-environment.lock"
        with lock_path.open("a+b") as lock:
            lock.seek(0)
            if lock.read(1) == b"":
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                self.may_save = not bool(self.args.resume)
                identity = self.identity()
                input_file = self.run / "input.json"
                if self.args.resume:
                    upgraded_input = self.run / 'input-r1.6.json'
                    if upgraded_input.exists():
                        require(read(upgraded_input) == identity, "Input/tool identity changed; refuse resume")
                    elif any((self.run/('input-'+v+'.json')).exists() for v in ('r1.5','r1.4','r1.3')):
                        prior=next(v for v in ('r1.5','r1.4','r1.3') if (self.run/('input-'+v+'.json')).exists())
                        previous=read(self.run/('input-'+prior+'.json'))
                        if previous != identity:
                            self.upgrade_failed_package(previous,identity)
                    elif read(input_file) != identity:
                        previous_input = self.run / 'input-r1.2.json'
                        self.upgrade_failed_export(read(previous_input if previous_input.exists() else input_file), identity)
                    self.result = read(self.run / "result.json")
                    self.may_save = True
                    self.result.update(status="running", resumed=now(), runnerVersion=VERSION)
                else:
                    write(input_file, identity)
                    frozen_tools = self.run / "tools"
                    frozen_tools.mkdir()
                    for name, expected in identity["toolFiles"].items():
                        require(sha(ROOT / name) == expected, "Tool changed while freezing: " + name)
                        shutil.copyfile(ROOT / name, frozen_tools / name)
                active=next((v for v in ('r1.6','r1.5','r1.4','r1.3') if (self.run/('input-'+v+'.json')).exists()),None)
                frozen_dir = self.run / ('tools-'+active if active else 'tools')
                for name, expected in identity["toolFiles"].items():
                    require(sha(frozen_dir / name) == expected, "Frozen tool changed: " + name)
                write(self.run / "owner.json", {"pid": os.getpid(), "runId": self.run_id, "started": now(), "threadId": "01a1edef-00d7-7272-9969-fb137d4a0468"})
                self.save()
                self.stage("checkout", 10, self.checkout)
                self.stage("remote-capability", 40, self.remote_capability, reusable=False)
                self.stage("runtime", 10, self.runtime)
                self.stage("configure", 10, self.configure)
                self.stage("configuration", 20, self.config_generate)
                self.stage("unity-prepare", 20, lambda: self.unity("prepare"))
                self.stage("unity-generate", 20, lambda: self.unity("generate"))
                self.stage("unity-export", 30, lambda: self.unity("export"))
                self.stage("package", 30, self.package)
                self.stage("deploy", 40, self.deploy, reusable=False)
                self.stage("remote-capability-before-activation", 40, self.remote_capability, reusable=False)
                self.stage("activate", 40, self.activate, reusable=False)
                delivery = self.stage("verify", 50, self.verify, reusable=False)
                self.result.update(status="succeeded", ended=now(), exitCode=0, delivery=delivery, deviceStatus="awaiting-user-verification")
                self.save()
                print(json.dumps({"status": "succeeded", "runId": self.run_id, "delivery": delivery}, ensure_ascii=False), flush=True)
                return 0
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--platform", required=True, choices=["WeChat"])
    parser.add_argument("--environment", required=True, choices=["test"])
    parser.add_argument("--output-root", required=True, help="Approved runs directory, outside the SVN tree")
    parser.add_argument("--resume", help="Resume an unchanged run by exact run ID")
    args = parser.parse_args()
    runner = Runner(args)
    try:
        return runner.execute()
    except BaseException as e:
        code = 60 if isinstance(e, KeyboardInterrupt) or "timed out" in str(e) else runner.exit_code
        runner.result.update(status="failed", ended=now(), exitCode=code, failedStage=runner.stage_name,
                             error=str(e), nativeExitCode=getattr(e, "code", None))
        if runner.may_save and runner.run.exists():
            runner.save()
        if runner.run.exists():
            write(runner.run/('logs/failure-'+uuid.uuid4().hex[:8]+'.json'),{'runnerVersion':VERSION,'runnerPath':str(Path(__file__).resolve()),
                  'runId':runner.run_id,'stage':runner.stage_name,'error':str(e),'traceback':traceback.format_exc(),'time':now()})
        print(f"FAILED [{runner.stage_name}] exit={code}: {e}", file=sys.stderr)
        print("Run ID: " + runner.run_id + "; inspect result.json and logs before retry.", file=sys.stderr)
        return code

if __name__ == "__main__":
    sys.exit(main())
