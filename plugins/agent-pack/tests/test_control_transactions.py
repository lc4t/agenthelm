"""Regression cases for the A3 synthetic migration and deduplication failures."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))
import agent_pack_dedupe as dedupe
import agent_pack_mcp_move as move
import agent_pack_native_package as native
import agent_pack_relocate as relocate
from test_agent_pack_config import make_project
from test_dedupe_mcp import DedupeBase, KEEP
from test_relocate_mcp import McpBase, NAME, SHAREABLE, USER_REF, FAKE_TOKEN


class Migration(McpBase):
    def setUp(self):
        super().setUp()
        self.write_config({NAME: SHAREABLE})
        self.own("user", SHAREABLE)
        self.owner = native.state_path(self.home, "proj-a")
        self.target = self.project / ".mcp.json"
        self.target.write_text('{"unrelated":true}')
        self.target.chmod(0o640)

    def plan(self):
        return move.build_plan(self.home, self.project, USER_REF, "claude:project", recovery_override=self.recovery)

    def test_first_readback_precedes_any_retirement_including_same_physical_file(self):
        for to in ("claude:project", "claude:local"):
            plan, ctx = move.build_plan(self.home, self.project, USER_REF, to, recovery_override=self.recovery)
            seen = []
            before = self.snapshot()

            def fail(home, root, edits):
                seen.append((edits[0]["op"], move.read_entry(home, root, edits[0]["scope"], NAME)[0],
                             self.user_config()["mcpServers"].get(NAME)))
                raise OSError(FAKE_TOKEN)

            with mock.patch.object(move, "_verify", fail):
                result = move.apply_plan(plan, ctx, True)
            self.assertEqual(seen, [("set", SHAREABLE, SHAREABLE)])
            self.assertEqual(result["status"], "rolled-back")
            self.assertNotIn(FAKE_TOKEN, json.dumps(result))
            self.assertEqual(self.snapshot(), before)

    def test_failure_after_drop_and_after_state_update(self):
        verify = move._verify
        for stage in ("drop", "final"):
            before = self.snapshot()
            plan, ctx = self.plan()
            seen = []

            def fail(home, root, edits):
                verify(home, root, edits)
                if (stage == "drop" and edits[0]["op"] == "drop") or (stage == "final" and len(edits) == 2):
                    seen.append(NAME in self.state()["mcps"])
                    raise OSError(FAKE_TOKEN)

            with mock.patch.object(move, "_verify", fail):
                result = move.apply_plan(plan, ctx, True)
            self.assertEqual(seen, [stage == "drop"])
            self.assertEqual(result["status"], "rolled-back")
            self.assertEqual(result["unrestored"], [])
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)

    def test_each_restore_attempted_despite_one_or_more_failures(self):
        real = native._restore_bytes
        verify = move._verify
        for failures in ({"state"}, {"state", "config"}):
            with self.subTest(failures=failures):
                self.write_config({NAME: SHAREABLE})
                self.own("user", SHAREABLE)
                plan, ctx = self.plan()
                calls = []

                def fail(home, root, edits):
                    verify(home, root, edits)
                    if len(edits) == 2:
                        raise OSError(FAKE_TOKEN)

                def restore(path, raw, mode):
                    label = {self.owner: "state", self.target: "project", self.config_path: "config"}[path]
                    calls.append(label)
                    if label in failures:
                        raise OSError(FAKE_TOKEN)
                    real(path, raw, mode)

                with mock.patch.object(move, "_verify", fail), mock.patch.object(native, "_restore_bytes", restore):
                    result = move.apply_plan(plan, ctx, True)
                self.assertEqual(calls, ["state", "config", "project"])
                self.assertEqual((result["status"], result["written"]), ("partial", True))
                self.assertEqual(set(result["unrestored"]), failures)
                self.assertEqual(set(result["restored"]), set(calls) - failures)
                self.assertEqual(self.target.read_text(), '{"unrelated":true}')
                self.assertNotIn(FAKE_TOKEN, json.dumps(result))
                self.assertTrue(list(self.recovery.glob("*/state.json.before")))

    def test_repeated_external_edit_after_target_and_during_rollback(self):
        verify = move._verify
        plan, ctx = self.plan()

        def change(home, root, edits):
            verify(home, root, edits)
            self.write_config({NAME: {"command": "external"}})
            self.target.write_text('{"external":true}')

        with mock.patch.object(move, "_verify", change):
            result = move.apply_plan(plan, ctx, True)
        self.assertEqual(result["unrestored"], ["project"])
        self.assertEqual(self.target.read_text(), '{"external":true}')
        self.assertEqual(self.user_config()["mcpServers"][NAME]["command"], "external")

    def test_other_project_same_slug_legacy_stale_and_competing_claims(self):
        for patch in ({"project_id": None}, {"mcps": {NAME: "old"}}):
            self.own("user", SHAREABLE)
            self.owner.write_text(json.dumps(self.state() | patch))
            self.assertFalse(self.plan()[0]["retire_source"])
        self.own("user", SHAREABLE)
        twin = make_project(self.root / "B/proj-a", "proj-a")
        plan, _ = move.build_plan(self.home, twin, USER_REF, "claude:local")
        self.assertFalse(plan["retire_source"])
        old = self.snapshot()
        with self.assertRaises(native.core.AgentPackError):
            native.sync_project(twin, home=self.home, apply=True)
        self.assertEqual(self.snapshot(), old)
        native.state_path(self.home, "conflict").write_bytes(self.owner.read_bytes())
        self.assertFalse(self.plan()[0]["retire_source"])

    def test_path_and_plan_binding(self):
        plan, ctx = self.plan()
        self.target.chmod(0o600)
        self.assertEqual(move.apply_plan(plan, ctx, True)["status"], "refused")
        self.assertFalse(self.recovery.exists())
        os.link(self.target, self.root / "hard")
        self.assertEqual(self.plan()[0]["status"], "blocked")
        self.target.unlink()
        self.target.symlink_to(self.config_path)
        self.assertEqual(self.plan()[0]["status"], "blocked")

    def test_secret_fields_and_recovery_in_project_are_blocked(self):
        for entry in ({"command": "run", "headers": {"X": FAKE_TOKEN}},
                      {"command": "run", "env": {"VALUE": FAKE_TOKEN}},
                      {"command": "run", "args": ["--token", FAKE_TOKEN]}):
            self.write_config({NAME: entry})
            plan, _ = self.plan()
            self.assertEqual(plan["status"], "blocked")
            self.assertNotIn(FAKE_TOKEN, json.dumps(plan))
        plan, _ = move.build_plan(self.home, self.project, USER_REF, "claude:local",
                                  recovery_override=self.project / "backups")
        self.assertEqual(plan["status"], "blocked")


class Retirement(DedupeBase):
    def test_unknown_owner_or_different_target_never_retires(self):
        self.setup_pair(True)
        self.write_config({NAME: {"command": "other"}})
        for valid in (False, True):
            if valid:
                self.own("user", {"command": "other"})
            before = self.snapshot()
            self.assertEqual(self.pre()["plan"]["status"], "manual-only")
            self.assertEqual(self.run_apply()[1]["applied"]["status"], "manual-only")
            self.assertEqual(before, self.snapshot())

    def test_kept_drift_and_content_change_invalidate_decision(self):
        self.setup_pair(True)
        group = self.group()
        plan, ctx = dedupe.build_plan(self.home, self.project, group, None, False, False, True, False, None)
        self.assertEqual(dedupe.apply_plan(plan, ctx)["status"], "applied")
        plan, ctx = dedupe.build_plan(self.home, self.project, group, KEEP, True, False, False, False, None)
        (self.project / ".mcp.json").write_text(json.dumps({"mcpServers": {NAME: {"command": "other"}}}))
        self.assertEqual(dedupe.apply_plan(plan, ctx)["status"], "refused")
        self.assertTrue(json.loads(self.dedupe("--list", "--output", "json")[1])["groups"][0]["decision"]["stale"])
        self.assertIn(NAME, self.user_config()["mcpServers"])

    def test_legacy_skill_routes_drift_after_copy_blocks_source_retirement(self):
        from test_routes_check import rule
        source = self.home / ".claude/skills/demo"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\nname: demo\ndescription: ok\n---\n")
        opinion = self.project / "OPINION.md"
        opinion.write_text("## User-defined rules\n" + rule("demo"))
        plan, ctx = relocate.build_plan(self.home, self.project, "skill:demo@claude:user", "claude:project")
        self.assertEqual(plan["routes"][0]["impacts"][0]["skill"], "demo")
        copy = relocate.ext.copy_tree

        def change(src, staging):
            copy(src, staging)
            opinion.write_text("## User-defined rules\n" + rule("other"))

        with mock.patch.object(relocate.ext, "copy_tree", change):
            result = relocate.apply_plan(plan, ctx, True)
        self.assertEqual(result["status"], "rolled-back")
        self.assertTrue(source.is_dir())
        self.assertFalse((self.project / ".claude/skills/demo").exists())

    def test_failed_partial_copy_leaves_no_staging_tree(self):
        source = self.home / ".claude/skills/demo"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\nname: demo\ndescription: ok\n---\n")
        plan, ctx = relocate.build_plan(self.home, self.project, "skill:demo@claude:user", "claude:project")
        before = self.snapshot()

        def fail(source, staging):
            staging.mkdir()
            (staging / "partial").write_text("partial")
            raise OSError("interrupted")

        with mock.patch.object(relocate.ext, "copy_tree", fail):
            result = relocate.apply_plan(plan, ctx, True)
        self.assertEqual(result["status"], "rolled-back")
        self.assertFalse(list(self.project.rglob(".agenthelm-tmp-*")))
        self.assertTrue(before.items() <= self.snapshot().items())

    def test_skill_changed_after_copy_is_not_archived(self):
        source = self.home / ".claude/skills/demo"
        source.mkdir(parents=True)
        path = source / "SKILL.md"
        path.write_text("---\nname: demo\ndescription: ok\n---\n")
        plan, ctx = relocate.build_plan(self.home, self.project, "skill:demo@claude:user", "claude:project")
        readback = relocate.ext.readback_matches

        def change(manifest, target):
            if target.name == "demo":
                path.write_text("manual")
            return readback(manifest, target)

        with mock.patch.object(relocate.ext, "readback_matches", change):
            result = relocate.apply_plan(plan, ctx, True)
        self.assertEqual(result["status"], "rolled-back")
        self.assertEqual(path.read_text(), "manual")
        self.assertFalse((self.project / ".claude/skills/demo").exists())

    def test_corrupt_archive_never_discards_complete_target(self):
        source = self.home / ".claude/skills/demo"
        source.mkdir(parents=True)
        original = "---\nname: demo\ndescription: ok\n---\n"
        (source / "SKILL.md").write_text(original)
        target = self.project / ".claude/skills/demo"
        plan, ctx = relocate.build_plan(self.home, self.project, "skill:demo@claude:user", "claude:project")
        archive = relocate.ext.archive

        def damage(*args):
            path = archive(*args)
            (path / "SKILL.md").write_text("corrupt")
            return path

        with mock.patch.object(relocate.ext, "archive", damage):
            result = relocate.apply_plan(plan, ctx, True)
        self.assertEqual(result["status"], "partial")
        self.assertIn("~/.claude/skills/demo", result["unrestored"])
        self.assertIn("<project>/.claude/skills/demo", result["unrestored"])
        self.assertEqual((target / "SKILL.md").read_text(), original)

    def test_relocate_lists_new_parent_left_in_place_for_foreign_file(self):
        source = self.home / ".claude/skills/demo"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\nname: demo\ndescription: ok\n---\n")
        plan, ctx = relocate.build_plan(self.home, self.project, "skill:demo@claude:user", "claude:project")
        extra = self.project / ".claude/skills/manual"

        def fail(src, staging):
            extra.write_text("foreign")
            raise OSError("interrupted")

        with mock.patch.object(relocate.ext, "copy_tree", fail):
            result = relocate.apply_plan(plan, ctx, True)
        self.assertEqual(result["status"], "partial")
        self.assertIn("<project>/.claude/skills", result["unrestored"])
        self.assertEqual(extra.read_text(), "foreign")
        self.assertTrue(source.is_dir())
