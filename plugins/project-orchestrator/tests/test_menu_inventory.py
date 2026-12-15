"""D1: no real clients, home, servers or network, including the pseudo-terminal."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from unittest import mock, skipIf

from test_assets import AssetTestCase, assets, write
from test_project_cli import drive
import project_inventory as inventory
import project_menu as menu

PACK = Path(__file__).resolve().parents[2] / "agent-pack/runtime"
sys.path.insert(0, str(PACK))
import agenthelm
import agent_pack_control as control
import agent_pack_capability_probe as probe


class InventoryMenu(AssetTestCase):
    def setUp(self):
        super().setUp()
        base = self.root.resolve()
        self.a, self.b = self.projects = [base / "A/app", base / "B/app"]
        self.home = base / "home"
        self.home.mkdir()
        self.executable = write(base / "server", f"#!{sys.executable} -I\nraise AssertionError\n")
        self.executable.chmod(0o700)
        self.marker = base / "started"
        for cmd in ("claude", "codex", "cursor", "agy", "gemini", "item-tool", "git", "server"):
            write(base / "bin" / cmd, f'#!/bin/sh\necho called >> "{self.marker}"\n').chmod(0o700)
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(base / "bin"),
                          "AGENTHELM_LANG": "en", "PYTHONDONTWRITEBYTECODE": "1"}, clear=True))
        for root in self.projects:
            write(root / ".claude/skills/writer/SKILL.md", "---\nname: writer\ndescription: Example\n---\nPRIVATE_TEXT")
            write(root / ".mcp.json", json.dumps({"mcpServers": {"docs": {"command": str(self.executable)}}}))
            write(root / ".cursor/mcp.json", '{"mcpServers":{"docs":{"command":"server","env":{"KEY":"PRIVATE_TEXT"}}}}')
            write(root / ".codex/config.toml", '[mcp_servers.docs]\ncommand="server"\n')
            write(root / "OPINION.md", "## User-defined rules\n- **PRIVATE_TEXT** (Applies to: writing): "
                                      "PRIVATE_TEXT [route skill=writer when=after]\n")
        self.pid = control.core.project_id(self.b)
        self.local = self.b / ".claude/settings.local.json"
        self.cli = [sys.executable, str(PACK / "agenthelm.py"), "project", "--project", str(self.a), "extensions"]

    def tearDown(self):
        self.assertFalse(self.marker.exists())

    def snapshot(self, kind="mcps", client="claude"):
        report = inventory.refresh(agenthelm, self.projects)
        row = next(r for r in report[kind] if r["project_id"] == self.pid and r["client"] == client)
        return report, row

    def invoke(self, fn, *args, inputs=()):
        with mock.patch("builtins.input", side_effect=inputs), contextlib.redirect_stdout(io.StringIO()) as out:
            fn(*args)
        self.assertNotIn("PRIVATE_TEXT", out.getvalue())
        return out.getvalue()

    def test_plain_and_profile_no_programs(self):
        for command in ("list", "static"):
            p = subprocess.run([*self.cli, command, "--output=json"], capture_output=True, text=True, cwd=self.a)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(json.loads(p.stdout)["ok"])
            self.assertNotIn("PRIVATE_TEXT", p.stdout)
        self.assertFalse((self.a / assets.PROFILE).exists())
        write(self.b / assets.PROFILE, '{"entry":{"items":{"command":["item-tool"]}}}')
        with mock.patch.object(socket, "socket", side_effect=AssertionError), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError):
            report, row = self.snapshot()
            text = inventory.render(report)
            self.invoke(menu.standalone, inventory.screen, agenthelm, [self.a], False,
                        inputs=["a", str(self.b), "r", "s1", "s2", "q"])
            self.assertNotIn("PRIVATE_TEXT", str(text))
            self.assertIn("loaded=unknown", str(text))
            self.assertEqual({r["client"] for r in report["mcps"]}, {"claude", "codex", "cursor"})
            self.assertEqual(len({r["file_id"] for r in report["mcps"]}), 6)
            write(self.b / ".mcp.json", '{"mcpServers":{}}')
            self.assertNotIn(row["ref"], str(inventory.refresh(agenthelm, self.projects)["mcps"]))

    @skipIf(sys.platform == "win32", "POSIX pseudo-terminal")
    def test_launcher_terminal(self):
        launcher = self.a / "menu"
        shutil.copy(PACK.parents[1] / "agents-init/skills/agents-init/launcher.sh", launcher)
        launcher.chmod(0o700)
        wrapper = write(self.root / "agenthelm", f'#!/bin/sh\nexec "{sys.executable}" "{PACK / "agenthelm.py"}" "$@"\n')
        wrapper.chmod(0o700)
        env = dict(os.environ, AGENTHELM_BIN=str(wrapper.resolve()), PATH=os.environ["PATH"] + ":/bin:/usr/bin")
        code, output = drive(["./menu", "extensions", "static", "--also", str(self.b)],
                             ["s2", "r", "1", "", "q"], env, str(self.a))
        self.assertEqual(code, 0, output)
        for word in (self.pid, "loaded=unknown", "Offline static inventory", "file_id="):
            self.assertIn(word, output)
        self.assertNotIn("PRIVATE_TEXT", output)

    def test_both_controls_restore_only_b(self):
        original = {p: p.read_bytes() for p in self.a.rglob("*") if p.is_file()}
        for kind in ("skills", "mcps"):
            for action in ("disable", "restore"):
                report, row = self.snapshot(kind)
                text = self.invoke(inventory.switch, menu, agenthelm, self.projects, report, self.pid,
                                   row, action, inputs=["yes"])
                self.assertIn("Configuration verified", text)
                if kind == "skills":
                    self.assertIn("route_impacts", text)
                    self.assertIn('"unknown_projects": []', text)
                self.assertEqual(self.snapshot(kind)[1]["status"]["enabled"]["state"] == "no", action == "disable")
                self.assertEqual(original, {p: p.read_bytes() for p in self.a.rglob("*") if p.is_file()})

    def test_drift_and_unknown_routes_and_readonly(self):
        report, row = self.snapshot("skills")
        with mock.patch.object(agenthelm, "resolve_plugin", return_value=mock.Mock(path=None)):
            text = self.invoke(inventory.switch, menu, agenthelm, self.projects, report, self.pid, row, "disable")
            self.assertIn("unknown-routes", text)
        def change(_prompt):
            write(self.local, '{"other":42}')
            return "yes"
        text = self.invoke(inventory.switch, menu, agenthelm, self.projects, report, self.pid, row, "disable", inputs=change)
        self.assertIn("refused", text)
        self.assertEqual(self.local.read_text(), '{"other":42}')
        for client in ("codex", "cursor"):
            report, row = self.snapshot(client=client)
            with mock.patch.object(control, "control", side_effect=AssertionError):
                text = self.invoke(inventory.detail, menu, agenthelm, self.projects, report, self.pid, row, False, inputs=["d"])
                self.assertIn("Read-only", text)

    def test_refresh_does_not_move_selection_to_another_directory(self):
        # A symlink can change between listing and refresh, collapsing two projects into one.
        alias = self.root / "alias"
        alias.symlink_to(self.b, target_is_directory=True)
        def select(_prompt):
            answer = next(inputs)
            if answer == "r":
                alias.unlink()
                alias.symlink_to(self.a, target_is_directory=True)
            return answer
        inputs = iter(["s2", "r", "q"])
        with self.assertRaises(inventory.EntryError), mock.patch.object(control, "control", side_effect=AssertionError):
            self.invoke(menu.standalone, inventory.screen, agenthelm, [self.a, alias], False, inputs=select)

    def test_demo_detail_has_no_write_prompt(self):
        text = self.invoke(menu.extensions_entry_actions, mock.Mock(simulated=True), {})
        self.assertIn("unavailable", text)
        self.assertNotIn("m Move", text)

    def test_failure_and_partial_not_success(self):
        report, row = self.snapshot()
        with mock.patch.object(control.guard.Transaction, "write", side_effect=OSError):
            text = self.invoke(inventory.switch, menu, agenthelm, self.projects, report, self.pid, row, "disable", inputs=["yes"])
        self.assertIn("rolled-back", text)
        self.assertNotIn("Configuration verified", text)
        self.assertFalse((self.home / ".claude.json").exists())
        preview = control.control(self.home, self.projects, selected_project_id=self.pid,
                                  ref=row["ref"], client="claude", action="disable")
        partial = {"status": "partial", "unrestored": ["setting"]}
        with mock.patch.object(inventory, "control_plan", side_effect=[preview, {"applied": partial}]):
            text = self.invoke(inventory.switch, menu, agenthelm, self.projects, report, self.pid, row, "disable", inputs=["yes"])
        self.assertIn("unrestored ['setting']", text)
        self.assertNotIn("Configuration verified", text)

    def test_import_true_zero_and_two_stage_probe(self):
        report, row = self.snapshot()
        args = (menu, agenthelm, self.projects, report, self.pid, row)
        record = dict(project_id=self.pid, ref=row["ref"], revision=row["revision"], snapshot_id=report["snapshot_id"],
                      observed_at=report["checked_at"], status="Connected", complete=True, tools=[])
        partial = probe.mcp.empty("independent-stdio", "timeout")
        partial.update(state="partial", pages=1)
        with mock.patch.object(inventory, "hidden", side_effect=[json.dumps(record), str(self.executable)]), \
                mock.patch.object(probe.mcp, "discover", return_value=partial) as run:
            text = self.invoke(inventory.discover, *args, "c", False, inputs=["yes"])
            run.assert_called_once()
            self.assertTrue(run.call_args.kwargs["expand"])
            for word in (" 0", "partial", "unknown", "unverified", "target-"):
                self.assertIn(word, text.lower())
            self.assertNotIn(str(self.executable), text)
        with mock.patch.object(inventory, "hidden", return_value=str(self.executable)), \
                mock.patch.object(probe.mcp, "discover", side_effect=AssertionError):
            self.invoke(inventory.discover, *args, "p", False, inputs=["no"])
