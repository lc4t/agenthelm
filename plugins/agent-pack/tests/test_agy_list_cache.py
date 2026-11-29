"""One ``agy plugin list --json`` per run, and an unreadable list shown as unknown (#185).

The stub ``agy`` (``fixtures/clients/agy/bin/agy``) logs every call, so each test counts the list calls of one command.
A real client is never run.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "runtime"))

import agenthelm  # noqa: E402
import test_agy_client as agy  # noqa: E402
from test_agenthelm_reporting import write  # noqa: E402

INIT = TESTS.parents[1] / "agents-init/skills/agents-init/scripts/init_project.py"
WITH_INIT = {**agy.LATEST, "plugins": {"agent-pack": {"version": "2.0.0"}, "agents-init": {"version": "9.0.0"}}}
SECRET = "account-secret-marker"


class Cases(agy.Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.project = self.root / "notes"
        self.project.mkdir()
        done = subprocess.run([sys.executable, str(INIT), "--project", str(self.project), "--name", "Notes", "--project-type", "notes",
                               "--vcs", "none", "--stack", "markdown", "--runtime", "local", "--agent-cli", "none", "--no-entry",
                               "--apply", "--output", "json"], capture_output=True, text=True,
                              env={"HOME": str(self.home), "PATH": os.environ["PATH"], "AGENTHELM_LANG": "en"})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def lists(self) -> int:
        return sum(1 for line in self.called() if line.startswith("plugin list"))

    def broken(self, body: str) -> None:
        log = f"open({str(self.calls)!r}, 'a').write('plugin list --json\\n')"
        (self.bin / "agy").write_text(f"#!{sys.executable}\nimport sys\n{log}\n{body}\n")

    # (a) one read per run, also with project content
    def test_each_command_reads_the_list_once(self) -> None:
        self.install_old()
        write(self.latest_file, WITH_INIT)  # the project's agents-init content makes check and update look for the companion plugin
        project = ("--project", str(self.project))
        for args in (("check", "--no-project"), ("check", *project), ("check", "--no-project", "--client", "agy"),
                     ("install", "--source", str(self.source)),
                     ("update", "--no-project", "--source", str(self.source)), ("update", *project, "--source", str(self.source))):
            with self.subTest(args=args):
                before = self.lists()
                self.run_cli(*args)
                self.assertEqual(self.lists() - before, 1)

    def test_a_named_client_and_the_default_set_share_one_read(self) -> None:
        self.install_old()
        env = agenthelm.current_env(self.home)
        env.read_default_cli_state = True
        env.named_clients = frozenset({"agy"})
        agenthelm.installed_plugins(env, {"agent-pack"})
        agenthelm.installed_plugins(env, {"agents-init"})
        self.assertEqual(self.lists(), 1)

    # (b) a step that may have changed the client makes the next read fresh
    def test_apply_reads_the_state_after_the_step(self) -> None:
        self.install_old()
        code, payload = self.run_json("update", "--no-project", "--client", "agy", "--source", str(self.source), "--apply")
        self.assertEqual(code, 0, payload)
        step = [s for s in payload["steps"] if s["client"] == "agy"][-1]
        self.assertEqual((step["status"], step["before"], step["after"]), ("applied", "1.0.0", "2.0.0"))
        log = self.called()
        self.assertEqual(log[0], "plugin list --json")
        self.assertEqual(log[1:3], ["plugin uninstall agent-pack", f"plugin install {self.source / 'plugins/agent-pack'}"])
        self.assertEqual(log[3:], ["plugin list --json"])  # one fresh read after the step, none before it

    def test_install_apply_reports_the_new_version(self) -> None:
        code, payload = self.run_json("install", "--client", "agy", "--source", str(self.source), "--apply")
        self.assertEqual(code, 0, payload)
        step = [s for s in payload["steps"] if s["client"] == "agy"][-1]
        self.assertEqual((step["status"], step["before"], step["after"]), ("applied", None, "2.0.0"))

    def test_forget_drops_one_client_or_all(self) -> None:
        env = agenthelm.current_env(self.home)
        env.cli_list_cache.update({"agy": {"ok": False, "reason": "timeout"}, "codex": {"ok": True}})
        env.cli_read_failures["agy"] = "timeout"
        env.forget_cli_lists("agy")
        self.assertEqual((set(env.cli_list_cache), env.cli_read_failures), ({"codex"}, {}))
        env.forget_cli_lists()
        self.assertEqual(env.cli_list_cache, {})

    # (c) an unreadable list is unknown, never "not installed"
    def check_unknown(self, reason: str) -> None:
        code, report = self.run_json("check", "--no-project")
        diag = report["install_state"]["clients"]["agy"]
        self.assertEqual(diag["read_failure"], {"reason": reason})
        self.assertIsNone(diag["state"])
        self.assertIsNone(diag["next_command"])
        self.assertEqual(report["summary"]["install_state_unknown"], {"agy": reason})
        self.assertNotIn("agy", report["summary"]["install_states"])
        self.assertEqual([item for item in report["plugins"] if item["client"] == "agy"], [])
        self.assertEqual(code, 0)
        self.assertTrue(report["summary"]["up_to_date"])
        self.assertNotIn(SECRET, json.dumps(report))
        _code, text = self.run_text("check", "--no-project")
        line = next(item for item in text.splitlines() if "状态未知" in item)
        self.assertIn("Antigravity", line)
        self.assertNotIn("未安装", line)
        self.assertNotIn("install --client agy", text)
        self.assertNotIn(SECRET, text)
        self.assertEqual(self.lists(), 2)  # one read per run, two runs

    def test_a_failing_list_is_unknown(self) -> None:
        self.broken(f"sys.stdout.write('oops')\nsys.stderr.write('{SECRET} is not logged in\\n')\nraise SystemExit(1)")
        self.install_old()
        self.check_unknown("nonzero-exit")

    def test_output_that_is_not_json_is_unknown(self) -> None:
        self.broken(f"sys.stdout.write('please log in')\nsys.stderr.write('{SECRET}\\n')")
        self.check_unknown("unexpected-format")

    def test_the_english_text_names_the_reason_in_words(self) -> None:
        self.broken("raise SystemExit(1)")
        with mock.patch.dict(os.environ, {"AGENTHELM_LANG": "en"}):
            _code, out, err = self.run_cli("check", "--no-project", fmt="text")
        text = out + err
        self.assertIn("state unknown", text)
        self.assertIn("the command exited with a non-zero code", text)
        self.assertNotIn("not installed", text)

    def test_a_readable_list_keeps_the_report_unchanged(self) -> None:
        self.install_old()
        _code, report = self.run_json("check", "--no-project")
        self.assertNotIn("install_state_unknown", report["summary"])
        self.assertNotIn("read_failure", report["install_state"]["clients"]["agy"])
        self.assertEqual(report["summary"]["install_states"]["agy"], "marketplace")

    # (d) the hook never starts the client
    def test_a_hook_reads_nothing(self) -> None:
        self.install_old()
        self.run_cli("check", "--hook", "--project", str(self.project))
        self.assertEqual(self.called(), [])


if __name__ == "__main__":
    unittest.main()
