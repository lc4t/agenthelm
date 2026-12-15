"""The executing host must not hand existing claims to an incompatible writer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_project_host_compat as bridge
from test_scope_declaration import MCP, SKILL, declare, make_project, write_json
from test_sync_preview_parity import snapshot
import agenthelm
import agenthelm_runtime as runtime


class NativeRollbackTests(unittest.TestCase):
    adjacent_test = Path("plugins/agents-init/skills/agents-init/scripts/test_init_project.py")
    setUpClass = classmethod(bridge.ProjectHostTests.setUpClass.__func__)
    setUp = bridge.ProjectHostTests.setUp
    call = bridge.ProjectHostTests.call

    def run_at(self, host, *args, rc=0):
        self.cli = [sys.executable, str(host / bridge.HOST)]
        proc = self.call(*args, "--output=json")
        self.assertEqual(proc.returncode, rc, proc)
        return json.loads(proc.stdout)

    def install_pair(self):
        self.legacy = self.run_at(self.old, "runtime", "install", "--apply")["version"]
        self.assertEqual(self.legacy, "6.17.0")
        self.source = self.base / "suite"
        shutil.copytree(bridge.ROOT / "plugins", self.source / "plugins", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        index = json.loads((bridge.ROOT / "index.json").read_bytes())
        index["plugin"]["version"] = "fixture"
        write_json(self.source / "index.json", index)
        self.run_at(bridge.ROOT, "runtime", "install", "--source", str(self.source), "--apply")
        self.link = self.data / "current"
        self.active = self.data / "runtimes/fixture"
        self.older = self.data / "runtimes" / self.legacy
        self.state = self.home / ".claude/agent-pack/state"
        self.assertEqual(self.link.resolve(), self.active)

    def use(self, *args, rc=0, version=None):
        return self.run_at(self.active, "runtime", "use", version or self.legacy, *args, rc=rc)

    def denied(self):
        link = (os.readlink(self.link), self.link.lstat().st_ino)
        for flags in (("--apply",), ()):
            result = self.use(*flags, rc=2)
            self.assertIn("receipts", result["error"])
            self.assertEqual((os.readlink(self.link), self.link.lstat().st_ino), link)

    def test_legacy_installation_still_covers_tests_beside_scripts(self):
        self.install_pair()
        script = self.adjacent_test
        self.assertFalse((self.active / script).exists())
        self.assertTrue(self.use()["warning"])
        before = snapshot(self.home)
        receipt = self.older / "runtime.json"
        for path in (self.older / script, self.older / script.with_name("init_project.py"), receipt):
            with self.subTest(path=path):
                original = path.read_bytes()
                if path == receipt:
                    write_json(path, {**json.loads(original), "digest": "0" * 64})
                else:
                    path.write_bytes(original + b"\n# changed\n")
                changed = snapshot(self.home)
                for flags in ((), ("--apply",)):
                    self.use(*flags, rc=2)
                self.assertEqual(snapshot(self.home), changed)
                path.write_bytes(original)
        self.assertEqual(snapshot(self.home), before)
        self.assertTrue(self.use("--apply")["applied"])

    def test_old_installer_writing_new_source_keeps_its_full_digest(self):
        # The released installer also copies adjacent tests when it installs a newer release.
        source = self.base / "source"
        shutil.copytree(bridge.ROOT / "plugins", source / "plugins", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        write_json(source / "index.json", {"plugin": {"version": "fixture"}})
        args = ("--source", str(source))
        self.run_at(self.old, "runtime", "update", *args, "--apply")
        installed = self.data / "runtimes/fixture"
        script = self.adjacent_test
        self.assertTrue((installed / script).is_file())
        receipt = installed / "runtime.json"
        digest = json.loads(receipt.read_bytes())["digest"]
        before = snapshot(self.home)
        for op in ("install", "update"):
            for flags in ((), ("--apply",)):
                plan = self.run_at(bridge.ROOT, "runtime", op, *args, *flags)["plan"]
                self.assertEqual((plan["digest"], plan["writes"]), (digest, []))
        self.assertEqual(snapshot(self.home), before)
        for root in (source, installed):
            path = root / script
            original = path.read_bytes()
            path.write_bytes(original + b"\n# changed\n")
            changed = snapshot(self.home)
            for flags in ((), ("--apply",)):
                self.run_at(bridge.ROOT, "runtime", "install", *args, *flags, rc=2)
            self.assertEqual(snapshot(self.home), changed)
            path.write_bytes(original)
        (source / script).unlink()
        self.run_at(bridge.ROOT, "runtime", "install", *args, "--apply", rc=2)
        self.assertEqual(snapshot(self.home), before)
        receipt.write_text("{")
        damaged = snapshot(self.home)
        self.run_at(bridge.ROOT, "runtime", "install", *args, "--apply", rc=2)
        self.assertEqual(snapshot(self.home), damaged)

    def test_source_filter_cannot_hide_a_link_or_an_installed_extra_file(self):
        self.install_pair()
        script = self.adjacent_test
        target = self.active / script
        source = self.source / script
        self.env["NO_PROJECT_READ"] = str(source)
        args = ("runtime", "install", "--source", str(self.source))
        self.assertFalse(self.run_at(bridge.ROOT, *args)["plan"]["writes"])
        outside = self.base / "outside"
        source.rename(outside)
        source.symlink_to(outside)
        before = snapshot(self.home)
        self.run_at(bridge.ROOT, *args, "--apply", rc=2)
        self.assertEqual(snapshot(self.home), before)
        source.unlink()
        outside.rename(source)
        target.write_text("# unexpected")
        before = snapshot(self.home)
        self.run_at(bridge.ROOT, *args, "--apply", rc=2)
        self.use("--apply", version="fixture", rc=2)
        self.assertEqual(snapshot(self.home), before)

    def test_no_claim_needs_no_extra_permission_or_client_reads(self):
        self.install_pair()
        self.state.mkdir(parents=True)
        self.env["NO_PROJECT_READ"] = str(self.home / ".claude.json")
        (self.home / ".claude.json").write_text('{"mcpServers":{"personal":{}}}')
        self.assertIn("receipts", self.use()["warning"])
        (self.state / "notes.txt").write_text("unrelated")
        (self.state / "old.json.bak").write_text("backup")
        self.assertTrue(self.use("--apply")["applied"])
        self.assertEqual(self.link.resolve(), self.older)

    def test_old_switcher_in_current_host_is_never_dispatched(self):
        self.install_pair()
        project = make_project(self.base / "switch", "switch")
        declare(project, mcp_scope={MCP: "project"})
        self.sync(project, "local", old=True)
        self.env["STUB_HEALTH"] = "1"
        path = bridge.HOST.parent / "agenthelm_runtime.py"
        shutil.copyfile(self.older / path, self.active / path)
        commands = [("use", self.legacy), ("install", "--source", str(self.old), "--use"),
                    ("update", "--source", str(self.old), "--use")]
        before = snapshot(self.home)
        current = self.link.lstat().st_ino
        for flags in ((), ("--apply",)):
            for args in commands:
                result = self.run_at(self.active, "runtime", *args, *flags, rc=2)
                self.assertIn("agent-pack.runtime-use", result["error"])
                self.assertTrue(result["next"])
            for action in ("install-runtime", "update-runtime"):
                result = self.run_at(self.active, "project", "--project", str(project), "fix", action, "--offline", *flags, rc=3)
                self.assertEqual(result["error"]["code"], "runtime-incompatible")
                self.assertTrue(result["error"]["next"])
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.link.lstat().st_ino, current)
        # A nominal generation on old code still lacks the required switch entry points.
        with (self.active / path).open("a") as out:
            out.write('\nINTERFACE_PROVIDES = (("agent-pack.runtime-use", 2),)\nraise SystemExit(90)\n')
        self.use("--apply", rc=2)
        self.run_at(self.active, "project", "--project", str(project), "scenarios")
        self.assertEqual(self.link.lstat().st_ino, current)

    def test_loaded_switcher_and_caller_are_checked_again_after_planning(self):
        self.install_pair()
        with patch.object(sys, "path", [str(bridge.ROOT / bridge.PLUGIN / "runtime"), *sys.path]):
            import project_maintain
        provider = SimpleNamespace(host=agenthelm, offline=True)
        env = agenthelm.Env(self.home, self.env)
        before = snapshot(self.base)
        with patch.object(agenthelm, "current_env", return_value=env), patch.object(runtime, "bundled_root", return_value=self.source):
            step = project_maintain._plan_runtime(provider, env, "install-runtime")
            self.assertFalse(step["blocked"])
            for module, key, value in ((runtime, "__file__", str(self.base / "another.py")),
                                       (runtime.__spec__, "origin", str(self.base / "other.py")),
                                       (runtime, "INTERFACE_PROVIDES", (("agent-pack.runtime-use", 1),)),
                                       (runtime, "_preflight", self.use),
                                       (agenthelm, "INTERFACE_REQUIRES", ())):
                with self.subTest(key=key), patch.object(module, key, value):
                    with self.assertRaises(runtime.RuntimeInstallError):
                        project_maintain._apply_step(provider, step, {})
                    with self.assertRaises(runtime.RuntimeInstallError):
                        agenthelm.checked_runtime()
        self.assertEqual(snapshot(self.base), before)

    def test_broken_inaccessible_or_linked_receipts_are_not_absence(self):
        self.install_pair()
        self.state.mkdir(parents=True)
        receipt = self.state / "a.json"
        self.env["NO_PROJECT_READ"] = str(receipt)
        receipt.write_text("truncated")
        self.denied()
        receipt.rename(self.base / "damaged")
        receipt.symlink_to(self.base / "missing")
        self.denied()
        receipt.rename(self.base / "broken")
        self.state.chmod(0)
        try:
            self.denied()
        finally:
            self.state.chmod(0o700)
        self.state.rename(self.base / "empty")
        self.state.symlink_to(self.base / "empty")
        self.denied()

    def sync(self, project, store, *, old=False, replace=False):
        source = self.older if old else self.active
        args = [sys.executable, source / bridge.HOST.parent / "agent_pack_config.py",
                "--output", "json", "sync", "--project", project, "--client", "claude",
                "--scope", "project", "--only", "mcp", "--project-store", store]

        def run(*flags):
            proc = subprocess.run([*args, *flags], cwd=self.base, env=self.env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc)
            return json.loads(proc.stdout)

        if replace:
            # Seed the nested claim by explicitly confirming the fixture's conflict.
            args.append("--replace-mcp")
            before = snapshot(self.base)
            digest = run()["plan_digest"]
            self.assertEqual(snapshot(self.base), before)
            self.assertRegex(digest, "^[a-f0-9]{64}$")
            args.extend(["--expect-plan", digest])
        self.assertTrue(run("--apply")["applied"])

    def personal_twin(self, *, nested=False):
        self.install_pair()
        self.use()
        a, b = [make_project(self.base / name / "same", "same") for name in ("a", "b")]
        for root in (a, b):
            declare(root, mcp_scope={MCP: "project"}, skill_scope={SKILL: "project"})
        self.sync(a, "local", old=True)
        if nested:
            write_json(a / ".agents/mcp.json", {"mcpServers": {MCP: {"type": "stdio", "command": "second"}}})
            self.sync(a, "local", replace=True)
        config = self.home / ".claude.json"
        entries = json.loads(config.read_bytes())
        entries["projects"][str(b)] = {"mcpServers": {MCP: {"type": "stdio", "command": "personal"}}}
        write_json(config, entries)
        write_json(b / ".agents/mcp.json", {"mcpServers": {}})
        receipt = self.state / "same.json"
        if nested:
            self.assertTrue(json.loads(receipt.read_bytes())["project_receipts"])
        else:
            self.assertTrue({"installation", "project_receipts", "project_id"}.isdisjoint(json.loads(receipt.read_bytes())))
        args = ("relocate", "mcp:" + MCP + "@claude:local", "--to", "claude:project",
                "--project", str(b), "--confirm-project-content")
        self.assertFalse(self.run_at(self.active, *args)["plan"]["source"]["managed"])
        return args, receipt

    def test_pure_legacy_claim_cannot_authorize_retiring_a_personal_twin(self):
        args, receipt = self.personal_twin()
        before = snapshot(self.base)
        self.env["NO_PROJECT_READ"] = str(receipt)
        self.denied()
        self.assertEqual(snapshot(self.base), before)
        # The very same released executable, run independently, still treats B as managed.
        del self.env["NO_PROJECT_READ"]
        old = self.run_at(self.older, *args)["plan"]
        self.assertTrue(old["source"]["managed"] and old["retire_source"])
        self.assertEqual(snapshot(self.base), before)

    def test_mixed_movers_cannot_retire_the_personal_twin(self):
        self.check_mixed_movers(nested=False)

    def test_mixed_movers_cannot_rewrite_the_nested_receipt(self):
        self.check_mixed_movers(nested=True)

    def check_mixed_movers(self, nested):
        args, receipt = self.personal_twin(nested=nested)
        b = Path(args[args.index("--project") + 1])
        config = self.home / ".claude.json"
        write_json(config, {**json.loads(config.read_bytes()), "mcpServers": {MCP: {"type": "stdio", "command": "personal"}}})
        listing = ("dedupe", "--list", "--project", str(b))
        group = next(g["id"] for g in self.run_at(self.active, *listing)["groups"] if g["kind"] == "mcp")
        dedupe = ("dedupe", group, "--keep", "mcp:" + MCP + "@claude:user", "--retire-others",
                  "--project", str(b))
        files = ("agent_pack_mcp_move.py", "agent_pack_native_package.py")
        directory = self.source / bridge.HOST.parent
        for replaced in (files, files[:1], files[1:]):
            for name in files:
                shutil.copyfile((self.old if name in replaced else self.active) / bridge.HOST.parent / name,
                                directory / name)
            before = snapshot(self.base)
            self.assertTrue(self.run_at(self.source, *listing)["groups"])
            for command in (args, dedupe):
                plan = self.run_at(self.source, *command, rc=1)["plan"]
                self.assertEqual(plan["status"], "blocked")
                self.assertIn("native-incompatible", [item["code"] for item in plan["blocked"]])
                self.assertFalse(plan["next"]["apply"] or plan.get("retire") or plan.get("retire_source"))
                result = self.run_at(self.source, *command, "--apply", "--expect-plan", plan["plan_digest"], rc=1)
                self.assertFalse(result["applied"]["written"])
            self.assertEqual(snapshot(self.base), before)
        # Also intercept attempts to load unverified writers or read any receipt.
        self.env["NO_PROJECT_READ"] = str(receipt)
        for name in files:
            with (directory / name).open("a") as f:
                f.write("\nraise SystemExit(90)\n")
        self.run_at(self.source, *args, rc=1)

    def test_dual_stores_allow_a_compatible_target(self):
        self.check_new_claim("dual")

    def test_nested_receipts_allow_a_compatible_target(self):
        self.check_new_claim("nested")

    def check_new_claim(self, kind):
        self.install_pair()
        project = make_project(self.base / kind, kind)
        declare(project, mcp_scope={MCP: "project"})
        self.sync(project, "local", old=kind == "nested")
        if kind == "nested":
            write_json(project / ".agents/mcp.json", {"mcpServers": {MCP: {"type": "stdio", "command": "changed"}}})
            self.sync(project, "local", replace=True)
        else:
            self.sync(project, "file")
        state = json.loads((self.state / (kind + ".json")).read_bytes())
        if kind == "nested":
            self.assertTrue(state["project_receipts"])
        else:
            self.assertEqual(set(state["scopes"]["project_entries"]), {"project:file", "project:local"})
        before = snapshot(self.state)
        self.denied()
        self.assertTrue(self.use("--apply", version="fixture")["applied"])
        self.assertEqual(snapshot(self.state), before)

    def older_writer(self):
        directory = self.source / bridge.HOST.parent
        for path in directory.glob("agent_pack_*.py"):
            text = path.read_text(encoding="utf-8")
            text = text.replace('"agent-pack.native-state", 2)', '"agent-pack.native-state", 1)')
            for purpose in ("read", "write"):
                text = text.replace(f'"agent-pack.native-state", "{purpose}", 2, 2)',
                                    f'"agent-pack.native-state", "{purpose}", 1, 1)')
            path.write_text(text, encoding="utf-8")
        import agent_pack_interfaces as contracts
        providers, requirements = contracts.inspect_plugin(directory.parent)
        self.assertEqual(providers[contracts.STATE], 1)
        self.assertFalse(contracts.range_problems(providers, requirements))
        index = json.loads((self.source / "index.json").read_bytes())
        index["plugin"]["version"] = "other"
        write_json(self.source / "index.json", index)

    def test_internally_consistent_older_writer_cannot_take_over(self):
        self.install_pair()
        self.use()
        self.state.mkdir(parents=True)
        (self.state / "example.json").write_text('{"schema_version":1}')
        self.older_writer()
        for op in ("install", "update"):
            for extra in ((), ("--use", "--apply")):
                result = self.run_at(self.active, "runtime", op, "--source", str(self.source), *extra, rc=2)
                self.assertIn("receipts", result["error"])
                self.assertEqual(self.link.resolve(), self.active)
                self.assertFalse((self.data / "runtimes/other").exists())

    def test_staged_target_and_maintenance_recheck_scoped_receipts(self):
        with patch.object(sys, "path", [str(bridge.ROOT / bridge.PLUGIN / "runtime"), *sys.path]):
            import project_maintain
        self.install_pair()
        self.older_writer()
        env = agenthelm.Env(self.home, self.env)
        runtime.apply(env, runtime.plan(env, self.source, "fixture"), self.source)
        self.use("--apply", version="fixture")
        self.use(version="other")
        planned = runtime.plan(env, self.source, "fixture")
        self.assertTrue(planned["switch"] and not planned["install"])
        self.state.mkdir(parents=True)
        (self.state / ("a.p-" + "b" * 32 + ".json")).write_text('{"schema_version":1}')
        self.env.update(CLAUDE_CONFIG_DIR=str(self.base / "other"), CODEX_HOME=str(self.base / "another"),
                        XDG_STATE_HOME=str(self.base / "custom"))
        before = snapshot(self.base)
        provider = SimpleNamespace(host=agenthelm, offline=True)
        step = project_maintain._step("install-runtime", "fixture", writes=planned["writes"],
                                     payload={"from_release": False, "plan": planned})
        with patch.object(agenthelm, "current_env", return_value=env):
            with self.assertRaises(runtime.RuntimeInstallError):
                project_maintain._apply_step(provider, step, {})
        for flags in ((), ("--apply",)):
            self.use(*flags, version="other", rc=2)
        for op in ("install", "update"):
            self.run_at(self.active, "runtime", op, "--source", str(self.source), "--use", "--apply", rc=2)
        self.assertEqual(self.link.resolve(), self.active)
        self.assertEqual(snapshot(self.base), before)

    def test_target_drift_and_missing_writer_are_caught_at_switch_without_import(self):
        self.install_pair()
        self.state.mkdir(parents=True)
        (self.state / "a.json").write_text("invalid")
        self.use(version="fixture")
        move = self.active / bridge.HOST.parent / "agent_pack_mcp_move.py"
        marker = self.base / "unexpected-import"
        code = move.read_text().replace('"agent-pack.native-state", "write"', '"agent-pack.native-state", "read"')
        move.write_text(code + f'\nopen({str(marker)!r}, "w").close()\n')
        before = self.link.lstat().st_ino
        self.use("--apply", version="fixture", rc=2)
        manifest = self.active / "runtime.json"
        write_json(manifest, {**json.loads(manifest.read_bytes()), "digest": runtime.describe(self.active)["digest"]})
        env = agenthelm.Env(self.home, self.env)
        with self.assertRaisesRegex(runtime.RuntimeInstallError, "agent-pack"):
            runtime._switch(env, self.active, explicit=True)
        self.assertEqual(self.link.lstat().st_ino, before)
        self.assertFalse(marker.exists())

    def test_link_substitution_after_preview_does_not_read_the_redirected_manifest(self):
        self.install_pair()
        self.use()
        other = self.base / "redirected"
        self.older.rename(other)
        self.older.symlink_to(other)
        self.env["NO_PROJECT_READ"] = str(self.older)
        before = self.link.lstat().st_ino
        self.use("--apply", rc=2)
        self.assertEqual(self.link.lstat().st_ino, before)
        self.assertEqual(self.link.resolve(), self.active)

    def test_metadata_and_intermediate_links_are_refused_before_open(self):
        self.install_pair()
        # The command must reject before even attempting an open on either name.
        with (self.base / "sitecustomize.py").open("a") as f:
            f.write("""
def forbid(event, args):
    outside = os.environ.get("OUTSIDE")
    if outside and event == "open" and not isinstance(args[0], int):
        if os.path.abspath(args[0]).startswith(outside):
            os._exit(93)
sys.addaudithook(forbid)
""")
        installed = ("runtime", "use", "fixture")
        source = ("runtime", "install", "--source", str(self.source))
        before = self.link.lstat().st_ino
        for root, command in ((self.active, installed), (self.source, source)):
            self.run_at(bridge.ROOT, *command)
            for relative in ("plugins/agent-pack/plugin.json", "plugins/project-orchestrator/plugin.json",
                             "plugins/agent-pack/runtime/agent_pack_native_package.py",
                             "plugins/project-orchestrator/runtime", "plugins/agent-pack", "plugins", "index.json",
                             *(("runtime.json", "bin") if root == self.active else ())):
                with self.subTest(root=root.name, path=relative):
                    path = root / relative
                    outside = self.base / "outside"
                    path.rename(outside)
                    path.symlink_to(outside)
                    self.env.update(NO_PROJECT_READ=str(path), OUTSIDE=str(outside))
                    try:
                        for flags in ((), ("--apply",)):
                            result = self.run_at(bridge.ROOT, *command, *flags, rc=2)
                            self.assertFalse(result["ok"])
                            self.assertTrue(result["error"])
                            self.assertEqual(self.link.lstat().st_ino, before)
                            self.assertTrue(path.is_symlink())
                    finally:
                        del self.env["NO_PROJECT_READ"], self.env["OUTSIDE"]
                        path.unlink()
                        outside.rename(path)
            self.assertTrue(self.run_at(bridge.ROOT, *command)["ok"])
        self.assertTrue(self.use("--apply", version="fixture")["applied"])
