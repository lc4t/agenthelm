"""inbox adopt --apply --shown：工具机械核对展示快照、冲突、阻塞、纯追加，全部满足才一步写入；否则零写入并返回 needs-confirmation。"""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inbox import InboxBase, cli  # noqa: E402

import inbox  # noqa: E402


class ShownBase(InboxBase):
    def stash(self, title: str, **options) -> str:
        options.setdefault("trigger", f"{title}的场景")
        options.setdefault("purpose", "省时间")
        return self.add(title=title, text=f"{title}的正文", **options)["id"]

    def tree(self) -> dict[str, str]:
        return {str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(self.root.rglob("*")) if path.is_file() and path.name != ".inbox.lock"}

    def shown(self, *ids: str, **options) -> dict:
        return self.run_action("adopt", *ids, apply=True, shown=True, **options)

    def adopt_confirmed(self, *ids: str) -> dict:
        self.run_action("present", *ids)
        preview = self.run_action("adopt", *ids)
        return self.run_action("adopt", *ids, apply=True, confirm=preview["confirmation_sha256"])

    def adopted_project(self) -> str:
        """已有受管 OPINION.md 与锁（首次采纳走两步）。"""
        first = self.stash("先给结论")
        self.adopt_confirmed(first)
        return first

    def status(self, identity: str) -> str:
        return inbox.load(self.root)["candidates"][identity]["status"]


class OneStepAdoptTests(ShownBase):
    def test_a_shown_pure_append_is_written_read_back_and_reports_diff_and_previous_profile(self) -> None:
        self.adopted_project()
        first_profile = json.loads((self.root / "opinion.lock.json").read_text(encoding="utf-8"))["profile"]["version"]
        second = self.stash("用中文")
        self.run_action("present", second)
        before = (self.root / "OPINION.md").read_text(encoding="utf-8")
        result = self.shown(second)
        self.assertEqual((result["status"], result["pure_append"], result["writes_stable_rules"]), ("written", True, True))
        self.assertTrue(result["verified"])
        self.assertEqual(self.status(second), "formal")
        after = (self.root / "OPINION.md").read_text(encoding="utf-8")
        self.assertIn("用中文的正文", after)
        added = [line for line in result["diff"].splitlines() if line.startswith("+") and not line.startswith("+++") and line[1:].strip() and "sha256" not in line and "profile" not in line]
        self.assertEqual([line[1:] for line in added], result["added_lines"])
        previous = result["previous_profile"]
        self.assertEqual(previous["id"], f"private.my-opinion@{first_profile}")
        self.assertTrue(Path(previous["path"]).is_file())
        self.assertIn(previous["path"], result["rollback"]["preview"])
        self.assertIn("--to pending --confirmed", result["rollback"]["candidates"])
        history = inbox.load(self.root)["candidates"][second]["history"][-1]
        self.assertEqual((history["to"], history["previous"]), ("formal", previous["id"]))
        self.assertNotEqual(before, after)

    def test_the_documented_rollback_restores_the_previous_opinion_byte_for_byte(self) -> None:
        self.adopted_project()
        before = (self.root / "OPINION.md").read_bytes()
        second = self.stash("用中文")
        self.run_action("present", second)
        result = self.shown(second)
        def execute(command):
            argv = shlex.split(command)
            self.assertEqual(argv[0], "python3")
            done = subprocess.run([sys.executable, *argv[1:]], capture_output=True, text=True, timeout=10)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return json.loads(done.stdout)

        rollback = result["rollback"]
        preview = execute(rollback["preview"])
        self.assertIsNone(preview["blocked"])
        execute(rollback["apply"].replace("<confirmation_sha256 of the preview>", preview["confirmation_sha256"]))
        self.assertEqual(execute(rollback["candidates"])["changed"], [second])
        self.assertEqual(self.status(second), "pending")
        self.assertEqual((self.root / "OPINION.md").read_bytes(), before)

    def test_several_candidates_are_written_together_or_not_at_all(self) -> None:
        self.adopted_project()
        shown, unshown = self.stash("甲"), self.stash("乙")
        self.run_action("present", shown)
        tree = self.tree()
        result = self.shown(shown, unshown)
        self.assertEqual((result["status"], result["reasons"]), ("needs-confirmation", ["shown_mismatch"]))
        self.assertEqual(self.tree(), tree)
        self.run_action("present", unshown)
        self.assertEqual(self.shown(shown, unshown)["status"], "written")
        self.assertEqual({self.status(shown), self.status(unshown)}, {"formal"})

    def test_a_failed_write_restores_the_files_and_leaves_the_candidates_pending(self) -> None:
        self.adopted_project()
        second = self.stash("用中文")
        self.run_action("present", second)
        tree = self.tree()
        with mock.patch.object(inbox.versioned, "verify_project", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            self.shown(second)
        self.assertEqual(self.tree(), tree)
        self.assertEqual(self.status(second), "pending")


class StillTwoStepTests(ShownBase):
    """每种机械条件不满足时：零写入，返回 needs-confirmation、原因与完整预览，再走 --apply --confirm 仍可写入。"""

    def assert_two_step(self, result: dict, reason: str, ids: tuple[str, ...], tree: dict[str, str]) -> None:
        self.assertEqual((result["ok"], result["status"], result["writes_stable_rules"]), (True, "needs-confirmation", False))
        self.assertIn(reason, result["reasons"])
        self.assertIn("preview", result)
        self.assertEqual(result["preview"]["status"], "preview")
        self.assertEqual(self.tree(), tree, "nothing is written")
        self.assertEqual({self.status(item) for item in ids}, {"pending"})
        self.assertIn(reason, result["reasons"])
        written = self.run_action("adopt", *ids, apply=True, confirm=result["preview"]["confirmation_sha256"])
        self.assertEqual(written["status"], "written", "the confirmed path still works")

    def test_expired_trial_and_digest_do_not_authorize_an_append(self) -> None:
        self.adopted_project()
        identity = self.stash("试行")
        options = dict(session="s", peek=False, cooldown_hours=24, max_per_session=1)
        self.run_action("ask", **options, digest=True)
        self.assertEqual(self.shown(identity)["reasons"], ["shown_mismatch"])
        self.run_action("ask", **options, user_initiated=True)
        self.run_action("decide", identity, to="trial", confirmed=True)
        self.moment += timedelta(days=31)
        self.assertEqual(self.run_action("expire", days=30)["reverted"], [identity])
        before = self.tree()
        self.assertEqual(self.shown(identity)["reasons"], ["shown_mismatch"])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.run_action("ask", **options)["reason"], "session_limit")
        self.run_action("ask", **options, user_initiated=True)
        self.assertTrue(self.shown(identity)["verified"])

    def test_a_candidate_never_shown(self) -> None:
        self.adopted_project()
        identity = self.stash("用中文")
        tree = self.tree()
        self.assert_two_step(self.shown(identity), "shown_mismatch", (identity,), tree)

    def test_a_candidate_revised_after_it_was_shown(self) -> None:
        self.adopted_project()
        identity = self.stash("用中文")
        self.run_action("present", identity)
        self.run_action("revise", identity, text="改过的正文", confirmed=True)
        tree = self.tree()
        self.assert_two_step(self.shown(identity), "shown_mismatch", (identity,), tree)

    def test_the_first_adoption_is_not_a_pure_append(self) -> None:
        identity = self.stash("先给结论")
        self.run_action("present", identity)
        tree = self.tree()
        result = self.shown(identity)
        self.assertEqual(result["reasons"], ["not_pure_append"])
        self.assertFalse((self.root / "OPINION.md").exists())
        self.assert_two_step(result, "not_pure_append", (identity,), tree)

    def test_existing_manual_content_is_blocked(self) -> None:
        (self.root / "OPINION.md").write_text("# 我自己写的规则\n\n- 不要说废话\n", encoding="utf-8")
        identity = self.stash("先给结论")
        self.run_action("present", identity)
        result = self.shown(identity)
        self.assertEqual(result["status"], "needs-confirmation")
        self.assertIn("blocked", result["reasons"])
        self.assertNotIn("--apply", result["preview"]["next_step"])
        self.assertEqual((self.root / "OPINION.md").read_text(encoding="utf-8"), "# 我自己写的规则\n\n- 不要说废话\n")
        self.assertFalse((self.root / "opinion.lock.json").exists())
        self.assertEqual(self.status(identity), "pending")

    def test_manual_edits_to_the_managed_file_never_pass_as_a_pure_append(self) -> None:
        self.adopted_project()
        path = self.root / "OPINION.md"
        edited = path.read_text(encoding="utf-8").replace("先给结论", "先给结论（我改过）")
        path.write_text(edited, encoding="utf-8")
        identity = self.stash("用中文")
        self.run_action("present", identity)
        result = self.shown(identity)
        self.assertEqual(result["status"], "needs-confirmation")
        self.assertEqual(path.read_text(encoding="utf-8"), edited)
        self.assertEqual(self.status(identity), "pending")

    def test_conflicts_block_the_one_step_write(self) -> None:
        self.adopted_project()
        identity = self.stash("用中文")
        self.run_action("present", identity)
        original = inbox.adopt_plan

        def conflicted(root, items, workdir):
            plan = original(root, items, workdir)
            plan["drafted"] = {**plan["drafted"], "changes": {"conflicts": [{"path": "x"}]}}
            return plan

        tree = self.tree()
        with mock.patch.object(inbox, "adopt_plan", conflicted):
            result = self.shown(identity)
        self.assertEqual((result["status"], result["reasons"]), ("needs-confirmation", ["conflicts"]))
        self.assertFalse(result["preview"]["shown_matches"])
        self.assertEqual(self.tree(), tree)

    def test_global_and_routed_candidates_always_keep_the_confirmation(self) -> None:
        self.adopted_project()
        glob = self.stash("全局规则", trigger="全部场景，用户要求全局", quote="所有场景都这样")
        routed = self.stash("路由规则", route_skill="humanizer-zh")
        for identity in (glob, routed):
            with self.subTest(identity=identity):
                self.run_action("present", identity)
                tree = self.tree()
                result = self.shown(identity)
                self.assertEqual((result["status"], result["reasons"]), ("needs-confirmation", ["global_or_route"]))
                self.assertEqual(self.tree(), tree)
                self.assertEqual(self.status(identity), "pending")

    def test_reasons_are_listed_in_a_fixed_order_with_localized_text(self) -> None:
        identity = self.stash("先给结论", trigger="全部场景，用户要求全局", quote="所有场景都这样")
        result = self.shown(identity)
        self.assertEqual(result["reasons"], ["shown_mismatch", "not_pure_append", "global_or_route"])
        self.assertIn("没有写入", result["message"])

    def test_bad_flag_combinations_are_errors_and_unknown_candidates_still_fail(self) -> None:
        self.adopted_project()
        identity = self.stash("用中文")
        for options in ({"apply": False, "shown": True}, {"apply": True, "shown": True, "confirm": "0" * 64}):
            with self.subTest(options=options), self.assertRaises(inbox.InboxError):
                self.run_action("adopt", identity, **options)
        with self.assertRaises(inbox.InboxError):
            self.shown("cand-none")
        with self.assertRaises(inbox.InboxError):
            self.run_action("adopt", identity, apply=True)


class UnchangedBehaviourTests(ShownBase):
    def test_the_confirmed_path_output_has_no_new_keys_and_history_has_no_previous(self) -> None:
        first = self.stash("先给结论")
        result = self.adopt_confirmed(first)
        self.assertEqual(set(result), {"ok", "status", "ids", "changed", "profile", "path", "verified", "writes_stable_rules", "message"})
        self.assertNotIn("previous", inbox.load(self.root)["candidates"][first]["history"][-1])
        second = self.stash("用中文")
        self.assertEqual(set(self.adopt_confirmed(second)), set(result))

    def test_command_line_flag(self) -> None:
        self.adopted_project()
        identity = self.stash("用中文")
        cli("present", identity, "--project", str(self.root), "--lang", "zh")
        code, result = cli("adopt", identity, "--project", str(self.root), "--apply", "--shown", "--lang", "zh")
        self.assertEqual((code, result["status"]), (0, "written"))
        code, result = cli("adopt", identity, "--project", str(self.root), "--shown", "--lang", "zh")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
