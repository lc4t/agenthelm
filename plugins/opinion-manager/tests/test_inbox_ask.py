"""inbox ask：原子询问（节流 + 取候选 + 记账 + 展示快照）、add 的 ask_hint、gate 的时钟上限、exposure 并列报告。"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inbox import InboxBase, SCRIPT, cli  # noqa: E402

import inbox  # noqa: E402
import inbox_text  # noqa: E402


class AskBase(InboxBase):
    def ask(self, **options):
        return self.run_action("ask", **{"cooldown_hours": 24, "max_per_session": 1, "peek": False, **options})

    def stash(self, title: str = "先给结论", session: str | None = "s1") -> str:
        return self.add(title=title, text=f"{title}，再展开细节", trigger="写报告时", purpose="省时间", session=session)["id"]

    def state(self) -> dict:
        return json.loads((self.root / ".opinion/ask-state.json").read_text(encoding="utf-8"))

    def stored(self, identity: str) -> dict:
        return json.loads((self.root / ".opinion/inbox.json").read_text(encoding="utf-8"))["candidates"][identity]


class AskTests(AskBase):
    def test_allowed_returns_the_list_records_the_gate_and_the_shown_snapshot(self) -> None:
        identity = self.stash()
        result = self.ask(session="s1")
        self.assertEqual((result["status"], result["allowed"], result["recorded"], result["presented"]), ("written", True, True, [identity]))
        self.assertEqual([item["id"] for item in result["candidates"]], [identity])
        self.assertEqual(self.state()["sessions"]["s1"]["count"], 1)
        self.assertEqual(self.stored(identity)["presented"], 1)
        preview = self.run_action("adopt", identity)
        self.assertTrue(preview["shown_matches"], "ask records the same snapshot as present")

    def test_cooldown_and_session_limit_are_silent_without_a_list(self) -> None:
        self.stash()
        self.ask(session="s1")
        other = self.stash("用中文", session="s2")
        for options, reason in (({"session": "s2"}, "cooldown"), ({"session": "s1"}, "session_limit")):
            with self.subTest(reason=reason):
                result = self.ask(**options)
                self.assertEqual((result["status"], result["allowed"], result["reason"]), ("silent", False, reason))
                self.assertNotIn("candidates", result)
                self.assertNotIn("presented", result)
        self.assertEqual(self.stored(other)["presented"], 0, "a silent ask shows nothing")
        self.assertEqual(self.state()["suppressed"]["count"], 2)
        self.assertEqual(self.state()["suppressed"]["reasons"], {"cooldown": 1, "session_limit": 1})
        self.moment += timedelta(hours=24)
        self.assertEqual(self.ask(session="s2")["status"], "written")

    def test_nothing_to_ask_is_silent_and_does_not_spend_the_gate(self) -> None:
        self.assertEqual(self.ask(session="s1")["reason"], "nothing")
        identity = self.stash()
        self.run_action("present", identity)
        self.assertEqual(self.ask(session="s1")["reason"], "nothing", "already shown")
        self.assertFalse((self.root / ".opinion/ask-state.json").exists())
        self.stash("用中文")
        self.assertEqual(self.ask(session="s1")["status"], "written")

    def test_a_session_asks_about_its_own_and_unattributed_candidates_only(self) -> None:
        mine, loose, theirs = self.stash(session="s1"), self.stash("无会话", session=None), self.stash("别人的", session="s2")
        result = self.ask(session="s1")
        self.assertEqual(sorted(result["presented"]), sorted([mine, loose]))
        self.assertEqual(self.stored(theirs)["presented"], 0)

    def test_peek_writes_nothing(self) -> None:
        identity = self.stash()
        before = (self.root / ".opinion/inbox.json").read_bytes()
        result = self.ask(session="s1", peek=True)
        self.assertEqual((result["status"], result["allowed"], result["recorded"], result["ids"]), ("read-only", True, False, [identity]))
        self.assertEqual((self.root / ".opinion/inbox.json").read_bytes(), before)
        self.assertFalse((self.root / ".opinion/ask-state.json").exists())
        self.ask(session="s1")
        self.stash("用中文", session="s2")
        state, stored = (self.root / ".opinion/ask-state.json").read_bytes(), (self.root / ".opinion/inbox.json").read_bytes()
        self.assertEqual(self.ask(session="s2", peek=True)["status"], "silent")
        self.assertEqual(((self.root / ".opinion/ask-state.json").read_bytes(), (self.root / ".opinion/inbox.json").read_bytes()), (state, stored))

    def test_digest_returns_one_line_counts_the_gate_and_shows_nothing(self) -> None:
        identity = self.stash()
        result = self.ask(session="s1", digest=True)
        self.assertEqual((result["status"], result["count"], result["recorded"]), ("written", 1, True))
        self.assertIn("1", result["line"])
        self.assertNotIn("candidates", result)
        self.assertEqual(self.stored(identity)["presented"], 0)
        self.assertEqual(self.ask(session="s1", digest=True)["status"], "silent")

    def test_user_initiated_is_not_throttled_not_counted_and_records_the_snapshot(self) -> None:
        self.stash()
        self.ask(session="s1")
        state = self.state()
        again = self.stash("用中文", session="s1")
        result = self.ask(session="s1", user_initiated=True)
        self.assertEqual((result["status"], result["recorded"]), ("written", False))
        self.assertIn(again, result["presented"])
        self.assertEqual(self.state(), state, "the gate state is untouched")
        for options in ({"digest": True}, {"peek": True}):
            with self.assertRaises(inbox.InboxError):
                self.ask(user_initiated=True, **options)

    def test_a_broken_state_file_is_an_error_not_a_pass(self) -> None:
        self.stash()
        (self.root / ".opinion/ask-state.json").write_text('{"sessions": []}', encoding="utf-8")
        with self.assertRaises(inbox.InboxError):
            self.ask(session="s1")
        (self.root / ".opinion/ask-state.json").write_text("not json", encoding="utf-8")
        code, _ = cli("ask", "--project", str(self.root), "--session", "s1")
        self.assertEqual(code, 2)

    def test_symlinked_state_and_bad_numbers_are_refused(self) -> None:
        self.stash()
        for options in ({"cooldown_hours": -1}, {"max_per_session": 0}):
            with self.subTest(options=options), self.assertRaises(inbox.InboxError):
                self.ask(**options)
        (self.root / "elsewhere.json").write_text("{}", encoding="utf-8")
        (self.root / ".opinion/ask-state.json").symlink_to(self.root / "elsewhere.json")
        with self.assertRaises(inbox.InboxError):
            self.ask(session="s1")

    def test_a_future_timestamp_blocks_for_at_most_one_cooldown(self) -> None:
        self.stash()
        future = '{"schema_version": 1, "last_allowed_at": "2036-10-01T08:00:00Z", "sessions": {}}'
        path = self.root / ".opinion/ask-state.json"
        path.write_text(future, encoding="utf-8")
        peek = self.ask(session="s1", peek=True)
        self.assertEqual((peek["reason"], peek["next_allowed_at"]), ("cooldown", "2026-10-02T08:00:00Z"))
        self.assertEqual(path.read_text(encoding="utf-8"), future, "peek writes nothing")
        self.assertEqual(self.ask(session="s1")["reason"], "cooldown")
        self.assertEqual(self.state()["last_allowed_at"], "2026-10-01T08:00:00Z", "the future stamp is pulled back to now")
        self.moment += timedelta(hours=24)
        self.assertEqual(self.ask(session="s1")["status"], "written")

    def test_gate_shares_the_cap_and_a_clock_step_back_does_not_widen_the_pass(self) -> None:
        path = self.root / ".opinion"
        path.mkdir()
        (path / "ask-state.json").write_text('{"schema_version": 1, "last_allowed_at": "2036-10-01T08:00:00Z", "sessions": {}}', encoding="utf-8")
        options = dict(session="s9", cooldown_hours=24, max_per_session=1)
        self.assertEqual(self.run_action("gate", peek=True, **options)["next_allowed_at"], "2026-10-02T08:00:00Z")
        self.assertFalse(self.run_action("gate", peek=False, **options)["allowed"])
        self.moment += timedelta(hours=24)
        self.assertTrue(self.run_action("gate", peek=False, **options)["allowed"])
        self.moment -= timedelta(hours=30)
        self.assertEqual(self.run_action("gate", peek=True, session="s10", cooldown_hours=24, max_per_session=1)["reason"], "cooldown")

    def test_gate_reads_a_state_with_the_suppressed_key(self) -> None:
        self.stash()
        self.ask(session="s1")
        self.ask(session="s2")
        gate = self.run_action("gate", session="s3", cooldown_hours=24, max_per_session=1, peek=True)
        self.assertEqual(gate["reason"], "cooldown")
        self.moment += timedelta(hours=25)
        self.assertEqual(self.run_action("gate", session="s3", cooldown_hours=24, max_per_session=1, peek=False)["recorded"], True)
        self.assertIn("suppressed", self.state(), "gate keeps unknown keys")

    def test_gate_reports_suppressed_only_once_ask_has_written_it(self) -> None:
        self.stash()
        options = dict(session="s2", cooldown_hours=24, max_per_session=1, peek=True)
        self.ask(session="s1")
        self.assertNotIn("suppressed", self.run_action("gate", **options), "no throttled ask yet")
        self.ask(session="s2")
        gate = self.run_action("gate", **options)
        self.assertEqual((gate["suppressed"]["count"], gate["suppressed"]["reasons"]), (1, {"cooldown": 1}))

    def test_two_processes_pass_the_gate_once(self) -> None:
        for number in range(2):
            self.stash(f"候选{number}", session=f"p{number}")
        commands = [[sys.executable, str(SCRIPT), "inbox", "ask", "--project", str(self.root), "--session", f"p{number}"] for number in range(2)]
        processes = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for command in commands]
        statuses = sorted(json.loads(process.communicate()[0])["status"] for process in processes)
        self.assertEqual(statuses, ["silent", "written"])


class AskHintTests(AskBase):
    def test_add_returns_a_one_line_ask_hint_with_a_runnable_command(self) -> None:
        result = self.add(session="s1")
        hint = result["ask_hint"]
        self.assertNotIn("\n", hint)
        self.assertIn("inbox ask --project", hint)
        self.assertIn("--session s1", hint)
        self.assertIn(str(self.root), hint)
        self.assertNotIn("--session", self.add(title="另一条", text="别的规则", session=None)["ask_hint"])

    def test_the_hint_and_the_ask_messages_are_aligned_in_both_languages(self) -> None:
        keys = [key for key in inbox_text.MESSAGES if key.startswith("ask_") or key == "err_ask_initiated" or key == "exposure_ask_state"]
        self.assertGreaterEqual(len(keys), 9)
        for key in keys:
            fields = {language: sorted(inbox_text.PLACEHOLDER.findall(inbox_text.MESSAGES[key][language])) for language in inbox_text.LANGUAGES}
            self.assertEqual(fields["zh"], fields["en"], key)

    def test_protocols_point_at_ask_and_no_longer_list_the_three_steps(self) -> None:
        for language in inbox_text.LANGUAGES:
            for mode in ("ask", "digest"):
                text = inbox_text.protocol(language, runtime="/r/opinion_manager.py", project="/p", lang=language, session="s1", mode=mode)
                self.assertIn("inbox ask --session s1" if mode == "ask" else "inbox ask --session s1 --digest", text)
                self.assertNotIn("inbox gate", text)
                self.assertNotIn("inbox list", text)


class ExposureTests(AskBase):
    def test_exposure_reports_the_ask_state_alongside_the_inbox_only_when_it_exists(self) -> None:
        self.stash()
        plain = self.run_action("exposure")
        self.assertNotIn("ask_state", plain)
        self.ask(session="s1")
        result = self.run_action("exposure")
        self.assertEqual(set(result["ask_state"]), {"git", "needs_notice"})
        self.assertTrue(result["message"].startswith(plain["message"]))
        self.assertIn("ask-state.json", result["message"])
        self.assertEqual((result["git"], result["needs_notice"]), (plain["git"], plain["needs_notice"]))


if __name__ == "__main__":
    unittest.main()
