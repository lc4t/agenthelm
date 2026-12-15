"""Explicit check diagnostics, script compatibility and the session hook boundary."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import agenthelm
import agenthelm_diagnostics as extra
import agent_pack_config as config
from test_agenthelm_reporting import Base, LATEST, write


DOCTOR_DEPRECATIONS = [{"id": "agenthelm-doctor", "since": "7.0.0", "removal": None, "use": "agenthelm check"}]
NOTICE = {"zh": "自 7.0.0 起弃用，移除版本未定", "en": "deprecated since 7.0.0. No removal version has been set."}


class CheckDiagnostics(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.home)}))
        os.environ.pop("XDG_CONFIG_HOME", None)
        self.project = self.root / "project"
        self.project.mkdir()
        self.profile = self.project / agenthelm.PROFILE_FILE

    def command(self, *args):
        return subprocess.run([sys.executable, agenthelm.__file__, *args, "--latest", str(self.latest_file),
                               "--no-project"], text=True, capture_output=True, cwd=self.project, timeout=10)

    def test_clean_check_and_alias_stdout_internal_and_external(self):
        self.stub("codex")
        report = agenthelm.run_check(agenthelm.current_env(self.home), None, latest_source=str(self.latest_file))
        code, text = self.run_text("check", "--no-project", "--strict")
        self.assertEqual((code, text), (0, agenthelm.render_text(report) + agenthelm.client_hint_text(agenthelm.current_env(self.home), report)))
        _, checked = self.run_json("check", "--no-project")
        self.assertEqual(checked["diagnostics"], {"ok": True, "issues": [], "legacy": [], "last_hook_error": None})
        self.assertNotIn("capability_doctor", checked)
        self.assertNotIn("deprecations", checked)
        for language, marker in NOTICE.items():
            with self.subTest(language=language), mock.patch.dict(os.environ, AGENTHELM_LANG=language):
                old, out, err = self.run_cli("doctor", "--no-project", fmt="text")
                live = self.command("doctor")
                self.assertEqual((old, out, err), (live.returncode, live.stdout, ""))
                self.assertEqual(len(live.stderr.splitlines()), 1)
                self.assertIn(marker, live.stderr)
                self.assertIn("agenthelm check", live.stderr)
                self.assertIn("diagnostics", live.stderr)
                live_json = self.command("doctor", "--output", "json")
                self.assertEqual(live_json.stderr, "")
                result = json.loads(live_json.stdout)
                self.assertEqual(live_json.returncode, 0)
                self.assertEqual(result.pop("deprecations"), DOCTOR_DEPRECATIONS)
                self.assertEqual(result, self.run_json("doctor", "--no-project")[1])

    def test_deprecation_start_stays_fixed_across_runtime_labels(self):
        # Simulate a packaged runtime without generating a release or touching the checkout's manifests.
        self.stub("codex")
        package = self.root / "package"
        root = package / "runtime"
        runtime = root / "plugins/agent-pack/runtime"
        shutil.copytree(Path(agenthelm.__file__).parent, runtime, ignore=shutil.ignore_patterns("__pycache__"))
        for label in ("7.0.0-rc.1", "7.0.0", "7.1.0"):
            with self.subTest(label=label):
                write(root / "index.json", {"plugin": {"version": label.split("-")[0]}})
                write(package / "package.json", {"name": "@sakanano-moe/agenthelm", "version": label})
                command = [sys.executable, runtime / "agenthelm.py"]
                version = subprocess.run([*command, "--version"], text=True, capture_output=True, check=True, timeout=10)
                self.assertEqual(version.stdout.strip(), f"agenthelm {label}")
                result = subprocess.run([*command, "doctor", "--latest", self.latest_file, "--no-project", "--output", "json"],
                                        text=True, capture_output=True, check=True, timeout=10)
                self.assertEqual(result.stderr, "")
                self.assertEqual(json.loads(result.stdout)["deprecations"], DOCTOR_DEPRECATIONS)

    def test_all_five_issues_no_summary_change_and_no_double_reporting(self):
        self.claude_plugin("2.0.0")
        self.codex_plugin("3.0.0")
        write(self.home / ".agents/plugins/plugins/agent-pack/plugin.json", {"name": "agent-pack", "version": "1.0.0"})
        write(self.latest_file, {**LATEST, "plugins": {**LATEST["plugins"], "opinion-manager": {"version": "1.0.0"}}})
        self.config({"update_check": False})
        agenthelm.record_hook_error(agenthelm.current_env(self.home), "nudge", ValueError("failure"))
        old, original = self.run_json("doctor", "--no-project")
        code, checked = self.run_json("check", "--no-project", "--strict")
        self.assertEqual(old, 1)
        self.assertEqual(code, int(not original["summary"]["up_to_date"]))
        self.assertEqual(checked["summary"], original.pop("summary"))
        self.assertEqual(checked["diagnostics"], original)
        self.assertEqual({r["issue"] for r in original["issues"]},
                         {"duplicate", "version-skew", "incomplete", "update-check-disabled", "hook-error"})
        old_text = self.run_text("doctor", "--no-project")[1]
        live = self.command("doctor")
        self.assertEqual((live.returncode, live.stdout), (1, old_text))
        self.assertEqual(len(live.stderr.splitlines()), 1)
        live_json = self.command("doctor", "--output", "json")
        self.assertEqual((live_json.returncode, live_json.stderr), (1, ""))
        self.assertEqual(json.loads(live_json.stdout)["deprecations"], DOCTOR_DEPRECATIONS)
        text = self.run_text("check", "--no-project")[1]
        self.assertEqual(text.count("[提示·hook-error]"), 1)
        self.assertNotIn("[问题·incomplete]", text)
        self.assertIn("[问题·version-skew]", text)

    def test_advisories_and_unreadable_legacy_do_not_fail_strict(self):
        self.config({"update_check": False})
        agenthelm.record_hook_error(agenthelm.current_env(self.home), "check", RuntimeError("TOKEN=PRIVATE"))
        code, report = self.run_json("check", "--no-project", "--strict")
        self.assertEqual(code, 0)
        self.assertTrue(report["diagnostics"]["ok"])
        self.assertNotIn("PRIVATE", json.dumps(report))
        with mock.patch.object(agenthelm, "legacy_artifacts", side_effect=OSError()):
            code, report = self.run_json("check", "--no-project", "--strict")
            self.assertEqual(code, 0)
            self.assertIsNone(report["diagnostics"]["ok"])

    def test_capability_only_when_declared_and_no_client_probe(self):
        args = ("check", "--project", str(self.project), "--client", "codex")
        for profile in ({}, {"schema_version": "1.0"}, {"schema_version": "1.0", "capabilities": None}):
            write(self.profile, profile)
            self.assertNotIn("capability_doctor", self.run_json(*args)[1])
        write(self.profile, {"schema_version": "1.0", "capabilities": {}})
        with mock.patch.object(config, "doctor", side_effect=ValueError("PRIVATE")) as call:
            self.assertNotIn("capability_doctor", self.run_json(*args)[1])
            call.assert_called_once_with(self.project, clients=[])
        with mock.patch.object(config, "_cli_doctor") as probe:
            data = self.run_json(*args)[1]["capability_doctor"]
            probe.assert_not_called()
        self.assertEqual(data, {"ok": True, "issues": [], "warnings": []})
        hints = extra.capability_doctor(self.project, static_missing=("no-such-tool", "token=PRIVATE"))
        self.assertTrue(hints["ok"])
        self.assertEqual(len(hints["warnings"]), 1)
        self.assertIn("no-such-tool", hints["warnings"][0])

    def test_path_and_credential_file_diagnostics_use_names_only(self):
        args = ("check", "--project", str(self.project), "--client", "codex")
        write(self.profile, {"schema_version": "1.0", "capabilities": {"credential_env_file": "user:test"}})
        write(self.project / ".agents/mcp.json", {"mcpServers": {"local": {"type": "stdio", "command": "missing-tool",
              "args": ["PRIVATE"], "env": {"SERVICE_KEY": "${SERVICE_KEY}"}}}})
        file = self.home / ".config/agenthelm/credentials/test"
        write(file, "OTHER_KEY=PRIVATE\n")
        file.parent.chmod(0o700)
        for mode, expected in ((0o644, "0600"), (0o600, "missing key: SERVICE_KEY")):
            file.chmod(mode)
            code, report = self.run_json(*args)
            self.assertEqual(code, 0)
            result = report["capability_doctor"]
            self.assertFalse(result["ok"])
            self.assertIn(expected, str(result["issues"]))
            self.assertIn("missing-tool", str(result["warnings"]))
            text = self.run_text(*args)[1]
            self.assertIn(expected, text)
            self.assertNotIn("PRIVATE", text + json.dumps(report))
        file.write_text("SERVICE_KEY=PRIVATE\n")
        text = self.run_text(*args)[1]
        self.assertIn(f"{agenthelm.CLI} check --client codex", text)
        self.assertIn("missing mcp local", text)
        self.assertTrue(self.run_json(*args)[1]["capability_doctor"]["ok"])
        self.assertFalse(self.called())

    def test_hook_does_not_enter_either_diagnostic_path(self):
        write(self.profile, {"schema_version": "1.0", "capabilities": {}})
        with mock.patch.object(agenthelm, "doctor") as alias, mock.patch.object(config, "doctor") as capability:
            self.run_cli("check", "--project", str(self.project), "--hook")
            report = agenthelm.run_check(agenthelm.current_env(self.home), self.project, hook_mode=True, migrate_hint=True,
                                         latest_source=str(self.latest_file))
            self.assertTrue({"diagnostics", "capability_doctor", "deprecations"}.isdisjoint(report))
            alias.assert_not_called()
            capability.assert_not_called()

    def test_failed_legacy_invocation_preserves_error_code_and_channel(self):
        self.latest_file.write_text("{")
        for language, marker in NOTICE.items():
            with self.subTest(language=language), mock.patch.dict(os.environ, AGENTHELM_LANG=language):
                result = self.command("doctor", "--output", "json")
                self.assertEqual((result.returncode, result.stderr), (2, ""))
                payload = json.loads(result.stdout)
                self.assertEqual(payload.pop("deprecations"), DOCTOR_DEPRECATIONS)
                self.assertEqual(payload, self.run_json("doctor", "--no-project")[1])
                result = self.command("doctor")
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertEqual(result.stderr.count("agenthelm check"), 1)
                self.assertIn(marker, result.stderr.splitlines()[-1])
