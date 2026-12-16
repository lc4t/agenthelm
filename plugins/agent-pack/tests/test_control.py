"""A3 local-only integration. No client, login, project program or probe."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))
import agent_pack_control as control
import agent_pack_native_package as native
from test_inventory_observe import Fixture
from test_routes_check import MANAGER, rule

SECRET = "private-value-not-for-output"


class Control(Fixture):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": ""}))
        self.a, self.b, self.cn = self.projects = [self.root / p for p in ("A/app", "B/app", "项目")]
        for index, p in enumerate(self.projects):
            self.skill(p / ".claude/skills", "writer", SECRET)
            self.write(p / "OPINION.md", "## User-defined rules\n" + rule("writer"))
            self.write(p / ".mcp.json", {"mcpServers": {"docs": {
                "command": "missing-" + str(index), "env": {"API_TOKEN": SECRET}}}})
            self.write(p / ".cursor/mcp.json", {"mcpServers": {"docs": {"command": "other"}}})
        self.a_state = native.state_path(self.home, "app")
        self.write(self.a_state, {"schema_version": 1, "project_id": control.core.project_id(self.a),
                                  "package": "app", "mcps": {"docs": "old"}})
        self.config = self.home / ".claude.json"
        self.local = self.b / ".claude/settings.local.json"
        self.write(self.config, '{"projects":{' + json.dumps(str(self.a)) + ': { "key": "' + SECRET + '" },'
                   + json.dumps(str(self.b)) + ': {"disabledMcpServers": ["other"]}}, "extra": 42}\n')
        self.config.chmod(0o600)
        self.pid = control.core.project_id(self.b)
        self.snap = control.refresh(self.home, self.projects)

    def files(self):
        return {p: (p.read_bytes(), p.stat().st_mode) for p in self.root.rglob("*") if p.is_file()}

    def row(self, kind, pid=None, client="claude"):
        return next(r for r in self.snap[kind] if r["client"] == client and r["project_id"] == (pid or self.pid))

    def run_op(self, kind, action="disable", digest=None, **extra):
        options = dict(client="claude", ref=self.row(kind)["ref"], action=action, manager=MANAGER,
                       selected_project_id=self.pid, apply=digest is not None, expect_plan=digest)
        result = control.control(self.home, self.projects, **(options | extra))
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertNotIn(str(self.root), json.dumps(result))
        return result["applied"] if options["apply"] else result["plan"]

    def cli(self, *args, code=0, lang="en", text=False):
        argv = [sys.executable, "-B", RUNTIME / "agenthelm.py", "control", *args]
        for p in self.projects:
            argv += ["--project", p]
        if not text:
            argv += ["--output", "json"]
        p = subprocess.run(argv, env={"HOME": str(self.home), "PATH": "", "AGENTHELM_LANG": lang},
                           text=True, capture_output=True, timeout=15, cwd=self.root)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertFalse(p.stderr)
        for hidden in (SECRET, str(self.root), "missing-1"):
            self.assertNotIn(hidden, p.stdout)
        return p.stdout if text else json.loads(p.stdout)

    def test_process_restart_restore_two_homonyms_and_static_evidence(self):
        plugin = self.home / ".claude/agent-pack/plugins/other"
        self.write(plugin / "plugin.json", {"name": "other"})
        self.skill(plugin / "skills", "writer")
        before = self.files()
        snap = self.cli("refresh")
        self.assertEqual(len({p["project_id"] for p in snap["projects"]}), 3)
        alias = next(r for r in snap["skills"] if r["source_kind"] == "plugin" and r["name"] == "writer")
        self.assertEqual(self.run_op("skills", ref=alias["ref"])["reason"], "unsupported-source-or-scope")
        for kind in ("skills", "mcps"):
            row = self.row(kind)
            args = ["--selected-project-id", self.pid, "--client", "claude", "--ref", row["ref"]]
            pre = self.cli("disable", *args)["plan"]
            self.assertEqual(pre["status"], "ready", pre)
            self.assertEqual(before, self.files())
            if kind == "skills":
                self.assertEqual(pre["routes"]["impacts"][0]["project_id"], self.pid)
                self.assertIn("cursor", pre["aliases"][0]["clients"])
            apply = ["disable", *args, "--apply", "--expect-plan", pre["plan_digest"]]
            applied = self.cli(*apply)["applied"]
            self.assertEqual(applied["status"], "applied", applied)
            facts = {f["kind"]: f for f in applied["readback"]["readiness"]}
            self.assertEqual((facts["enabled"]["state"], facts["enabled"]["evidence"]), ("no", "setting"))
            for k in ("loaded", "authorized", "connected", "tools", "approved"):
                self.assertEqual(facts[k]["state"], "unknown")
            self.assertEqual(self.cli(*apply, code=1)["applied"]["status"], "refused")
            for path, value in before.items():
                if path != self.config:
                    self.assertEqual(value, self.files()[path])
            for path in (self.home / ".agent-pack").rglob("*.json"):
                self.assertNotIn(SECRET, path.read_text())
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            if kind == "skills":
                self.assertEqual(json.loads(self.local.read_text()), {"skillOverrides": {"writer": "off"}})
                # C1 can still find the independent plugin source. Only the native row was disabled.
                self.assertEqual(self.run_op(kind, "restore")["routes"]["impacts"][0]["status"], "found")
                current = self.cli("refresh")
                self.assertEqual(control.static.resolve_ref(current, alias["ref"])["status"]["enabled"]["state"],
                                 "unknown")
            else:
                self.assertIn('{ "key": "' + SECRET + '" }', self.config.read_text())
                self.assertEqual(json.loads(self.config.read_text())["projects"][str(self.b)]["disabledMcpServers"],
                                 ["docs", "other"])
            restore = self.cli("restore", *args)["plan"]
            self.assertEqual(self.cli("restore", *args, "--apply", "--expect-plan", restore["plan_digest"])
                             ["applied"]["status"], "applied")
            self.assertEqual(self.files(), before)

    def test_prior_override_chinese_project_and_explicit_confirmation(self):
        self.b = self.cn
        self.pid = control.core.project_id(self.cn)
        local = self.cn / ".claude/settings.local.json"
        self.write(local, ' { "skillOverrides" : { "writer": "name-only" }, "other": 2 }\n')
        local.chmod(0o640)
        before = self.files()
        for action in ("disable", "enable"):
            pre = self.run_op("skills", action)
            self.assertEqual(self.run_op("skills", action, "")["status"], "refused")
            self.assertEqual(self.run_op("skills", action, pre["plan_digest"])["status"], "applied")
            self.assertEqual(local.stat().st_mode & 0o777, 0o640)
        self.assertEqual(before, self.files())

    def test_scope_collisions_unknown_and_malformed_settings(self):
        self.assertEqual(self.run_op("skills", selected_project_id=control.core.project_id(self.a))["status"], "blocked")
        self.assertEqual(self.run_op("skills", manager=None)["reason"], "unknown-routes")
        self.assertEqual(self.run_op("mcps", ref=self.row("mcps", client="cursor")["ref"],
                                     client="cursor")["reason"], "client-read-only")
        self.skill(self.home / ".claude/skills", "writer")
        self.assertEqual(self.run_op("skills")["reason"], "name-collision")
        inherited = next(r for r in control.refresh(self.home, self.projects)["skills"] if r["project_id"] is None)
        self.assertEqual(self.run_op("skills", ref=inherited["ref"])["reason"], "unsupported-source-or-scope")
        self.write(self.config, {"mcpServers": {"docs": {"command": "other"}}})
        self.assertEqual(self.run_op("mcps")["reason"], "name-collision")
        for corrupt in ('{"projects":{},"projects":{}}', '[]', '{', '{"projects":null}'):
            self.write(self.config, corrupt)
            before = self.files()
            self.assertEqual(self.run_op("mcps")["status"], "blocked")
            self.assertEqual(self.files(), before)

    def test_route_setting_permissions_and_link_drift(self):
        pre = self.run_op("skills")
        self.write(self.b / "OPINION.md", "## User-defined rules\n")
        self.assertEqual(self.run_op("skills", digest=pre["plan_digest"])["status"], "refused")
        for _ in range(2):
            pre = self.run_op("mcps")
            self.config.write_text(self.config.read_text() + " ")
            before = self.files()
            self.assertEqual(self.run_op("mcps", digest=pre["plan_digest"])["status"], "refused")
            self.assertEqual(self.files(), before)
        self.config.chmod(0o400)
        self.assertEqual(self.run_op("mcps")["status"], "blocked")
        self.config.chmod(0o600)
        os.link(self.b / ".mcp.json", self.root / "hard")
        self.assertEqual(self.run_op("mcps")["status"], "blocked")
        self.local.symlink_to(self.config)
        self.assertEqual(self.run_op("skills")["status"], "blocked")

    def test_mid_write_drift_and_failure_do_not_overwrite_foreign_bytes(self):
        pre = self.run_op("mcps")
        real = native._restore_bytes

        def drift(path, raw, mode):
            if path == self.config:
                path.write_text('{"external":true}')
            return real(path, raw, mode)

        with mock.patch.object(native, "_restore_bytes", drift):
            result = self.run_op("mcps", digest=pre["plan_digest"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["unrestored"], ["setting"])
        self.assertEqual(result["restored"], ["receipt"])
        self.assertEqual(self.config.read_text(), '{"external":true}')

    def test_plugin_mcp_collision_and_shared_local_settings(self):
        plugin = self.home / ".claude/agent-pack/plugins/test"
        self.write(plugin / "plugin.json", {"name": "test"})
        self.write(plugin / "mcp.json", {"mcpServers": {"docs": {"command": "plugin"}}})
        self.assertEqual(self.run_op("mcps")["reason"], "name-collision")
        self.write(self.local, {})
        (self.a / ".claude/settings.local.json").symlink_to(self.local)
        self.assertEqual(self.run_op("skills")["reason"], "shared-setting")

    def test_no_profile_or_preexisting_user_file_and_manual_edit(self):
        self.config.unlink()
        before = self.files()
        for action in ("disable", "restore"):
            plan = self.run_op("mcps", action)
            self.assertEqual(self.run_op("mcps", action, plan["plan_digest"])["status"], "applied")
        self.assertEqual(before, self.files())
        plan = self.run_op("skills")
        self.run_op("skills", digest=plan["plan_digest"])
        self.assertEqual(self.run_op("skills", "restore")["routes"]["impacts"][0]["status"], "disabled")
        self.write(self.local, {"skillOverrides": {"writer": "user-invocable-only"}})
        self.assertEqual(self.run_op("skills", "restore")["status"], "blocked")

    def test_refresh_after_client_reformat_preserves_unrelated_edits(self):
        for kind, path in (("mcps", self.config), ("skills", self.local)):
            plan = self.run_op(kind)
            self.assertEqual(self.run_op(kind, digest=plan["plan_digest"])["status"], "applied")
            stale = self.run_op(kind, "restore")
            data = json.loads(path.read_bytes())
            data["unrelated"] = [SECRET, 42]
            if kind == "skills":
                data["skillOverrides"]["third"] = "name-only"
            else:
                data["projects"][str(self.b)]["disabledMcpServers"].append("third")
            path.write_text(json.dumps(data, indent=4, sort_keys=True))
            before = self.files()
            self.assertEqual(self.run_op(kind, "restore", stale["plan_digest"])["status"], "refused")
            self.assertEqual(before, self.files())
            plan = self.run_op(kind, "restore")
            self.assertEqual(self.run_op(kind, "restore", plan["plan_digest"])["status"], "applied")
            if kind == "skills":
                del data["skillOverrides"]["writer"]
            else:
                data["projects"][str(self.b)]["disabledMcpServers"].remove("docs")
            self.assertEqual(json.loads(path.read_bytes()), data)

    def test_bilingual_preview(self):
        args = ("disable", "--client", "claude", "--selected-project-id", self.pid, "--ref", self.row("mcps")["ref"])
        self.assertNotRegex(self.cli(*args, text=True), "[一-鿿]")
        self.assertIn("仅修改项目开关", self.cli(*args, lang="zh", text=True))
