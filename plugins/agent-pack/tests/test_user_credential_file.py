"""#67: ``credential_env_file: "user:<name>"`` and the launcher's inject-by-reference. Placeholder values only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "runtime"))

from test_agent_pack_config import make_project, write_json  # noqa: E402
from agent_pack_config import (  # noqa: E402
    AGENT_PLUGIN_MCP_SCHEMA, PROJECT_PROFILE_NAMESPACE, AgentPackError, doctor, load_project_layout, sync_project,
)

LAUNCHER = TESTS.parent / "runtime" / "mcp_env_launcher.py"
# Stub MCP: prints the names of the SERVICE_/OTHER_ variables it can see, and one value-free marker.
PRINT_ENV = "import os; print(','.join(sorted(k for k in os.environ if k.startswith(('SERVICE_', 'OTHER_')))))"
VALUES = ("value-1", "value-2")


class UserCredentialBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("XDG_CONFIG_HOME", None)
        self.creds = self.home / ".config" / "agenthelm" / "credentials"

    def credential(self, name: str = "shared", text: str = "SERVICE_KEY=value-1\nOTHER_KEY=value-2\n",
                   mode: int = 0o600, dir_mode: int = 0o700) -> Path:
        self.creds.mkdir(parents=True, exist_ok=True)
        self.creds.chmod(dir_mode)
        path = self.creds / name
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return path

    def project(self, reference: str) -> Path:
        self._count = getattr(self, "_count", 0) + 1
        project = make_project(self.base / f"project{self._count}", "source-project")
        profile_path = project / ".agents" / PROJECT_PROFILE_NAMESPACE / "project.json"
        profile = json.loads(profile_path.read_text())
        profile["capabilities"]["credential_env_file"] = reference
        write_json(profile_path, profile)
        write_json(project / ".agents" / "mcp.json", {
            "$schema": AGENT_PLUGIN_MCP_SCHEMA,
            "mcpServers": {"svc": {"type": "stdio", "command": "node", "env": {"SERVICE_KEY": "${SERVICE_KEY}"}}},
        })
        return project


class NameAndPathTests(UserCredentialBase):
    def test_invalid_names_are_rejected(self) -> None:
        for name in ("../x", "a/b", "/etc/passwd", "", "..", ".", "a..b", "a b", "a\\b", "x\nY", "n" * 129, "~/x", "é"):
            with self.subTest(name=name):
                with self.assertRaises(AgentPackError) as caught:
                    load_project_layout(self.project("user:" + name))
                self.assertIn("user name is invalid", str(caught.exception))

    def test_valid_name_resolves_under_fixed_root(self) -> None:
        layout = load_project_layout(self.project("user:team-1.shared_a"))
        self.assertEqual(layout.credential_env_file, self.creds / "team-1.shared_a")
        self.assertEqual(layout.credential_user_name, "team-1.shared_a")

    def test_xdg_config_home_is_honoured(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.base / "xdg")}):
            layout = load_project_layout(self.project("user:shared"))
        self.assertEqual(layout.credential_env_file, self.base / "xdg" / "agenthelm" / "credentials" / "shared")

    def test_project_file_is_unchanged(self) -> None:
        layout = load_project_layout(self.project(".env"))
        self.assertIsNone(layout.credential_user_name)
        self.assertEqual(layout.credential_env_file, layout.root / ".env")


class DoctorTests(UserCredentialBase):
    def issues(self) -> list[str]:
        return doctor(self.project("user:shared"))["issues"]

    def test_good_file_passes(self) -> None:
        self.credential()
        self.assertEqual(self.issues(), [])

    def test_missing_file(self) -> None:
        issues = self.issues()
        self.assertEqual(len(issues), 1)
        self.assertIn("user:shared", issues[0])
        self.assertNotIn(str(self.home), issues[0])

    def test_symlink_is_rejected(self) -> None:
        real = self.credential("real")
        (self.creds / "shared").symlink_to(real)
        issues = self.issues()
        self.assertTrue(any("user:shared" in i and "unsafe" in i for i in issues), issues)

    def test_symlink_pointing_outside_is_rejected(self) -> None:
        outside = self.base / "outside"
        outside.write_text("SERVICE_KEY=value-1\n")
        outside.chmod(0o600)
        self.creds.mkdir(parents=True)
        (self.creds / "shared").symlink_to(outside)
        self.assertTrue(any("unsafe" in i for i in self.issues()))

    def test_loose_permissions_are_rejected(self) -> None:
        for mode in (0o644, 0o640, 0o604, 0o660):
            with self.subTest(mode=oct(mode)):
                self.credential(mode=mode)
                issues = self.issues()
                self.assertTrue(any("0600" in i and "user:shared" in i for i in issues), issues)

    def test_directory_writable_by_group_or_others_is_rejected(self) -> None:
        for dir_mode in (0o770, 0o707, 0o777):
            with self.subTest(mode=oct(dir_mode)):
                self.credential(dir_mode=dir_mode)
                self.assertTrue(any("not writable" in i for i in self.issues()))
        self.credential(dir_mode=0o755)  # readable by others is allowed: it lists names only
        self.assertEqual(self.issues(), [])

    def test_directory_that_is_a_symlink_is_allowed_when_target_is_safe(self) -> None:
        real = self.base / "dotfiles"
        real.mkdir(mode=0o700)
        self.creds.parent.mkdir(parents=True)
        self.creds.symlink_to(real)
        (real / "shared").write_text("SERVICE_KEY=value-1\n")
        (real / "shared").chmod(0o600)
        self.assertEqual(self.issues(), [])

    def test_missing_key_reports_the_name_only(self) -> None:
        self.credential(text="OTHER_KEY=value-2\n")
        issues = self.issues()
        self.assertEqual(issues, ["credential env file missing key: SERVICE_KEY"])

    def test_no_output_contains_a_value(self) -> None:
        for kwargs in ({}, {"mode": 0o644}, {"text": "OTHER_KEY=value-2\n"}, {"name": "real"}):
            with self.subTest(kwargs=kwargs):
                self.credential(**kwargs)
                text = json.dumps(self.issues())
                for value in VALUES:
                    self.assertNotIn(value, text)


class SyncTests(UserCredentialBase):
    def test_sync_writes_reference_and_no_value(self) -> None:
        self.credential()
        project = self.project("user:shared")
        result = sync_project(project, "claude", home=self.home, apply=True)
        self.assertTrue(result["ok"], result)
        written = "".join(p.read_text(errors="ignore") for p in self.home.rglob("*") if p.is_file() and ".config" not in p.parts)
        for value in VALUES:
            self.assertNotIn(value, written)
        launched = [p for p in self.home.rglob("mcp.json") if "--env-file" in p.read_text()]
        self.assertTrue(launched)
        for path in launched:
            self.assertIn("--only-referenced", json.loads(path.read_text())["mcpServers"]["svc"]["args"])

    def test_project_file_sync_has_no_only_referenced_flag(self) -> None:
        project = self.project(".env")
        (project / ".env").write_text("SERVICE_KEY=value-1\n")
        (project / ".env").chmod(0o600)
        sync_project(project, "claude", home=self.home, apply=True)
        launched = [p for p in self.home.rglob("mcp.json") if "--env-file" in p.read_text()]
        self.assertTrue(launched)
        for path in launched:
            self.assertNotIn("--only-referenced", json.loads(path.read_text())["mcpServers"]["svc"]["args"])

    def test_sync_blocks_on_unsafe_file_without_value(self) -> None:
        self.credential(mode=0o644)
        with self.assertRaises(AgentPackError) as caught:
            sync_project(self.project("user:shared"), "claude", home=self.home, apply=True)
        message = str(caught.exception)
        self.assertIn("user:shared", message)
        for value in VALUES:
            self.assertNotIn(value, message)


class LauncherInjectionTests(UserCredentialBase):
    def run_launcher(self, env_file: Path, config: dict, *flags: str) -> subprocess.CompletedProcess:
        config_path = self.base / "config.json"
        config_path.write_text(json.dumps(config))
        environment = {k: v for k, v in os.environ.items() if not k.startswith(("SERVICE_", "OTHER_"))}
        return subprocess.run([sys.executable, str(LAUNCHER), "--env-file", str(env_file), "--config", str(config_path), *flags],
                              capture_output=True, text=True, env=environment, check=False)

    def config(self, **extra) -> dict:
        return {"type": "stdio", "command": sys.executable, "args": ["-c", PRINT_ENV],
                "env": {"SERVICE_KEY": "${SERVICE_KEY}"}, **extra}

    def test_only_referenced_keys_reach_the_child(self) -> None:
        path = self.credential()
        result = self.run_launcher(path, self.config(), "--only-referenced")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SERVICE_KEY")

    def test_without_the_flag_the_whole_file_still_reaches_the_child(self) -> None:
        path = self.credential()
        result = self.run_launcher(path, self.config())
        self.assertEqual(result.stdout.strip(), "OTHER_KEY,SERVICE_KEY")

    def test_reference_in_args_counts(self) -> None:
        path = self.credential()
        config = self.config(env={})
        config["args"] = ["-c", PRINT_ENV, "${OTHER_KEY}"]
        result = self.run_launcher(path, config, "--only-referenced")
        self.assertEqual(result.stdout.strip(), "OTHER_KEY")

    def test_missing_referenced_key_fails_by_name(self) -> None:
        path = self.credential(text="OTHER_KEY=value-2\n")
        result = self.run_launcher(path, self.config(), "--only-referenced")
        self.assertEqual(result.returncode, 2)
        self.assertIn("missing key: SERVICE_KEY", result.stderr)
        for value in VALUES:
            self.assertNotIn(value, result.stderr + result.stdout)

    def test_launcher_rechecks_mode_and_symlink_without_leaking(self) -> None:
        path = self.credential(mode=0o644)
        result = self.run_launcher(path, self.config(), "--only-referenced")
        self.assertEqual(result.returncode, 2)
        self.assertIn("0600", result.stderr)
        self.assertNotIn("value-", result.stderr)
        path.chmod(0o600)
        link = self.base / "link"
        link.symlink_to(path)
        result = self.run_launcher(link, self.config(), "--only-referenced")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unsafe", result.stderr)
        self.assertNotIn("value-", result.stderr)

    def test_reserved_names_are_never_taken_from_the_file(self) -> None:
        path = self.credential(text="PLUGIN_ROOT=value-1\nSERVICE_KEY=value-2\n")
        config = self.config()
        config["args"] = ["-c", "import sys; print(sys.argv[1])", "${PLUGIN_ROOT}"]
        result = self.run_launcher(path, config, "--only-referenced")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("value-1", result.stdout)


if __name__ == "__main__":
    unittest.main()
