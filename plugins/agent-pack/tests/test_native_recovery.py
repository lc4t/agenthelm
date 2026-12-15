"""Injected failures in native sync. All paths belong to the disposable fixture."""
import sys
from contextlib import contextmanager
from unittest import mock

from test_scope_declaration import MCP, SKILL, ScopeBase, core, declare, write_json
from test_sync_preview_parity import snapshot
import agent_pack_native_package as native


@contextmanager
def observe_apply_calls():
    """Observe the real writer without replacing the entry point checked by the interface guard."""
    code = native._apply.__code__
    calls = []

    def observe(frame, event, arg):
        if event == "call" and frame.f_code is code:
            calls.append(code.co_name)

    previous = sys.getprofile()
    try:
        sys.setprofile(observe)
        yield calls
    finally:
        sys.setprofile(previous)


class NativeRecovery(ScopeBase):
    def test_confirmed_conflicts_restore_all_targets_on_receipt_readback_failure(self):
        declare(self.project, mcp_scope={MCP: "project"})
        options = dict(home=self.home, project_store="file", recovery_root=self.recovery)
        native.sync_project(self.project, apply=True, **options)
        link = self.home / ".claude/skills" / SKILL
        link.unlink()
        link.symlink_to(self.project)
        shared = self.project / ".mcp.json"
        write_json(shared, {"mcpServers": {MCP: {"command": "manual"}}})
        shared.chmod(0o640)
        state = native.state_path(self.home, "proj-a")
        initial = state.read_bytes()
        source = self.project / ".agents/skills" / SKILL / "SKILL.md"
        source.write_text(source.read_text() + "updated")
        before = snapshot(self.home), snapshot(self.project)
        before_review = snapshot(self.root)  # Includes the recovery directory from the initial install.
        original_shared = shared.read_bytes()
        modes = [p.stat().st_mode for p in (state, shared)]
        with observe_apply_calls() as calls:
            self.assertRaisesRegex(core.AgentPackError, "--expect-plan", native.sync_project, self.project,
                                   **options, replace=True, apply=True)
            self.assertEqual(calls, [])
            self.assertEqual(snapshot(self.root), before_review)
            plan = native.sync_project(self.project, replace=True, **options)
        self.assertEqual(calls, [])
        self.assertEqual(snapshot(self.root), before_review)
        self.assertEqual([p.stat().st_mode for p in (state, shared)], modes)
        self.assertEqual(plan["conflicts"], {"skills": 1, "project_mcp": 1})
        self.assertIn("replace-package", [op["action"] for op in plan["operations"]])
        validate = native.evidence.validate_receipt
        observed = []

        def fail_readback(receipt, root):
            if state.read_bytes() != initial:
                observed.append((link.resolve(), shared.read_bytes()))
                raise native.guard.Changed("synthetic")
            return validate(receipt, root)

        with observe_apply_calls() as calls, mock.patch.object(
                native.evidence, "validate_receipt", side_effect=fail_readback):
            with self.assertRaisesRegex(core.AgentPackError, "rolled back: Changed"):
                native.sync_project(self.project, **options, replace=True, apply=True, expect_plan=plan["plan_digest"])
        self.assertEqual(calls, ["_apply"])
        target, written = observed[0]
        self.assertEqual(target, native.package_root(self.home, "proj-a") / "skills" / SKILL)
        self.assertNotIn(b"manual", written)
        self.assertEqual((snapshot(self.home), snapshot(self.project)), before)
        self.assertEqual([p.stat().st_mode for p in (state, shared)], modes)
        backup, = self.recovery.glob("*/project-mcp.json.before")
        self.assertEqual(backup.read_bytes(), original_shared)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_extra_file_before_state_failure_is_preserved(self):
        package = native.package_root(self.home, "proj-a")
        extra = package / "manual.txt"
        real = core._write_json_atomic

        def fail(path, data, **kwargs):
            if path.parent.name == "state":
                extra.write_text("foreign")
                raise OSError("failure")
            real(path, data, **kwargs)

        with mock.patch.object(core, "_write_json_atomic", fail):
            with self.assertRaisesRegex(core.AgentPackError, "partial.*packages/proj-a"):
                native.sync_project(self.project, home=self.home, apply=True)
        self.assertEqual(extra.read_text(), "foreign")
        self.assertFalse(native.state_path(self.home, "proj-a").exists())

    def test_changed_copy_and_swapped_link_both_survive_state_failure(self):
        declare(self.project, skill_scope={SKILL: "project"})
        copy = self.project / ".claude/skills" / SKILL
        record = native.record_path(self.home, "proj-a")
        real = core._write_json_atomic

        def fail(path, data, **kwargs):
            if path.parent.name == "state":
                (copy / "extra").write_bytes(b"external")
                record.unlink()
                record.symlink_to(self.project)
                raise OSError("failure")
            real(path, data, **kwargs)

        with mock.patch.object(native, "_sync_service", return_value={"id": "dropbox"}), \
                mock.patch.object(core, "_write_json_atomic", fail):
            with self.assertRaisesRegex(core.AgentPackError, "partial.*sample-skill.*plugins/proj-a"):
                native.sync_project(self.project, home=self.home, apply=True)
        self.assertEqual((copy / "extra").read_bytes(), b"external")
        self.assertEqual(record.resolve(), self.project)

    def test_foreign_file_in_new_package_parent_keeps_the_parent_unrestored(self):
        parent = native.package_root(self.home, "proj-a").parent
        real = core._write_json_atomic

        def fail(path, data, **kwargs):
            if path.parent.name == "state":
                (parent / "manual").write_text("foreign")
                raise OSError("failure")
            real(path, data, **kwargs)

        with mock.patch.object(core, "_write_json_atomic", fail):
            with self.assertRaisesRegex(core.AgentPackError, "partial.*agent-pack/packages"):
                native.sync_project(self.project, home=self.home, apply=True)
        self.assertEqual((parent / "manual").read_text(), "foreign")
        self.assertFalse((parent / "proj-a").exists())
