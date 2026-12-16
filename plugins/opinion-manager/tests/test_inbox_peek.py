"""#213: compare the entire project and reject write attempts, including opens of existing locks."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inbox import InboxBase, cli  # noqa: E402
import inbox  # noqa: E402


def tree(root: Path) -> dict:
    def entry(path):
        info = path.lstat()
        return (info.st_ino, info.st_mode, info.st_mtime_ns, info.st_ctime_ns,
                path.readlink() if path.is_symlink() else path.read_bytes() if path.is_file() else None)

    return {str(path.relative_to(root)): entry(path) for path in [root, *root.rglob("*")]}


class PeekTests(InboxBase):
    def peek(self, action):
        return self.run_action(action, session="s", cooldown_hours=24, max_per_session=1, peek=True)

    def check_pair(self, gate_reason, ask_reason):
        before = tree(self.root)
        original = io.open

        def reading(file, mode="r", *args, **kwargs):
            self.assertFalse(set(mode) & set("wax+"), (file, mode))
            return original(file, mode, *args, **kwargs)

        with mock.patch("io.open", reading), mock.patch("os.mkdir", side_effect=AssertionError("mkdir")), \
                mock.patch("os.replace", side_effect=AssertionError("replace")), mock.patch("os.unlink", side_effect=AssertionError("unlink")):
            for action, reason in (("gate", gate_reason), ("ask", ask_reason)):
                with self.subTest(action=action, reason=reason):
                    result = self.peek(action)
                    self.assertEqual((result["reason"], result["recorded"]), (reason, False))
                    self.assertEqual(tree(self.root), before)

    def test_empty_existing_lockless_locked_and_read_only(self):
        self.check_pair("ok", "nothing")
        directory = self.root / ".opinion"
        directory.mkdir()
        self.check_pair("ok", "nothing")
        identity = self.add(session="s")["id"]
        (directory / ".inbox.lock").unlink()
        self.check_pair("ok", "ok")
        self.assertEqual(self.peek("ask")["ids"], [identity])
        state = self.root / inbox.ASK_STATE
        state.write_text(json.dumps({"sessions": {"s": {"count": 1}}}), encoding="utf-8")
        self.check_pair("session_limit", "session_limit")
        state.unlink()
        for name in (".inbox.lock", ".ask.lock"):
            (directory / name).write_bytes(b"keep")
        for path in directory.iterdir():
            path.chmod(0o444)
        directory.chmod(0o555)
        try:
            self.check_pair("ok", "ok")
            for action in ("ask", "gate"):
                code, result = cli(action, "--project", str(self.root), "--peek")
                self.assertEqual((code, result["allowed"]), (0, True))
        finally:
            directory.chmod(0o755)
        self.assertNotIn("shown", inbox.load(self.root)["candidates"][identity])
        self.assertFalse(state.exists())

    def test_broken_state_is_never_an_allow_or_repaired_by_peek(self):
        self.add()
        state = self.root / inbox.ASK_STATE
        for value in ("{", '{"sessions": {}, "last_allowed_at": "?"}', '{"sessions":{"s":{"count":-1}}}',
                      '{"sessions":{}, "suppressed":1}'):
            state.write_text(value, encoding="utf-8")
            before = tree(self.root)
            for action in ("gate", "ask"):
                code, result = cli(action, "--project", str(self.root), "--peek", "--session", "s")
                self.assertEqual((code, result["ok"]), (2, False))
                self.assertEqual(tree(self.root), before)
        state.unlink()
        (state.parent / ".ask.lock").symlink_to(self.root / inbox.STORE)
        before = tree(self.root)
        for action in ("gate", "ask"):
            with self.assertRaises(inbox.InboxError):
                self.peek(action)
        self.assertEqual(tree(self.root), before)

    def test_first_writer_between_reads_invalidates_the_result(self):
        identity = self.add(session="s")["id"]
        read = inbox.read_ask_state

        def interleave(path):
            old = read(path)
            code, result = cli("ask", "--project", str(self.root), "--session", "s")
            self.assertEqual((code, result["presented"]), (0, [identity]))
            return old

        with mock.patch.object(inbox, "read_ask_state", interleave), self.assertRaises(inbox.InboxError):
            self.peek("ask")
        self.check_pair("session_limit", "session_limit")

    def test_peek_during_two_replacements_reports_busy_then_recovers(self):
        self.add(session="s")
        save = inbox.save

        def between(root, data):
            self.assertTrue((root / inbox.ASK_STATE).exists())
            before = tree(root)
            self.assertEqual(next(iter(inbox.load(root)["candidates"].values()))["presented"], 0)
            for action in ("gate", "ask"):
                code, result = cli(action, "--project", str(root), "--peek", "--lang", "en")
                self.assertEqual((code, result["ok"]), (2, False))
                self.assertIn("Retry", result["error"])
            self.assertEqual(tree(root), before)
            save(root, data)

        with mock.patch.object(inbox, "save", between):
            self.run_action("ask", session="s", peek=False, cooldown_hours=24, max_per_session=1)
        self.check_pair("session_limit", "session_limit")

    def test_second_replace_failure_restores_missing_and_existing_throttle(self):
        self.add(session="s")
        state = self.root / inbox.ASK_STATE
        original = (self.root / inbox.STORE).read_bytes()
        for previous in (None, b'{"sessions": {}}'):
            if previous is not None:
                state.write_bytes(previous)
            with mock.patch.object(inbox, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
                self.run_action("ask", session="s", peek=False, cooldown_hours=24, max_per_session=1)
            self.assertEqual(state.read_bytes() if state.exists() else None, previous)
            self.assertEqual((self.root / inbox.STORE).read_bytes(), original)
            self.check_pair("ok", "ok")

    def test_failed_replace_releases_both_locks_and_preserves_input(self):
        self.add(session="s")
        before = (self.root / inbox.STORE).read_bytes()
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.run_action("ask", session="s", peek=False, cooldown_hours=24, max_per_session=1)
        self.assertEqual((self.root / inbox.STORE).read_bytes(), before)
        self.assertFalse(list((self.root / ".opinion").glob(".inbox-*")))
        self.check_pair("ok", "ok")
        self.assertTrue(self.run_action("ask", session="s", peek=False, cooldown_hours=24, max_per_session=1)["recorded"])


if __name__ == "__main__":
    unittest.main()
