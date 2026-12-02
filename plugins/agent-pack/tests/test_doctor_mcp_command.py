"""``doctor`` hints, as advisory warnings only, at a stdio MCP command that is not on this machine's PATH (#73)."""
from __future__ import annotations

import os

os.environ["AGENTHELM_LANG"] = "zh"  # these tests assert the Chinese messages; tests/test_i18n*.py cover English

import contextlib
import io
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))

import agent_pack_config  # noqa: E402
from agent_pack_config import AGENT_PLUGIN_MCP_SCHEMA, doctor  # noqa: E402
from test_agent_pack_config import make_project, write_json  # noqa: E402

MARK = "本机 PATH 上未找到命令"
SECRET = "s3cr3t-value-0000"


class DoctorMcpCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "AGENT_PACK_TEST_ENV": SECRET})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)
        self.project = make_project(self.root / "project", "project")
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def servers(self, servers: dict) -> None:
        write_json(self.project / ".agents" / "mcp.json", {"$schema": AGENT_PLUGIN_MCP_SCHEMA, "mcpServers": servers})

    def tool(self, directory: Path, name: str) -> Path:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def run_doctor(self, path_dirs: list[Path]) -> dict:
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(str(item) for item in path_dirs)}):
            return doctor(self.project)

    def hits(self, result: dict) -> list[str]:
        return [item for item in result["warnings"] if MARK in item or "项目目录下未找到" in item]

    def test_command_on_path_is_silent(self) -> None:
        self.tool(self.bin, "present-tool")
        self.servers({"svc": {"type": "stdio", "command": "present-tool"}})
        result = self.run_doctor([self.bin])
        self.assertEqual(self.hits(result), [])
        self.assertTrue(result["ok"])

    def test_missing_command_warns_with_names_only_and_keeps_ok(self) -> None:
        self.servers({"svc": {"type": "stdio", "command": "absent-tool", "args": ["--flag"]}})
        result = self.run_doctor([self.bin])
        self.assertEqual(len(self.hits(result)), 1)
        text = json.dumps(result, ensure_ascii=False)
        self.assertIn("absent-tool", text)
        self.assertIn("svc", self.hits(result)[0])
        self.assertNotIn(SECRET, text)
        self.assertNotIn(str(self.root), self.hits(result)[0])
        self.assertEqual(result["issues"], [])
        self.assertTrue(result["ok"])

    def test_exit_code_unchanged_by_missing_command(self) -> None:
        self.servers({"svc": {"type": "stdio", "command": "absent-tool"}})
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"PATH": str(self.bin)}), contextlib.redirect_stdout(out):
            code = agent_pack_config.main(["--output", "json", "doctor", "--project", str(self.project)])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["ok"])

    def test_placeholder_command_is_skipped(self) -> None:
        self.servers({"a": {"type": "stdio", "command": "${TOOL_DIR}/run"},
                      "b": {"type": "stdio", "command": "${PLUGIN_ROOT}/bin/run"}})
        result = self.run_doctor([self.bin])
        self.assertEqual(self.hits(result), [])

    def test_relative_path_resolves_against_project(self) -> None:
        self.tool(self.project, "tools/present")
        (self.project / "tools" / "plain").write_text("x", encoding="utf-8")   # exists but not executable
        self.servers({"ok": {"type": "stdio", "command": "tools/present"},
                      "plain": {"type": "stdio", "command": "./tools/plain"},
                      "gone": {"type": "stdio", "command": "./tools/gone"}})
        result = self.run_doctor([self.bin])
        names = sorted(item.split(":")[0] for item in self.hits(result))
        self.assertEqual(names, ["MCP gone", "MCP plain"])
        self.assertTrue(result["ok"])

    def test_remote_mcp_is_not_checked(self) -> None:
        self.servers({"remote": {"type": "http", "url": "https://example.invalid/mcp"}})
        result = self.run_doctor([self.bin])
        self.assertEqual(self.hits(result), [])

    def test_launcher_is_checked_but_not_its_package(self) -> None:
        self.tool(self.bin, "npx")
        self.servers({"svc": {"type": "stdio", "command": "npx", "args": ["-y", "no-such-package-anywhere"]}})
        result = self.run_doctor([self.bin])
        self.assertEqual(self.hits(result), [])

    def test_no_client_no_mcp_project_output_has_no_new_text(self) -> None:
        self.servers({})
        result = self.run_doctor([self.bin])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(list(result), ["ok", "source", "counts", "issues", "warnings"])


if __name__ == "__main__":
    unittest.main()
