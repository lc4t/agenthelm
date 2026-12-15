"""Ownership, reverse upgrade and stale write tests for native sync, all in disposable homes."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_scope_declaration import SKILL, MCP, ScopeBase, core, declare, make_project, write_json
from test_sync_preview_parity import snapshot
import agent_pack_native_package as native


class Ownership(ScopeBase):
    def sync(self, **kwargs):
        return native.sync_project(self.project, home=self.home, recovery_root=self.recovery, apply=True, **kwargs)

    def blocked(self, **kwargs):
        before = snapshot(self.root)
        with self.assertRaises(core.AgentPackError):
            self.sync(**kwargs)
        self.assertEqual(snapshot(self.root), before)

    def test_missing_state_blocks_even_confirmed_same_name_takeover(self):
        self.sync()
        native.state_path(self.home, "proj-a").unlink()
        self.project = make_project(self.root / "B/proj-a", "proj-a")
        (self.project / ".agents/skills" / SKILL / "SKILL.md").write_text(
            "---\nname: sample-skill\ndescription: different\n---\n")
        self.blocked()
        self.blocked(replace=True)
        self.assertEqual(native.drift(self.project, self.home)["ownership_conflict"], "missing-state")

    def test_chinese_fallback_and_orphaned_link(self):
        self.project = make_project(self.root / "甲", "first")
        self.sync()
        name = "project-capabilities"
        self.project = make_project(self.root / "乙", "second")
        self.assertEqual(native.drift(self.project, self.home)["ownership_conflict"], "project-mismatch")
        native.state_path(self.home, name).unlink()
        native.record_path(self.home, name).unlink()
        shutil.rmtree(native.package_root(self.home, name))
        self.blocked(replace=True)

    def test_package_drift_cannot_be_blessed_by_partial_sync(self):
        self.sync()
        extra = native.package_root(self.home, "proj-a") / "extra"
        extra.write_text("private")
        self.blocked(only=["mcp"])
        self.blocked(replace=True)

    def test_legacy_state_from_old_runtime_is_diagnosed_before_sync(self):
        # The release runtime is byte-identical to the pre-6.18 dev baseline.
        archive = subprocess.check_output(["git", "archive", "v6.17.0", "plugins/agent-pack/runtime"],
                                          cwd=Path(__file__).resolve().parents[3])
        subprocess.run(["tar", "-x", "-C", str(self.root)], input=archive, check=True)
        script = self.root / "plugins/agent-pack/runtime/agent_pack_config.py"
        subprocess.run([sys.executable, str(script), "--output", "json", "sync", "--project", str(self.project),
                        "--client", "claude", "--home", str(self.home), "--apply"],
                       env=dict(os.environ, HOME=str(self.home)), check=True, capture_output=True)
        self.assertNotIn("project_id", self.state())
        self.blocked(replace=True)
        report = core.client_drift(self.project, "claude", self.home)
        self.assertFalse(report["in_sync"], report)
        self.assertEqual(report["ownership_conflict"], "legacy-state")
        self.assertFalse(core.doctor(self.project, ["claude"], self.home)["ok"])

    def test_replaced_project_link_blocks_update_and_retirement(self):
        declare(self.project, skill_scope={SKILL: "project"})
        self.sync()
        path = self.project / ".claude/skills" / SKILL
        path.unlink()
        path.mkdir()
        (path / "mine").write_text("manual")
        self.blocked()
        self.blocked(replace_mcp=True)
        self.blocked(replace_skills=True)
        result = self.sync(replace_skills=True, expect_plan=self.review_replacement("--replace-skills"))
        backup = Path(result["recovery"]) / "replaced-project-skills" / SKILL
        self.assertEqual((backup / "mine").read_text(), "manual")
        path.unlink()
        backup.rename(path)
        shutil.rmtree(self.project / ".agents/skills" / SKILL)
        self.blocked()

    def test_changed_user_link_cannot_be_retired(self):
        self.sync()
        path = self.home / ".claude/skills" / SKILL
        path.unlink()
        path.symlink_to(self.project)
        shutil.rmtree(self.project / ".agents/skills" / SKILL)
        self.blocked()

    def test_modified_project_copy_is_not_refreshed_or_retired(self):
        declare(self.project, skill_scope={SKILL: "project"})
        with mock.patch.object(native, "_sync_service", return_value={"id": "dropbox"}):
            self.sync()
            path = self.project / ".claude/skills" / SKILL
            (path / "extra").write_text("manual")
            self.blocked()
            shutil.rmtree(self.project / ".agents/skills" / SKILL)
            self.blocked()

    def test_project_mcp_redefinition_requires_confirmation_and_keeps_secret(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.sync()
        path = self.home / ".claude.json"
        data = json.loads(path.read_bytes())
        entry = data["projects"][str(self.project)]["mcpServers"][MCP]
        entry.update(command="manual", env={"API_KEY": "manual-value"})
        write_json(path, data)
        self.blocked()
        self.blocked(replace_mcp=True)
        result = self.sync(replace_mcp=True, expect_plan=self.review_replacement("--replace-mcp"))
        self.assertNotIn("manual-value", json.dumps([self.state(), result]))
        self.assertEqual(json.loads(path.read_bytes())["projects"][str(self.project)]["mcpServers"][MCP]["env"],
                         entry["env"])

    def test_identical_personal_entry_never_becomes_owned(self):
        path = self.home / ".claude.json"
        data = json.loads((self.project / ".agents/mcp.json").read_bytes())["mcpServers"]
        write_json(path, {"mcpServers": data})
        self.sync()
        self.assertNotIn(MCP, self.state()["mcps"])
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        self.sync()
        self.assertEqual(json.loads(path.read_bytes())["mcpServers"], data)

    def test_private_user_command_and_shared_project_file_need_type_confirmation(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.sync(project_store="file")
        path = self.project / ".mcp.json"
        data = json.loads(path.read_bytes())
        data["mcpServers"][MCP]["command"] = "manual"
        write_json(path, data)
        self.blocked(project_store="file")
        self.blocked(project_store="file", replace_skills=True)
        self.blocked(project_store="file", replace_mcp=True)
        digest = self.review_replacement("--project-store", "file", "--replace-mcp")
        applied = self.sync(project_store="file", replace_mcp=True, expect_plan=digest)
        self.assertEqual(json.loads((Path(applied["recovery"]) / "project-mcp.json.before").read_bytes()), data)
        declare(self.project, mcp_scope={})
        self.sync()
        path = self.home / ".claude.json"
        data = json.loads(path.read_bytes())
        data["mcpServers"][MCP]["command"] = "manual"
        write_json(path, data)
        self.blocked()
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        self.blocked(replace=True)

    def test_competing_claim_between_plan_and_write_stops_retirement(self):
        self.sync()
        config = self.home / ".claude.json"
        prior = config.read_bytes()
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        original = native.plan_project

        def change(*args, **kwargs):
            plan = original(*args, **kwargs)
            write_json(native.state_path(self.home, "other"), self.state() | {"package": "other"})
            return plan

        with mock.patch.object(native, "plan_project", change):
            with self.assertRaises(core.AgentPackError):
                self.sync()
        self.assertEqual(config.read_bytes(), prior)

    def test_user_update_is_not_owned_if_another_record_also_claims_it(self):
        self.sync()
        write_json(native.state_path(self.home, "other"), self.state() | {"package": "other"})
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {MCP: {"type": "stdio", "command": "v2"}}})
        self.blocked()

    def test_missing_package_with_record_only_is_not_fresh(self):
        self.sync()
        native.state_path(self.home, "proj-a").unlink()
        shutil.rmtree(native.package_root(self.home, "proj-a"))
        (self.home / ".claude/skills" / SKILL).unlink()
        self.blocked(replace=True)

    def test_stale_skill_target_after_planning_is_preserved(self):
        declare(self.project, skill_scope={SKILL: "project"})
        self.sync()
        path = self.project / ".claude/skills" / SKILL
        shutil.rmtree(self.project / ".agents/skills" / SKILL)
        original = native.plan_project

        def change(*args, **kwargs):
            plan = original(*args, **kwargs)
            path.unlink()
            path.mkdir()
            (path / "mine").write_bytes(b"manual")
            return plan

        with mock.patch.object(native, "plan_project", change):
            with self.assertRaises(core.AgentPackError):
                self.sync()
        self.assertEqual((path / "mine").read_bytes(), b"manual")

    def test_keep_override_is_not_a_new_install_for_retirement(self):
        self.sync()
        path = self.home / ".claude.json"
        data = json.loads(path.read_bytes())
        data["mcpServers"][MCP]["env"] = {"API_TOKEN": "manual"}
        write_json(path, data)
        declare(self.project, skill_scope={SKILL: "project"})
        self.sync()
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        self.blocked()

    def test_dev_style_backup_and_reviewed_fresh_install(self):
        import agenthelm
        self.sync()
        record = native.state_path(self.home, "proj-a")
        state = self.state()
        for key in ("project_id", "installation", "declared_mcps"):
            state.pop(key)
        write_json(record, state)
        findings = agenthelm.capability_findings(agenthelm.current_env(self.home), self.project, ["claude"])
        self.assertEqual(findings[0]["ownership_conflict"], "legacy-state")
        for lang, expected in (("en", "Ownership unverified"), ("zh", "归属无法核实")):
            before = snapshot(self.root)
            rc, preview, out = self.cli(lang=lang)
            self.assertEqual(rc, 0, out)
            self.assertEqual(preview["ownership_conflict"], "legacy-state")
            self.assertTrue(preview["content_matches"])
            self.assertEqual(snapshot(self.root), before)
            self.assertEqual(self.cli("--apply", "--replace", lang=lang)[0], 2)
            self.assertEqual(snapshot(self.root), before)
            self.assertIn(expected, out)
            self.assertIn("state/proj-a.json", out)
        backup = self.root / "verified"
        backup.mkdir()
        for path, target in ((record, "state"), (native.record_path(self.home, "proj-a"), "record"),
                             (native.package_root(self.home, "proj-a"), "package"),
                             (self.home / ".claude/skills" / SKILL, "skill"), (self.home / ".claude.json", "config")):
            path.rename(backup / target)
        self.assertEqual(self.cli()[0], 0)
        self.assertFalse(record.exists())
        self.assertEqual(self.cli("--apply")[0], 0)
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))
        self.assertTrue(native.drift(self.project, self.home)["in_sync"])
