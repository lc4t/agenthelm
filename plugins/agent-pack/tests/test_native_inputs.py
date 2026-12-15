"""Configuration replacement after native retirement planning."""
import json
from unittest import mock

from test_scope_declaration import MCP, ScopeBase, core, declare, write_json
import agent_pack_native_package as native


class NativeInputs(ScopeBase):
    def sync(self, **kwargs):
        return native.sync_project(self.project, home=self.home, recovery_root=self.recovery, apply=True, **kwargs)

    def check_late_replacement(self, store):
        if store != "user":
            declare(self.project, mcp_scope={MCP: "project"})
        options = {"project_store": "file" if store == "file" else "local"}
        self.sync(**options)
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        owner = self.state()
        path = self.project / ".mcp.json" if store == "file" else self.home / ".claude.json"
        data = json.loads(path.read_bytes())
        section = data["projects"][str(self.project)] if store == "local" else data
        section["mcpServers"][MCP] = {"command": "external"}
        original = native.plan_project

        def change(*args, **kwargs):
            plan = original(*args, **kwargs)
            self.assertTrue(any(op["action"].startswith("remove-") for op in plan["operations"]))
            write_json(path, data)
            return plan

        with mock.patch.object(native, "plan_project", change):
            with self.assertRaises(core.AgentPackError):
                self.sync(**options)
        self.assertEqual(json.loads(path.read_bytes()), data)
        self.assertEqual(self.state(), owner)

    def test_replaced_after_user_plan(self):
        self.check_late_replacement("user")

    def test_replaced_after_local_plan(self):
        self.check_late_replacement("local")

    def test_replaced_after_file_plan(self):
        self.check_late_replacement("file")

    def test_copy_source_changes_after_plan_or_during_staging(self):
        from test_scope_declaration import SKILL
        declare(self.project, skill_scope={SKILL: "project"})
        source = self.project / ".agents/skills" / SKILL / "SKILL.md"
        target = self.project / ".claude/skills" / SKILL / "SKILL.md"
        with mock.patch.object(native, "_sync_service", return_value={"id": "dropbox"}):
            self.sync()
            initial, state = target.read_bytes(), self.state()
            real, copy = native.plan_project, core._copy_skill
            for window in ("after-plan", "copy"):
                source.write_bytes(initial + b"reviewed")

                def plan(*args, **kwargs):
                    result = real(*args, **kwargs)
                    if window == "after-plan":
                        source.write_bytes(initial + b"new")
                    return result

                def stage(src, dest, **kwargs):
                    if dest.name == "entry" and window == "copy":
                        source.write_bytes(initial + b"new")
                    copy(src, dest, **kwargs)

                with self.subTest(window=window), mock.patch.object(native, "plan_project", plan), \
                        mock.patch.object(core, "_copy_skill", stage):
                    with self.assertRaises(core.AgentPackError):
                        self.sync()
                    self.assertEqual(target.read_bytes(), initial)
                    self.assertEqual(self.state(), state)
                    self.assertEqual(source.read_bytes(), initial + b"new")
