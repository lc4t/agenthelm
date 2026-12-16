"""No installs. Exercise the same update readbacks seen by the project maintenance screen."""
import contextlib
import io
import json
from types import SimpleNamespace
from unittest import mock

from test_assets import AssetTestCase
import project_cli as cli
import project_maintain as maintain
import project_real
import project_menu


class Updates(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.profile(None)
        self.host = mock.Mock(CheckError=RuntimeError)
        self.host.step_outcome_ok.return_value = True
        self.host.is_newer.return_value = False
        self.host.execute_steps.return_value = [
            {"client": "codex", "status": "applied", "output": "PRIVATE",
             "changes": [{"plugin": name, "target": "2.0.0", "before": "1.0.0", "after": "2.0.0"}
                         for name in ("one", "two")]}]
        self.host.run_check.return_value = {"ok": True, "plugins": [
            {"client": "codex", "plugin": name, "status": "current", "version": "2.0.0"} for name in ("one", "two")]}
        before = {"plugins": [{"client": "codex", "plugin": name, "status": "behind", "latest": "2.0.0"}
                              for name in ("one", "two")]}
        self.provider = SimpleNamespace(root=self.root, host=self.host, _report=before)

    def apply(self):
        step = maintain._step("update-plugins", "test")
        result = maintain._apply_step(self.provider, step, {})
        self.assertIs(self.host.execute_steps.call_args.kwargs["env"], self.host.current_env.return_value)
        self.assertNotIn("PRIVATE", str(result))
        return result

    def test_no_false_success_even_if_command_exited_zero(self):
        self.assertTrue(self.apply()["ok"])
        step = self.host.execute_steps.return_value[0]
        for state in ("failed", "blocked", "skipped", "partial", "unchanged", "not_run", "unavailable"):
            step["status"] = state
            self.assertFalse(self.apply()["ok"])
        step["status"] = "applied"
        step["changes"][1]["after"] = "1.1.0"
        result = self.apply()
        data = {"results": [result], "ok": result["ok"]}
        self.assertEqual(result["status"], "failed")
        self.assertTrue(cli.fix_failed(data))
        text = "\n".join(cli.render_apply(data))
        self.assertIn("1.1.0", text)
        self.assertNotIn("已处理", text)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            cli.emit("json", 1, "fix", data, [], False)
        self.assertFalse(json.loads(output.getvalue())["ok"])
        step["changes"].pop()
        self.assertFalse(self.apply()["ok"])

    def test_missing_readback_or_failed_check(self):
        after = self.host.run_check.return_value
        after["ok"] = False
        self.assertFalse(self.apply()["ok"])
        after["ok"] = True
        after["plugins"].pop()
        self.assertFalse(self.apply()["ok"])
        self.host.run_check.side_effect = OSError("PRIVATE")
        self.assertFalse(self.apply()["ok"])

    def test_check_enriches_report_without_running_update(self):
        self.provider.offline = True
        self.host.scaffold_report.return_value = self.host.machine_findings.return_value = None
        report = self.host.run_check.return_value
        report.update(latest={"source": {"cached": True}}, _latest={}, summary={"legacy_installs": 0},
                      content=[], opinion=[])
        self.host.add_diagnostics.side_effect = lambda env, root, result: result.update(
            capability_doctor={"ok": False, "issues": ["invalid"], "warnings": ["optional"]},
            diagnostics={"ok": True, "issues": []})
        findings = []
        with mock.patch.object(maintain, "_check_runtime"):
            maintain.check_updates(self.provider, findings, [])
        self.assertEqual([item["reason"] for item in findings], ["invalid", "optional"])
        self.host.execute_steps.assert_not_called()
        self.host.doctor.assert_not_called()

    def test_legacy_is_a_separate_migration_and_not_an_update_target(self):
        self.provider._report["plugins"].append({"client": "legacy", "plugin": "one", "status": "behind",
                                                 "latest": "2.0.0"})
        self.assertTrue(self.apply()["ok"])

    def test_read_only_diagnostics_and_old_host_fallback(self):
        report = {"plugins": [{"client": "claude", "status": "unknown"}], "summary": {"legacy_installs": 0},
                  "diagnostics": {"ok": None, "issues": []}}
        findings, ok = [], []
        maintain._plugin_findings(self.provider, object(), report, findings, ok)
        self.assertFalse(ok)
        self.assertEqual(findings[0]["id"], "diagnostics-unknown")
        self.host.doctor.assert_not_called()
        self.host.execute_steps.assert_not_called()
        del report["diagnostics"]
        self.host.doctor.return_value = {"issues": []}
        maintain._plugin_findings(self.provider, object(), report, [], [])
        self.host.doctor.assert_called_once()

    def test_read_only_finding_without_next_action(self):
        provider = mock.Mock()
        with mock.patch.object(cli, "header", return_value=[]), \
                mock.patch.object(cli, "render_health", return_value=([], [{"next": []}])), \
                mock.patch("builtins.input", side_effect=["1", ""]), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(project_menu.Back):
            project_menu.health_screen(provider)
        provider.apply_fix.assert_not_called()

    def test_self_managed_memory_partial_is_incomplete(self):
        provider = project_real.RealProvider(self.root, True)
        provider.profile["memory"] = {"provider": "project", "policy": "policy.json"}
        findings, ok = [], []
        with mock.patch.object(provider, "_run_memory_check", return_value=(self.root, {"status": "partial"})) as check:
            provider._check_memory(findings, ok)
        check.assert_called_once_with(startup_only=True)
        self.assertFalse(ok)
        self.assertEqual(findings[0]["id"], "memory")
