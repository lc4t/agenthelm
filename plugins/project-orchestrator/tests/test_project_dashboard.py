"""#244/#245. Real home CLI with audit hooks. No client, project tool or network access."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

from test_assets import ALPHA, BETA, AssetTestCase, assets, case_record, write
from test_asset_privacy import intercept
import asset_policy
import graph_query
import graph_view
import search_state
import project_cli
import project_menu
import project_real
from terminal_render import display_width

HOST = Path(__file__).resolve().parents[2] / "agent-pack/runtime/agenthelm.py"
GUARD = """
import os, sys
def guard(event, args):
    if event == "open":
        if not args[2] & (os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_RDWR):
            return
    elif event not in ("os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.chmod", "os.symlink",
                       "os.link", "os.system", "os.posix_spawn", "subprocess.Popen", "socket.connect",
                       "socket.getaddrinfo", "webbrowser.open"):
        return
    sys.stderr.write("unexpected: " + event)
    os._exit(90)
sys.addaudithook(guard)
"""


class Dashboard(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.base = self.root.parent
        self.home = self.base / "home"
        self.home.mkdir()
        self.config = self.root / assets.PROFILE
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.home), "XDG_CACHE_HOME": str(self.cache), "XDG_STATE_HOME": str(self.base / "state"),
            "PATH": str(self.base / "bin"), "TMPDIR": str(self.base), "PYTHONDONTWRITEBYTECODE": "1",
            "NO_COLOR": "1", "COLUMNS": "38", "AGENTHELM_LANG": "zh"}, clear=True))
        write(self.base / "sitecustomize.py", GUARD)
        for cmd in ("git", "agenthelm", "codex", "claude", "cursor", "open", "case-tool", "adapter"):
            write(self.base / "bin" / cmd, '#!/bin/sh\nexit 99\n').chmod(0o700)
        self.settings = {"name": "Sample", "work": {"mode": "case-workspace"}}
        self.save()
        self.enterContext(mock.patch.object(sys, "path", [str(HOST.parent), *sys.path]))
        self.host = SimpleNamespace(__file__=str(HOST))

    def save(self):
        write(self.config, json.dumps(self.settings))

    def tree(self):
        return {p.relative_to(self.base): (p.lstat().st_mode, p.lstat().st_mtime_ns,
                os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None)
                for p in self.base.rglob("*")}

    def call(self, *args, code=0, lang="zh", text=False):
        before = self.tree()
        result = subprocess.run([sys.executable, HOST, "project", "--project", self.root, "--no-input", *args,
                                 *([] if text else ["--output=json"])], input="", capture_output=True, cwd=self.root,
                                text=True, timeout=15, env={**os.environ, "PYTHONPATH": str(self.base),
                                                           "AGENTHELM_LANG": lang})
        self.assertEqual(result.returncode, code, (result.stderr, result.stdout))
        self.assertEqual(result.stderr, "")
        self.assertEqual(before, self.tree())
        self.assertNotIn("CANARY", result.stdout)
        if text:
            self.assertLessEqual(max(map(display_width, result.stdout.splitlines())), 38)
            return result.stdout
        payload = json.loads(result.stdout)
        self.assertEqual(payload["exit_code"], code)
        self.assertEqual(payload["ok"], code == 0)
        if code:
            return payload["error"]
        self.assertEqual((payload["command"], payload["attention"]), ("home", False))
        data = payload["data"]
        self.assertTrue({"name", "kind", "kind_label", "launcher", "read_at", "items", "health",
                         "health_checked", "index", "tools"} <= data.keys())
        self.assertEqual((data["schema_version"], data["mode"]), (1, "demo" if payload["demo"] else "static"))
        return data

    def provider(self):
        return project_real.RealProvider(self.root, True, host=self.host)

    def seed(self):
        self.first = case_record(self.root, ALPHA, "CANARY_title", files={"docs/CANARY.md": "# CANARY"})
        self.second = case_record(self.root, BETA, "CANARY_private", sensitivity="private")
        project = self.project()
        assets.rebuild(project, private_mode="include")
        directory = project._cache_dir()
        self.assertTrue(search_state.search(project, ["CANARY"])["results"])
        graph_view.export(project)
        return directory

    def test_valid_index_default_projection_exclusion_and_no_export(self):
        self.seed()
        data = self.call()
        self.assertEqual(data["items"], {"active": 1})
        self.assertEqual(data["index"]["file_count"], 2)
        self.assertEqual(data["index"]["status"], "fresh")
        graph = data["graph"]
        self.assertEqual((graph["total"], graph["visible"], graph["restricted"]), (3, 2, 1))
        self.assertEqual(graph["next"], "graph view")
        self.assertIn("受限 1", self.call(text=True))
        asset_policy.choice(self.root, "exclude")
        self.assertEqual(self.call()["index"]["status"], "stale")
        assets.rebuild(self.project())
        graph = self.call()["graph"]
        self.assertEqual((graph["total"], graph["restricted"]), (2, 0))

    def test_tightening_and_stale_keep_files_but_hide_counts(self):
        self.seed()
        provider = self.provider()
        self.assertEqual(provider.overview()["progress"]["visible"], 1)
        write(self.first / "docs/added.md", "CANARY")
        self.assertEqual(self.call()["index"]["status"], "stale")
        self.settings["privacy"] = {"forbidden_default_reads": ["cases/" + ALPHA, "private", ".mcp.json"]}
        self.save()
        before = self.tree()
        with intercept(self.first, self.root / "private", self.root / ".mcp.json"), \
                mock.patch("subprocess.Popen", side_effect=AssertionError):
            data = provider.overview()
        self.assertEqual(before, self.tree())
        self.assertEqual(data["items"], {})
        self.assertIsNone(data["index"]["file_count"])
        self.assertIsNone(data["graph"]["total"])
        self.assertEqual(data["extensions"]["reason"], "restricted")
        self.assertNotIn("CANARY", str(data))
        self.assertEqual(self.call()["graph"]["outcome"], "unknown")

    def test_git_ignore_missing_corrupt_and_incompatible(self):
        self.assertEqual(self.call()["index"]["status"], "missing")
        directory = self.seed()
        (self.root / ".git").mkdir()
        write(self.root / ".gitignore", "cases/**/docs/\n")
        data = self.call()
        self.assertEqual(data["graph"]["reason"], "git-required")
        self.assertEqual(data["index"]["status"], "unknown")
        self.assertIn("Git", self.call(text=True))
        write(directory / assets.DB_NAME, b"CANARY_bad")
        self.assertEqual(self.call()["index"]["status"], "broken")
        with self.assertRaises(assets.AssetError):
            assets.rebuild(self.project(), force=True)
        self.assertEqual((directory / assets.DB_NAME).read_bytes(), b"CANARY_bad")
        directory.rename(directory.with_name("retained"))
        assets.rebuild(self.project(), force=True)
        import sqlite3
        with contextlib.closing(sqlite3.connect(directory / assets.DB_NAME)) as db:
            db.execute("PRAGMA user_version=999")
        self.assertEqual(self.call()["graph"]["reason"], "index-incompatible")

    def test_real_and_demo_home_status_codes_and_narrow_text(self):
        self.settings = {"name": "Old"}
        self.save()
        old = self.call()
        self.assertFalse(old["health_checked"])
        self.assertIsNone(old["tools"]["available"])
        self.assertEqual(old["checks"]["update_source"]["status"], "unknown")
        self.assertEqual(old["progress"]["source"], "legacy")
        self.assertIsNone(old["progress"]["visible"])
        self.assertIn("旧项目", self.call(text=True))
        self.assertIn("legacy", self.call(text=True, lang="en"))
        self.assertNotRegex(self.call(text=True, lang="en"), "[一-鿿]")
        self.assertEqual(self.call("--demo", "study")["graph"]["outcome"], "unsupported")
        self.assertIn("Demo data", self.call("--demo", "study", text=True, lang="en"))
        self.settings["entry"] = {"api": 999}
        self.save()
        self.assertEqual(self.call(code=3)["code"], "runtime-incompatible")
        self.config.unlink()
        self.assertEqual(self.call(code=4)["code"], "not-a-project")

    def test_adapter_never_dispatched_on_home_explicit_progress_unchanged(self):
        adapter = write(self.root / "adapter", '#!/bin/sh\necho \'{"items":[{"id":"A","status":"open"}]}\'\n')
        self.settings["entry"] = {"items": {"command": ["./adapter", "CANARY_arg"], "status_map": {"open": "active"}}}
        self.save()
        case_record(self.root, ALPHA, "CANARY")
        for mode in (0o600, 0o700):
            adapter.chmod(mode)
            snapshot = self.call()
            self.assertIs(snapshot["items_pending"], True)
            self.assertEqual(snapshot["progress"]["reason"], "explicit-progress-required")
            self.assertIsNone(snapshot["progress"]["visible"])
            self.assertIn("progress", self.call(text=True))
            with mock.patch("subprocess.Popen", side_effect=AssertionError), mock.patch("builtins.input", return_value="q"), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(project_menu.run(self.provider()), 0)
            self.assertNotIn("CANARY", output.getvalue())
        provider = self.provider()
        self.assertEqual(provider.items()["items"][0]["group"], "active")
        with mock.patch("subprocess.Popen", side_effect=AssertionError):
            snapshot = provider.overview()
        self.assertIs(snapshot["items_pending"], False)
        self.assertIsNone(snapshot["progress"]["visible"])
        self.assertEqual(snapshot["items"], {})
        del self.settings["entry"]
        self.settings["work"]["case"] = {"command": "CANARY", "state": {"authority": "CANARY", "index": "secret"}}
        self.save()
        self.assertEqual(self.call()["progress"]["reason"], "external-authority")

    def test_all_groups_invalid_and_historical_health_only(self):
        case_record(self.root, ALPHA, "First")
        closed = case_record(self.root, BETA, "Second") / "CASE.md"
        closed.write_text(closed.read_text().replace('"active"', '"done"'))
        bad = case_record(self.root, "CASE-20261002-002-bad", "Bad") / "CASE.md"
        bad.write_text(bad.read_text().replace('title:', 'bad line\ntitle:'))
        provider = self.provider()
        all_items = provider.items()
        provider._health = {"read_at": "2026-05-01T00:00:00+00:00", "findings": [{"level": "must", "title": "CANARY"}],
                            "update_source": {"status": "offline", "cached_at": "2026-04-01T00:00:00Z", "url": "CANARY"}}
        data = provider.overview()
        self.assertEqual(data["health"], {"must": 1})
        self.assertEqual(data["checks"]["status"], "historical")
        self.assertEqual(data["checks"]["update_source"], {"status": "offline", "cached_at": "2026-04-01T00:00:00+00:00"})
        self.assertNotIn("CANARY", str(data))
        self.assertEqual(data["items"], {"active": 1, "done": 1})
        self.assertEqual(data["progress"]["visible"], len(all_items["items"]))
        self.assertEqual(data["progress"]["closed"], 1)
        self.assertEqual(data["progress"]["invalid"], len(all_items["invalid"]))
        self.assertIn("含已关闭 1", self.call(text=True))

    def test_memory_metadata_only_and_invalid_privacy(self):
        self.settings.update(memory={"provider": "project", "root": "docs/owned", "policy": "policy.json"},
                             privacy={"forbidden_default_reads": ["docs/hidden", "cases", "tools.json"]},
                             entry={"tools": "tools.json"})
        self.save()
        write(self.root / "docs/owned/MEM-001.md", "CANARY")
        write(self.root / ".agent-doc/chat-summary.md", "CANARY")
        write(self.root / "AGENTS.md", "CANARY")
        for files, status in (([], "not-configured"), (["AGENTS.md"], "checked"),
                              (["AGENTS.md", "docs/owned/MEM-001.md", "docs/hidden"], "partial")):
            write(self.root / "policy.json", json.dumps({"startup_bundle": {"max_bytes": 1, "files": files}}))
            with intercept(*(self.root / path for path in ("cases", "tools.json", "docs/owned", "docs/hidden",
                                                           ".agent-doc/chat-summary.md"))), \
                    mock.patch("memory.scan_corpus", side_effect=AssertionError):
                data = self.provider().overview()
            self.assertEqual((data["memory"]["scope"], data["memory"]["status"]), ("startup", status))
            self.assertEqual("startup-incomplete" in data["memory"]["problems"], status == "partial")
            self.assertEqual("startup-too-large" in data["memory"]["problems"], bool(files))
        self.settings["privacy"] = {"forbidden_default_reads": 42}
        self.save()
        self.assertIsNone(self.call()["graph"]["total"])

    def test_limit_is_not_a_miss(self):
        self.seed()
        with mock.patch.object(graph_query, "MAX_NODES", 1):
            self.assertEqual(self.provider().overview()["graph"]["outcome"], "graph_limit")
        for outcome in ("traversal_limit", "empty", "no_path"):
            with mock.patch.object(graph_query, "overview", return_value={
                    "visibility": "default", "private_mode": "include", "outcome": outcome}) as query:
                graph = self.provider().overview()["graph"]
                self.assertEqual(graph["outcome"], outcome)
                self.assertIsNone(graph["total"])
                self.assertEqual(query.call_args.kwargs, {"refresh": False, "include_private": False})

    def test_static_client_evidence_and_old_host(self):
        write(self.root / ".agents/skills/demo/SKILL.md", "---\nname: demo\ndescription: CANARY\n---\nCANARY")
        write(self.root / ".mcp.json", json.dumps({"mcpServers": {"CANARY": {"command": "adapter",
              "args": ["--token", "CANARY"], "headers": {"CANARY": "CANARY"}}}}))
        write(self.root / ".claude/settings.json", '{"disabledMcpjsonServers":["CANARY"]}')
        write(self.root / ".codex/config.toml", '[mcp_servers.test]\ncommand="CANARY"\nenabled=false\n')
        write(self.root / ".agents/moe.sakanano.agent-pack/tools.json",
              '{"tools":[{"id":"test","command":["adapter","CANARY"]}]}')
        data = self.call()
        self.assertIsNone(data["tools"]["available"])
        ext = data["extensions"]
        self.assertGreater(ext["skills"], 0)
        self.assertEqual(ext["mcps"], 2)
        statuses = {item["client"]: item["status"] for item in ext["observations"] if item["kind"] == "mcp"}
        self.assertEqual(statuses["claude"]["approved"]["state"], "no")
        self.assertEqual(statuses["codex"]["enabled"]["evidence"], "setting")
        for facts in statuses.values():
            self.assertEqual(facts["configured"]["state"], "yes")
            for name in ("authorized", "connected", "loaded", "tools"):
                self.assertEqual(facts[name]["state"], "unknown")
                self.assertTrue(facts[name]["checked_at"])
        self.assertNotRegex(self.call(text=True, lang="en"), "[一-鿿]")
        self.assertIn("工具数未知", self.call(text=True))
        provider = self.provider()
        provider.host = SimpleNamespace(__file__=self.base / "old.py")
        self.assertEqual(provider.overview()["extensions"]["reason"], "incompatible")
        provider.host = None
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(provider.overview()["extensions"]["reason"], "missing-host")

    def test_a2_report_binding_partial_zero_and_expiry(self):
        import agent_pack_static_inventory as static
        import agent_pack_capability_probe as probe
        write(self.root / ".mcp.json", '{"mcpServers":{"demo":{"command":"CANARY"}}}')
        with mock.patch("subprocess.Popen", side_effect=AssertionError):
            inventory = static.observe_projects(self.home, [self.root], scope="project")
            row = inventory["mcps"][0]
            identity = dict(ref=row["ref"], project_id=row["project_id"], revision=row["revision"],
                            snapshot_id=inventory["snapshot_id"])
            observation = probe.probe(self.home, [self.root], scope="project", **identity, client_record={
                **identity, "status": "Connected", "observed_at": inventory["checked_at"], "tools": [], "complete": True})
            observation["independent"].update(state="partial", count=0, reason="cursor-loop", pages=1,
                                               checked_at=inventory["checked_at"], tools=[{"name": "CANARY"}])

            def summary():
                data = self.provider().overview(observations=[observation])
                self.assertNotIn("CANARY", str(data))
                return data["extensions"]["observations"][0]

            item = summary()
            self.assertEqual(item["client_tools"]["count"], 0)
            self.assertFalse(item["client_tools"]["verified"])
            self.assertIsNone(item["independent"]["count"])
            self.assertEqual(item["independent"]["reason"], "cursor-loop")
            self.assertEqual(item["client_status"]["connected"]["state"], "yes")
            self.assertEqual(item["status"]["loaded"]["state"], "unknown")
            observation["client_tools"]["checked_at"] = "2000-01-01T00:00:00Z"
            observation["independent"].update(state="complete", count=1, reason=None, connected="yes")
            item = summary()
            self.assertEqual(item["independent"]["count"], 1)
            self.assertIsNone(item["client_tools"]["count"])
            self.assertEqual(item["client_tools"]["reason"], "stale")
            self.assertNotIn("client_status", item)
            observation["revision"] = "other"
            self.assertNotIn("independent", summary())
            with mock.patch.object(static, "observe_projects", return_value=dict(inventory, schema_version=999)):
                self.assertIsNone(self.provider().overview()["extensions"]["mcps"])

    def test_unsafe_store_and_tools_never_follow_links(self):
        private = self.root / "private"
        write(private / "SKILL.md", "CANARY")
        link = self.root / ".agents/skills/x"
        link.parent.mkdir(parents=True)
        link.symlink_to(private)
        self.settings["entry"] = {"tools": "private/tools.json"}
        self.save()
        with intercept(private):
            data = self.provider().overview()
        self.assertEqual(data["extensions"]["reason"], "restricted")
        self.assertEqual(data["tools"]["status"], "unavailable")

    def test_invalid_data_degrades_without_issuing_commands(self):
        self.settings["profile"] = 42
        self.settings["name"] = "token=CANARY"
        self.save()
        write(self.root / ".mcp.json", "{CANARY")
        write(self.root / ".agents/moe.sakanano.agent-pack/tools.json", '{"tools":[{"command":42}]}')
        data = self.call()
        self.assertIsNone(data["extensions"]["mcps"])
        self.assertIsNone(data["tools"]["declared"])
        self.assertIn("清单不可用", self.call(text=True))

    def test_git_participated_in_build_and_static_mode_never_refreshes(self):
        directory = self.seed()
        (self.root / ".git").mkdir()
        write(self.root / ".gitignore", "*.md\n")
        calls = []

        def fake_git(root, *args, **kwargs):
            calls.append(args[0])
            return {"rev-parse": b"true", "check-ignore": b"cases/" + ALPHA.encode() + b"/docs/CANARY.md\0"}.get(args[0], b"")

        with mock.patch.object(assets, "_git", fake_git):
            assets.rebuild(self.project(), force=True)
        self.assertIn("check-ignore", calls)
        for name in assets.DERIVED_FILES:
            write(directory / name, "CANARY")
        (self.root / ".git").rename(self.root / "metadata")
        self.assertEqual(self.call()["graph"]["reason"], "git-required")
        with mock.patch.object(assets, "rebuild", side_effect=AssertionError), self.assertRaises(assets.AssetError):
            graph_query.overview(assets.Project(self.root, static_check=True))

    def test_unknown_sensitivity_and_in_project_cache(self):
        self.seed()
        case_record(self.root, "Unknown", "CANARY", sensitivity="unspecified")
        assets.rebuild(self.project(), force=True)
        self.assertIsNone(self.call()["graph"]["total"])
        private = self.root / "private"
        with intercept(private), mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(private)}):
            self.assertIsNone(self.provider().overview()["graph"]["visible"])

    def test_custom_summary_in_asset_root_is_not_reopened(self):
        self.settings.update(memory={"provider": "project", "root": "docs/owned", "policy": "policy.json"})
        self.settings["work"]["assets"] = {"roots": ["docs"]}
        self.save()
        summary = write(self.root / "docs/chat.md", "CANARY")
        write(self.root / "policy.json", '{"chat_summary":{"path":"docs/chat.md"}}')
        assets.rebuild(self.project(), private_mode="include")
        with intercept(summary, self.root / "docs/owned"):
            data = self.provider().overview()
        self.assertEqual(data["graph"]["reason"], "restricted")
        self.assertIsNone(data["index"]["file_count"])
