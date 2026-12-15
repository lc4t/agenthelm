"""Exercise the project bridge in isolated release layouts, including the shipped 6.17 CLI."""
from __future__ import annotations

import io
import json
import os
import select
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HOST = Path("plugins/agent-pack/runtime/agenthelm.py")
PLUGIN = Path("plugins/project-orchestrator")
LAUNCHER = ROOT / "plugins/agents-init/skills/agents-init/launcher.sh"
# Every child has an isolated home. Even a regression cannot launch a real opener,
# a client or git. The synthetic adapter is allowed so implicit execution is visible.
GUARD = """
import os, sys
def guard(event, args):
    root = os.environ.get('NO_PROJECT_READ')
    if root and event in ('open', 'os.listdir', 'os.scandir', 'sqlite3.connect') and not isinstance(args[0], int):
        if os.path.abspath(args[0]).startswith(root):
            os._exit(92)
    if event == 'subprocess.Popen' and args[0] == './adapter':
        return
    if event in ('subprocess.Popen', 'os.system', 'os.posix_spawn', 'socket.connect', 'socket.getaddrinfo'):
        if os.environ.get('STUB_HEALTH') and event == 'subprocess.Popen':
            raise FileNotFoundError('offline health fixture')
        print('unexpected', event, args[:2], file=sys.stderr, flush=True)
        os._exit(91)
sys.addaudithook(guard)
"""


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


@unittest.skipIf(sys.platform == "win32", "the runtime supports macOS and Linux")
class ProjectHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.old = Path(temp.name)
        archive = subprocess.run(["git", "archive", "v6.17.0", "index.json", "plugins"],
                                 cwd=ROOT, capture_output=True)
        if archive.returncode:
            if os.environ.get("AGENTHELM_REQUIRE_TAGS") == "1":
                raise AssertionError(archive.stderr)
            raise unittest.SkipTest("requires the local v6.17.0 tag")
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as source:
            source.extractall(cls.old, filter="data")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / "progress"
        self.home = self.base / "home"
        self.home.mkdir()
        self.data = self.home / ".local/share/agenthelm"
        self.marker = self.project / "called"
        profile = self.project / ".agents/moe.sakanano.agent-pack/project.json"
        profile.parent.mkdir(parents=True)
        profile.write_text(json.dumps({"entry": {"items": {"command": ["./adapter"], "write": False}}}))
        adapter = self.project / "adapter"
        adapter.write_text("""#!/bin/sh
echo "$@" >> called
echo '{"items":[{"id":"A","status":"active"}]}'
""")
        adapter.chmod(0o700)
        self.launcher = self.project / "menu"
        shutil.copy(LAUNCHER, self.launcher)
        self.launcher.chmod(0o700)
        (self.base / "sitecustomize.py").write_text(GUARD)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "TMPDIR": str(self.base),
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(self.base), "NO_COLOR": "1",
                    "AGENTHELM_LANG": "en", "AGENTHELM_BIN": str(self.base / "agenthelm")}

    def layout(self, host=ROOT, project=None):
        root = Path(tempfile.mkdtemp(dir=self.base))
        for name, source in (("plugins/agent-pack", host), (PLUGIN, project)):
            if source:
                shutil.copytree(source / name, root / name, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        self.cli = [sys.executable, str(root / HOST)]
        shim = Path(self.env["AGENTHELM_BIN"])
        shim.write_text('#!/bin/sh\nexec ' + shlex.join(self.cli) + ' "$@"\n')
        shim.chmod(0o700)
        return root / PLUGIN / "runtime"

    def call(self, *args, launcher=False, terminal=False):
        command = [self.launcher, *args] if launcher else [*self.cli, *args]
        if terminal:
            master, slave = os.openpty()
            try:
                with subprocess.Popen(command, env=self.env, cwd=self.project, stdin=slave, stdout=slave,
                                      stderr=subprocess.PIPE, text=True) as child:
                    deadline = time.monotonic() + 15
                    os.write(master, b"q\n")
                    while child.poll() is None:
                        if time.monotonic() > deadline:
                            child.kill()
                            self.fail("project menu timed out")
                        if select.select([master], [], [], 0.1)[0]:
                            os.read(master, 8192)
                    _, err = child.communicate()
                    return subprocess.CompletedProcess(command, child.returncode, "", err)
            finally:
                os.close(master)
                os.close(slave)
        return subprocess.run(command, env=self.env, cwd=self.project, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=20)

    def blocked(self, result, command):
        self.assertEqual(result.returncode, 3, result)
        error = json.loads(result.stdout)
        self.assertEqual((error["ok"], error["exit_code"], error["command"]), (False, 3, command))
        self.assertEqual(error["error"]["code"], "runtime-incompatible")
        self.assertTrue(error["error"]["next"])
        self.assertNotIn("Traceback", result.stderr)

    def test_legacy_home_never_runs_an_adapter(self):
        self.layout(project=self.old)
        for args, options in [(("project",), {"terminal": True}), (("project", "--no-input"), {}),
                              (("project", "--output=json"), {}), (("--output", "json"), {"launcher": True})]:
            with self.subTest(args=args, options=options):
                before = self.marker.stat().st_size if self.marker.exists() else 0
                result = self.call(*args, **options)
                self.assertEqual(self.marker.stat().st_size if self.marker.exists() else 0, before, result)
                if "json" in " ".join(args):
                    self.blocked(result, "home")
                else:
                    self.assertEqual(result.returncode, 3, result)
                    self.assertIn("project-orchestrator", result.stderr)
                    self.assertIn("upgrade", result.stderr.lower())

    def test_no_legacy_asset_reads_actions_or_refresh(self):
        self.layout(project=self.old)
        (self.project / "private.md").write_text("private fixture")
        self.env["NO_PROJECT_READ"] = str(self.project)
        before = snapshot(self.home), snapshot(self.project)
        for args in (("find", "private"), ("find", "progress", "--open", "1"), ("open", "private.md"),
                     ("open", "private.md", "--copy"), ("open", "private.md", "--reveal"), ("refs", "private.md"),
                     ("recent",), ("p", "1"), ("graph", "view"), ("guide",), ("extensions",), ("health",),
                     ("fix", "--apply")):
            with self.subTest(args=args):
                self.blocked(self.call("project", *args, "--output", "json"), args[0])
        self.blocked(self.call("fix", "--output=json"), "fix")
        self.assertEqual((snapshot(self.home), snapshot(self.project)), before)

    def test_only_explicit_legacy_commands(self):
        self.layout(project=self.old)
        for prefix in [("--project", "progress"), ("--project=progress",), ("--proj", "progress"),
                       ("--demo-fault", "progress"), ("--no-input", "--project", "show")]:
            with self.subTest(prefix=prefix):
                self.blocked(self.call("project", *prefix, "--output=json"), "home")
        self.assertFalse(self.marker.exists())
        progress = self.call("--offline", "--output=json", "progress", "--all", launcher=True)
        self.assertEqual(progress.returncode, 0, progress)
        self.assertEqual(json.loads(progress.stdout)["data"]["items"][0]["id"], "A")
        self.assertEqual(self.marker.read_text().splitlines(), ["list --all --output json"])
        self.assertEqual(self.call("project", "show", "A").returncode, 0)
        self.assertEqual(self.call("project", "scenarios").returncode, 0)
        self.assertEqual(self.call("project", "--help").returncode, 0)

    def test_legacy_machine_help_and_invalid_progress_stay_parseable(self):
        self.layout(project=self.old)
        for args, expected in [(("--help",), 0), (("progress", "--help"), 0), (("progress", "--bad"), 2)]:
            with self.subTest(args=args):
                result = self.call("project", *args, "--output=json")
                self.assertEqual(result.returncode, expected, result)
                self.assertEqual(json.loads(result.stdout)["exit_code"], expected)
                self.assertFalse(self.marker.exists())

    def test_missing_unknown_and_mixed_files_fail_before_import(self):
        self.layout()
        self.blocked(self.call("project", "--output=json"), "home")
        runtime = self.layout(project=ROOT)
        (runtime / "dashboard_text.py").rename(runtime / "incomplete")
        self.blocked(self.call("project", "--output=json"), "home")
        (runtime / "incomplete").rename(runtime / "dashboard_text.py")
        shutil.copyfile(self.old / PLUGIN / "runtime/project_real.py", runtime / "project_real.py")
        self.blocked(self.call("project", "--no-input", "--output=json"), "home")
        (runtime / "project_cli.py").write_text("open('called', 'w').close()\ndef main(argv): return 0\n")
        for args in ((), ("progress",)):
            self.blocked(self.call("project", *args, "--output=json"), args[0] if args else "home")
        self.assertFalse(self.marker.exists())

    def test_static_home_for_both_hosts_and_fallback_to_compatible_layer(self):
        for host in (ROOT, self.old):
            self.layout(host, ROOT)
            self.check_static()
        self.layout(project=self.old)
        shutil.copytree(ROOT / PLUGIN, self.data / "current" / PLUGIN)
        self.check_static()

    def check_static(self):
        result = self.call("--output=json", launcher=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertFalse(self.marker.exists())
        home = json.loads(result.stdout)["data"]
        self.assertEqual((home["schema_version"], home["mode"]), (1, "static"))
        self.assertIs(home["items_pending"], True)
        self.assertIsNone(home["progress"]["visible"])

    def test_runtime_cannot_activate_an_unsafe_target(self):
        self.cli = [sys.executable, str(ROOT / HOST)]
        for action in ("install", "update"):
            for flag in ([], ["--use", "--apply"]):
                result = self.call("runtime", action, "--source", str(self.old), *flag, "--output=json")
                self.assertEqual(result.returncode, 2, result)
                self.assertIn("project-orchestrator", json.loads(result.stdout)["error"])
                self.assertFalse(self.data.exists())
        # A previous installation is still listed. Neither preview nor apply may select it.
        target = self.data / "runtimes/previous"
        shutil.copytree(self.old / PLUGIN, target / PLUGIN)
        (target / "runtime.json").write_text('{"version":"previous"}')
        (self.data / "current").symlink_to("runtimes/active")
        for flag in ([], ["--apply"]):
            result = self.call("runtime", "use", "previous", *flag, "--output=json")
            self.assertEqual(result.returncode, 2, result)
            self.assertEqual(os.readlink(self.data / "current"), "runtimes/active")

    def test_runtime_use_depends_on_the_executing_host_and_local_asset_state(self):
        def run(host, *args, rc=0):
            self.cli = [sys.executable, str(host / HOST)]
            result = self.call("runtime", *args, "--output=json")
            self.assertEqual(result.returncode, rc, result)
            return json.loads(result.stdout)

        # Give the current sources a fixture-only installation directory next to the official release.
        source = self.base / "suite"
        shutil.copytree(ROOT / "plugins", source / "plugins", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        index = json.loads((ROOT / "index.json").read_bytes())
        index["plugin"]["version"] = "fixture"
        (source / "index.json").write_text(json.dumps(index))
        legacy = run(self.old, "install", "--apply")["version"]
        self.assertEqual(legacy, "6.17.0")
        active = run(ROOT, "install", "--source", str(source), "--apply")["version"]
        current = self.data / "current"
        for name in (legacy, active):
            self.assertTrue((self.data / "runtimes" / name / "runtime.json").is_file())
        self.assertIn("warning", run(ROOT, "use", legacy))
        self.assertEqual(os.readlink(current), "runtimes/" + active)
        self.assertTrue(run(ROOT, "use", legacy, "--apply")["applied"])
        self.assertEqual(os.readlink(current), "runtimes/" + legacy)
        run(ROOT, "use", active, "--apply")
        run(ROOT, "use", legacy)
        assets = self.home / ".cache/agenthelm/assets"
        assets.mkdir(parents=True)
        (assets / "fixture").write_text("private")
        before = snapshot(assets)
        for flags in (("--apply",), ()):
            blocked = run(ROOT, "use", legacy, *flags, rc=2)
            self.assertIn("privacy", blocked["error"])
            self.assertEqual(os.readlink(current), "runtimes/" + active)
        self.assertNotIn("warning", run(self.old, "use", legacy))
        run(self.old, "use", legacy, "--apply")
        self.assertEqual(os.readlink(current), "runtimes/" + legacy)
        run(ROOT, "use", active)
        run(ROOT, "use", active, "--apply")
        self.assertEqual(run(ROOT, "status", "--offline")["current"]["version"], active)
        self.assertEqual(snapshot(assets), before)

    def test_receipts_created_after_preview_block_controlled_legacy_rollback(self):
        self.cli = [sys.executable, str(self.old / HOST)]
        installed = self.call("runtime", "install", "--apply", "--output=json")
        self.assertEqual(installed.returncode, 0, installed)
        version = json.loads(installed.stdout)["version"]
        (self.data / "current").rename(self.data / "previous")
        (self.data / "current").symlink_to("runtimes/active")
        self.cli = [sys.executable, str(ROOT / HOST)]
        command = ("runtime", "use", version, "--output=json")
        self.assertEqual(self.call(*command).returncode, 0)
        state = self.home / ".claude/agent-pack/state"
        state.mkdir(parents=True)
        (state / "legacy.json").write_text('{"schema_version":1}')
        before = snapshot(state)
        for args in (("--apply",), ()):
            blocked = self.call(*command, *args)
            self.assertEqual(blocked.returncode, 2, blocked)
            self.assertIn("receipts", json.loads(blocked.stdout)["error"])
            self.assertEqual(os.readlink(self.data / "current"), "runtimes/active")
            self.assertEqual(snapshot(state), before)

    def test_modern_project_cannot_hide_mixed_native_runtime(self):
        self.cli = [sys.executable, str(ROOT / HOST)]
        # Keep the current project provider and install an unregistered 6.17 native writer next to it.
        mixed = self.base / "mixed"
        shutil.copytree(self.old, mixed)
        shutil.copytree(ROOT / PLUGIN, mixed / PLUGIN, dirs_exist_ok=True)
        for args in ((), ("--apply",)):
            result = self.call("runtime", "install", "--source", str(mixed), "--output=json", *args)
            self.assertEqual(result.returncode, 2, result)
            self.assertIn("agent-pack", json.loads(result.stdout)["error"])
            self.assertFalse(self.data.exists())

    def test_explicit_legacy_rollback_checks_state_again_at_apply(self):
        self.cli = [sys.executable, str(self.old / HOST)]
        installed = self.call("runtime", "install", "--apply", "--output=json")
        self.assertEqual(installed.returncode, 0, installed)
        version = json.loads(installed.stdout)["version"]
        (self.data / "current").rename(self.data / "previous")
        self.cli = [sys.executable, str(ROOT / HOST)]
        cmd = ("runtime", "use", version, "--output=json")
        preview = self.call(*cmd)
        self.assertEqual(preview.returncode, 0, preview)
        self.assertIn("privacy", json.loads(preview.stdout)["warning"])
        for key in ("XDG_STATE_HOME", "XDG_CACHE_HOME"):
            with self.subTest(key=key):
                base = self.base / key
                self.env[key] = str(base)
                directory = base / "agenthelm/assets"
                directory.mkdir(parents=True)
                (directory / "fixture").write_text("untrusted")
                before = snapshot(base)
                for options in ((), ("--apply",)):
                    blocked = self.call(*cmd, *options)
                    self.assertEqual(blocked.returncode, 2, blocked)
                    self.assertIn("privacy", json.loads(blocked.stdout)["error"])
                    self.assertFalse((self.data / "current").is_symlink())
                self.assertEqual(snapshot(base), before)
                del self.env[key]
        self.env["XDG_CACHE_HOME"] = str(self.base / "isolated")
        default = self.home / ".cache/agenthelm"
        default.mkdir(parents=True)
        (default / "assets").symlink_to("missing")
        self.assertEqual(self.call(*cmd, "--apply").returncode, 2)
        self.assertFalse((self.data / "current").is_symlink())
        (default / "assets").rename(default / "fixture-link")
        switched = self.call(*cmd, "--apply")
        self.assertEqual(switched.returncode, 0, switched)
        self.assertIn("privacy", json.loads(switched.stdout)["warning"])
        self.assertEqual(os.readlink(self.data / "current"), "runtimes/" + version)

    def test_compatible_fallback_cannot_install_the_legacy_sibling(self):
        runtime = self.layout(project=self.old)
        release = runtime.parents[2]
        for name in ("agents-init", "opinion-manager"):
            shutil.copytree(ROOT / "plugins" / name, release / "plugins" / name)
        shutil.copyfile(ROOT / "index.json", release / "index.json")
        shutil.copytree(ROOT / PLUGIN, self.data / "current" / PLUGIN)
        self.check_static()
        # Explicit fix normally runs health before planning. No external executable is available.
        self.env["STUB_HEALTH"] = "1"
        (self.project / ".agents/moe.sakanano.agent-pack/project.json").write_text("{}")
        before = snapshot(self.home)
        for flag in ([], ["--apply"]):
            self.blocked(self.call("fix", "install-runtime", "--offline", *flag, "--output=json"), "fix")
        self.assertEqual(snapshot(self.home), before)
