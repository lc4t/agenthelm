"""inbox brief 的确认模式：协议按 ask / digest / quiet 生成，体积有上限，命令行可被 shlex 拆开。"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import inbox_text  # noqa: E402
from inbox_budgets import LONG_PROJECT, LONG_RUNTIME, PROTOCOL_BYTES, SESSION  # noqa: E402

SCRIPT = RUNTIME / "opinion_manager.py"
ASK_SENTENCES = {"zh": "任务完成或即将完成", "en": "the task is done or nearly done"}


def protocol(language: str, mode: str, **options: object) -> str:
    return inbox_text.protocol(language, runtime=LONG_RUNTIME, project=LONG_PROJECT, lang=language, session=SESSION, mode=mode, **options)


class ConfirmModeTests(unittest.TestCase):
    def test_ask_mode_gates_presents_and_adopts_from_the_preview(self) -> None:
        for language in inbox_text.LANGUAGES:
            text = protocol(language, "ask")
            for needle in (f"inbox ask --session {SESSION}", "silent", "--apply --shown", "needs-confirmation", "previous_profile", "--apply --confirm", ASK_SENTENCES[language]):
                self.assertIn(needle, text, (language, needle))
            self.assertNotIn("undo", text)
            self.assertNotIn("--cooldown-hours", text, "defaults are left out of the command line")
            self.assertNotIn("--max-per-session", text)

    def test_digest_and_quiet_never_ask_at_task_completion(self) -> None:
        for language in inbox_text.LANGUAGES:
            for mode in ("digest", "quiet"):
                text = protocol(language, mode)
                self.assertNotIn(ASK_SENTENCES[language], text, (language, mode))
                self.assertNotIn("inbox gate", text, (language, mode))
                self.assertIn("--apply --shown", text)
            self.assertIn("--digest", protocol(language, "digest"))
            quiet = protocol(language, "quiet")
            self.assertNotIn("--digest", quiet)
            self.assertEqual(quiet.count("inbox ask"), 1, "quiet asks only when the user wants to see the candidates")
            self.assertIn(f"inbox ask --user-initiated --session {SESSION}", quiet)
            for mode in ("digest", "quiet"):
                self.assertNotIn("inbox present", protocol(language, mode), "the user-initiated ask records the shown snapshot itself")

    def test_skill_and_brief_require_explicit_acceptance_of_the_same_shown_candidates(self) -> None:
        skill = (RUNTIME.parent / "skills/opinion-manager/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("at task completion to confirm", skill)
        self.assertNotIn("任务完成时集中", skill)
        self.assertIn("inbox brief", skill)
        for language, phrase in (("zh", "已展示全文且用户明确采纳的同一候选"),
                                 ("en", "same candidates shown in full and explicitly accepted")):
            for text in [protocol(language, mode) for mode in ("ask", "digest", "quiet")] + ([skill] if language == "zh" else []):
                self.assertIn(phrase, text)
                self.assertLess(text.index("--apply --shown"), text.index("needs-confirmation"))
                self.assertIn("--apply --confirm <preview.confirmation_sha256>", text)

    def test_options_reach_the_ask_text(self) -> None:
        text = protocol("zh", "ask", cooldown=6, limit=2)
        self.assertIn("--cooldown-hours 6", text)
        self.assertIn("--max-per-session 2", text)

    def test_protocol_stays_within_its_size_guard_in_every_language_and_mode(self) -> None:
        for language in inbox_text.LANGUAGES:
            for mode in ("ask", "digest", "quiet"):
                for options in ({}, {"cooldown": 6, "limit": 2}):
                    with self.subTest(language=language, mode=mode, options=options):
                        size = len(protocol(language, mode, **options).encode("utf-8"))
                        self.assertLessEqual(size, PROTOCOL_BYTES[language], f"{size} bytes; the guard is in inbox_budgets.py")
        self.assertEqual(set(PROTOCOL_BYTES), set(inbox_text.LANGUAGES), "every language has a guard")

    def test_the_size_does_not_grow_with_the_path(self) -> None:
        short = inbox_text.protocol("zh", runtime="/r/om.py", project="/p", lang="zh", session=SESSION, mode="ask")
        long = protocol("zh", "ask")
        self.assertLessEqual(len(long.encode("utf-8")) - len(short.encode("utf-8")), 250, "paths appear in one command only")

    def test_no_command_argument_contains_square_brackets(self) -> None:
        for language in inbox_text.LANGUAGES:
            for mode in ("ask", "digest", "quiet"):
                for line in protocol(language, mode).splitlines():
                    if "python3" in line:
                        for command in line.split("python3")[1:]:
                            words = shlex.split("python3" + command.split("；")[0].split(";")[0])
                            self.assertFalse([word for word in words if "[" in word or "]" in word], (language, mode, line))


class BriefCommandTests(unittest.TestCase):
    def brief(self, *options: str) -> dict:
        with tempfile.TemporaryDirectory() as directory:
            done = subprocess.run([sys.executable, str(SCRIPT), "inbox", "brief", "--project", directory, "--session", SESSION, *options],
                                  capture_output=True, text=True, check=False, env={**os.environ, "AGENTHELM_LANG": "zh"})
        return json.loads(done.stdout) if done.returncode == 0 else {"error": done.stderr or done.stdout}

    def test_default_is_ask_and_modes_are_reported(self) -> None:
        self.assertEqual(self.brief()["mode"], "ask")
        self.assertIn("inbox ask", self.brief()["text"])
        for mode in ("digest", "quiet"):
            result = self.brief("--mode", mode)
            self.assertEqual(result["mode"], mode)
            self.assertNotIn("任务完成或即将完成", result["text"])

    def test_cooldown_and_limit_options_are_validated_and_used(self) -> None:
        self.assertIn("--cooldown-hours 6", self.brief("--cooldown-hours", "6", "--max-per-session", "2")["text"])
        self.assertIn("error", self.brief("--cooldown-hours", "-1"))
        self.assertIn("error", self.brief("--max-per-session", "0"))


if __name__ == "__main__":
    unittest.main()
