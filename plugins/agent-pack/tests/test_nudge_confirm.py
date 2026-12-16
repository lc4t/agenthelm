"""opinion.nudge.confirm 与 prompt_cooldown_hours：确认模式、跨会话冷却、gate 状态损坏时的静默。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))

import agent_pack_nudge as nudge  # noqa: E402
import agenthelm  # noqa: E402


def merged(**layer) -> dict:
    return nudge.merge_config(layer or None, None)[0]


class ConfirmTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name).resolve()
        self.home, self.project = base / "home", base / "project"
        self.home.mkdir()
        (self.project / ".opinion").mkdir(parents=True)
        isolated = {key: value for key, value in os.environ.items() if not key.startswith(("XDG_", "AGENTHELM_", "CLAUDE_", "CODEX_"))}
        patcher = mock.patch.dict(os.environ, {**isolated, "AGENTHELM_LANG": "zh"}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env = agenthelm.current_env(self.home)
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        (self.project / ".gitignore").write_text(".opinion/\n", encoding="utf-8")
        self.manager = RUNTIME / "agenthelm.py"

    def capture(self, title: str, session: str) -> None:
        done = subprocess.run([sys.executable, str(nudge.find_manager(agenthelm, self.env)), "inbox", "add", "--project", str(self.project),
                               "--title", title, "--text", f"{title}的完整规则", "--scope", "回答", "--quote", title, "--session", session],
                              capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(done.stdout)["ok"])

    def stop(self, session: str, config: dict | None = None, client: str = "claude", **extra):
        key = "conversation_id" if client == "cursor" else "session_id"
        payload = {key: session, "cwd": str(self.project), "last_assistant_message": "已完成修改", **extra}
        return nudge.stop(agenthelm, self.env, payload, client, self.project, config or merged())

    def start(self, config: dict, session: str = "s1") -> str:
        payload = {"session_id": session, "cwd": str(self.project), "source": "startup"}
        return nudge.session_start(agenthelm, self.env, payload, "claude", self.project, config)["hookSpecificOutput"]["additionalContext"]

    # -- configuration
    def test_defaults_and_valid_values(self) -> None:
        config = merged()
        self.assertEqual((config["confirm"], config["prompt_cooldown_hours"]), ("ask", 24))
        config = merged(confirm="digest", prompt_cooldown_hours=0)
        self.assertEqual((config["confirm"], config["prompt_cooldown_hours"]), ("digest", 0))

    def test_invalid_values_warn_and_fall_back(self) -> None:
        for layer in ({"confirm": "loud"}, {"confirm": 3}, {"prompt_cooldown_hours": -1}, {"prompt_cooldown_hours": True},
                      {"prompt_cooldown_hours": "24"}):
            with self.subTest(layer=layer):
                config, warnings = nudge.merge_config(layer, None)
                self.assertEqual((config["confirm"], config["prompt_cooldown_hours"]), ("ask", 24))
                self.assertEqual(len(warnings), 1)
                self.assertIn(next(iter(layer)), warnings[0])
        _, warnings = nudge.merge_config({"language": "en", "confirm": "loud"}, None)
        self.assertEqual(warnings, ["Project Profile opinion.nudge.confirm must be ask/digest/quiet; ignored"])

    def test_user_config_overrides_the_project_profile(self) -> None:
        config, warnings = nudge.merge_config({"confirm": "quiet"}, {"confirm": "digest", "prompt_cooldown_hours": 6})
        self.assertEqual((config["confirm"], config["prompt_cooldown_hours"], warnings), ("digest", 6, []))

    # -- session start passes the mode
    def test_session_start_injects_the_protocol_of_the_configured_mode(self) -> None:
        ask = self.start(merged(prompt_cooldown_hours=6, max_prompts_per_session=2))
        self.assertIn("inbox ask", ask)
        self.assertIn("--cooldown-hours 6", ask)
        self.assertIn("--max-per-session 2", ask)
        for mode in ("digest", "quiet"):
            text = self.start(merged(confirm=mode))
            self.assertNotIn("inbox gate", text, mode)
            self.assertNotIn("任务完成或即将完成", text, mode)
        self.assertIn("--digest", self.start(merged(confirm="digest")))

    # -- stop
    def test_digest_and_quiet_never_request_at_stop(self) -> None:
        self.capture("先给结论", "s1")
        for mode in ("digest", "quiet"):
            self.assertIsNone(self.stop("s1", merged(confirm=mode, stop_prompt="always")), mode)
        self.assertIsNotNone(self.stop("s1"))

    def test_cooldown_spans_sessions_of_the_same_project(self) -> None:
        self.capture("规则一", "s1")
        self.assertIsNotNone(self.stop("s1"))
        self.capture("规则二", "s2")
        self.assertIsNone(self.stop("s2"), "同项目第二个会话在冷却内不再请求")
        listing = subprocess.run([sys.executable, str(nudge.find_manager(agenthelm, self.env)), "inbox", "list", "--project", str(self.project),
                                  "--unpresented", "--session", "s2"], capture_output=True, text=True, check=True)
        self.assertEqual(len(json.loads(listing.stdout)["value"]), 1, "被冷却挡住的候选保持未展示")
        self.assertIsNotNone(self.stop("s2", merged(prompt_cooldown_hours=0)))

    def test_peek_does_not_record_when_nothing_is_requested(self) -> None:
        self.assertIsNone(self.stop("s1"))
        self.assertFalse((self.project / ".opinion" / "ask-state.json").exists())
        self.capture("规则一", "s1")
        self.assertIsNotNone(self.stop("s1"))
        state = json.loads((self.project / ".opinion" / "ask-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["sessions"]["s1"]["count"], 1)

    def test_a_damaged_gate_state_keeps_the_hook_silent(self) -> None:
        self.capture("规则一", "s1")
        (self.project / ".opinion" / "ask-state.json").write_text("{broken", encoding="utf-8")
        self.assertIsNone(self.stop("s1"))
        payload = {"session_id": "s1", "cwd": str(self.project), "last_assistant_message": "已完成修改"}
        import argparse
        arguments = argparse.Namespace(event="stop", client="claude", home=self.home)
        self.assertIsNone(nudge.run_hook(arguments, agenthelm, payload))

    def test_stop_behaviour_for_each_client_payload(self) -> None:
        self.capture("先给结论", "s1")
        claude = self.stop("s1", client="claude")
        self.assertEqual(claude["hookSpecificOutput"]["hookEventName"], "Stop")
        self.capture("用英文", "s2")
        self.assertIsNone(self.stop("s2", client="claude"), "冷却内")
        cooled = merged(prompt_cooldown_hours=0)
        codex = self.stop("s2", cooled, client="codex")
        self.assertEqual(codex["decision"], "block")
        self.capture("简短回答", "c1")
        self.assertIsNone(self.stop("c1", cooled, client="cursor"), "Cursor 的 stop_prompt 默认 off")
        enabled = merged(prompt_cooldown_hours=0, stop_prompt={"cursor": "on-completion"})
        self.assertEqual(list(self.stop("c1", enabled, client="cursor", status="completed")), ["followup_message"])
        self.assertIsNone(self.stop("c1", enabled, client="cursor", status="completed"), "每会话上限")

    # -- status
    def test_status_reads_without_writing_even_with_no_locks_or_read_only_files(self) -> None:
        self.capture("规则一", "s1")
        directory = self.project / ".opinion"
        (directory / ".inbox.lock").unlink()
        base = self.home.parent
        # Block open-for-write and transient filesystem operations in the parent and manager subprocesses.
        (base / "sitecustomize.py").write_text("""
import os, sys
def no_writes(event, args):
    writing = event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
    if writing or event in ("os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.chmod"):
        raise PermissionError("write during status")
sys.addaudithook(no_writes)
""", encoding="utf-8")
        def tree():
            return {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_ctime_ns, p.read_bytes() if p.is_file() else None)
                    for p in (base, *base.rglob("*"))}

        for locked in (False, True):
            if locked:
                for name in (".ask.lock", ".inbox.lock"):
                    (directory / name).write_bytes(b"keep")
                (directory / "ask-state.json").write_text('{"sessions": {}}', encoding="utf-8")
            for path in directory.iterdir():
                path.chmod(0o444)
            directory.chmod(0o555)
            try:
                before = tree()
                result = subprocess.run([sys.executable, str(self.manager), "nudge", "status", "--project", str(self.project), "--output", "json"],
                                        env={**os.environ, "HOME": str(self.home), "PYTHONPATH": str(base), "PYTHONDONTWRITEBYTECODE": "1"},
                                        text=True, capture_output=True, check=True, timeout=20)
                status = json.loads(result.stdout)
                self.assertEqual(status["summary"]["pending"], 1)
                self.assertTrue(status["ask_gate"]["allowed"])
                self.assertEqual(status["warnings"], [])
                self.assertEqual(tree(), before)
            finally:
                directory.chmod(0o755)

    def test_status_warns_on_damaged_gate_or_concurrent_change(self) -> None:
        import argparse
        self.capture("规则一", "s1")
        state = self.project / ".opinion/ask-state.json"
        state.write_text("{broken", encoding="utf-8")
        args = argparse.Namespace(home=self.home, project=self.project)
        damaged = nudge.status(args, agenthelm)
        self.assertNotIn("ask_gate", damaged)
        self.assertIn("ask-state.json", damaged["warnings"][0])
        state.unlink()
        collect = nudge.collect

        def changing(*arguments):
            old = collect(*arguments)
            self.capture("另一条", "s2")
            return old

        with mock.patch.object(nudge, "collect", changing):
            unstable = nudge.status(args, agenthelm)
        self.assertNotIn("summary", unstable)
        self.assertNotIn("ask_gate", unstable)
        self.assertIn("无法判断", unstable["warnings"][0])
        self.assertEqual(nudge.status(args, agenthelm)["summary"]["pending"], 2)

    def test_changed_listing_is_silent_and_does_not_spend_the_gate(self) -> None:
        self.capture("原文", "s1")
        run = nudge.run_manager

        def changing(manager, *args, **kwargs):
            result = run(manager, *args, **kwargs)
            if args[:2] == ("inbox", "list"):
                self.capture("另一条", "s1")
            return result

        with mock.patch.object(nudge, "run_manager", changing):
            self.assertIsNone(self.stop("s1"))
        self.assertFalse((self.project / ".opinion/ask-state.json").exists())
        request = self.stop("s1")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("原文的完整规则", request)
        self.assertIn("另一条的完整规则", request)

    def test_cursor_followups_do_not_prompt_again_or_mark_new_candidates(self) -> None:
        config = merged(stop_prompt={"cursor": "on-completion"}, prompt_cooldown_hours=0)
        self.capture("首条", "s1")
        first = self.stop("s1", config, client="cursor", status="completed")
        self.assertIn("--apply --shown", first["followup_message"])
        for extra in ("补充甲", "补充乙"):
            self.capture(extra, "s1")
            self.assertIsNone(self.stop("s1", config, client="cursor", status="completed"))
        data = json.loads((self.project / ".opinion/inbox.json").read_text(encoding="utf-8"))
        self.assertEqual([item["presented"] for item in data["candidates"].values()], [1, 0, 0])

    def test_status_shows_the_effective_mode_and_cooldown(self) -> None:
        config_file = self.home / ".config" / "agenthelm" / "config.json"
        config_file.parent.mkdir(parents=True)
        config_file.write_text(json.dumps({"nudge": {"confirm": "digest", "prompt_cooldown_hours": 6, "language": "en"}}), encoding="utf-8")
        done = subprocess.run([sys.executable, str(self.manager), "nudge", "status", "--project", str(self.project)], capture_output=True,
                              text=True, check=True, env={**os.environ, "HOME": str(self.home)})
        self.assertIn("Confirmation mode: digest", done.stdout)
        self.assertIn("6 hours", done.stdout)
        as_json = subprocess.run([sys.executable, str(self.manager), "nudge", "status", "--project", str(self.project), "--output", "json"],
                                 capture_output=True, text=True, check=False, env={**os.environ, "HOME": str(self.home)})
        if as_json.returncode == 0:
            self.assertEqual(json.loads(as_json.stdout)["config"]["confirm"], "digest")

    # -- session-start summary of the quiet and digest modes
    def start_output(self, config: dict, session: str = "s1") -> dict:
        payload = {"session_id": session, "cwd": str(self.project), "source": "startup"}
        return nudge.session_start(agenthelm, self.env, payload, "claude", self.project, config) or {}

    def test_quiet_and_digest_show_a_summary_line_from_one_pending_candidate(self) -> None:
        self.capture("规则一", "s1")
        for mode in ("quiet", "digest"):
            with self.subTest(mode=mode), mock.patch.object(nudge.time, "time", lambda: 1_000_000.0 + (0 if mode == "quiet" else 10**7)):
                output = self.start_output(merged(confirm=mode))
                self.assertEqual(output["systemMessage"], "[Opinion] 有 1 条候选等你确认，尚未生效。想处理时说“看候选”。")
                context = output["hookSpecificOutput"]["additionalContext"]
                self.assertIn("inbox ask --user-initiated", context)
                self.assertIn("adopt --apply --shown", context)
                self.assertNotIn("任务间隙", context)

    def test_the_summary_is_rate_limited_by_reminder_repeat_hours(self) -> None:
        self.capture("规则一", "s1")
        clock = [1_000_000.0]
        with mock.patch.object(nudge.time, "time", lambda: clock[0]):
            config = merged(confirm="quiet")
            self.assertIn("systemMessage", self.start_output(config))
            clock[0] += 23 * 3600
            self.assertNotIn("systemMessage", self.start_output(config, "s2"))
            clock[0] += 3600
            self.assertIn("systemMessage", self.start_output(config, "s3"))

    def test_nothing_pending_means_no_summary_and_ask_keeps_its_thresholds(self) -> None:
        for mode in ("quiet", "digest"):
            self.assertNotIn("systemMessage", self.start_output(merged(confirm=mode)), mode)
        self.capture("规则一", "s1")
        self.assertNotIn("systemMessage", self.start_output(merged(confirm="ask")), "one pending candidate stays below the ask threshold")
        self.assertIn("systemMessage", self.start_output(merged(confirm="ask", pending_threshold=1)))

    def test_ask_mode_reminder_text_is_unchanged(self) -> None:
        summary = {"pending": 6, "oldest_days": 0.0, "trial": 0}
        text = nudge.reminder_text(summary, merged())
        self.assertTrue(text.startswith("[Opinion] 有 6 条候选观点待确认"))
        self.assertIsNone(nudge.reminder_text({**summary, "pending": 4}, merged()))

    def test_status_shows_the_gate_and_the_quiet_summary(self) -> None:
        def run(*options: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(self.manager), "nudge", "status", "--project", str(self.project), *options],
                                  capture_output=True, text=True, check=True, env={**os.environ, "HOME": str(self.home)})
        self.capture("规则一", "s1")
        first = json.loads(run("--output", "json").stdout)
        self.assertEqual(first["ask_gate"], {"allowed": True, "reason": "ok", "last_allowed_at": None, "next_allowed_at": None, "suppressed": 0})
        self.assertIn("现在可以询问", run().stdout)
        manager = str(nudge.find_manager(agenthelm, self.env))
        for session in ("s1", "a2"):
            subprocess.run([sys.executable, manager, "inbox", "ask", "--project", str(self.project), "--session", session], capture_output=True, text=True, check=True)
        second = json.loads(run("--output", "json").stdout)["ask_gate"]
        self.assertEqual((second["allowed"], second["reason"], second["suppressed"]), (False, "cooldown", 1))
        self.assertIsNotNone(second["next_allowed_at"])
        self.assertIn("冷却中", run().stdout)
        self.assertIn("累计被节流 1 次", run().stdout)
        config_file = self.home / ".config" / "agenthelm" / "config.json"
        config_file.parent.mkdir(parents=True)
        config_file.write_text(json.dumps({"nudge": {"confirm": "quiet"}}), encoding="utf-8")
        self.assertIn("想处理时说“看候选”", run().stdout)

    def test_status_without_an_inbox_has_no_gate_and_creates_nothing(self) -> None:
        before = sorted(path.name for path in (self.project / ".opinion").iterdir())
        done = subprocess.run([sys.executable, str(self.manager), "nudge", "status", "--project", str(self.project), "--output", "json"],
                              capture_output=True, text=True, check=True, env={**os.environ, "HOME": str(self.home)})
        self.assertNotIn("ask_gate", json.loads(done.stdout))
        self.assertEqual(sorted(path.name for path in (self.project / ".opinion").iterdir()), before)


if __name__ == "__main__":
    unittest.main()
