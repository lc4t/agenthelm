"""A1 regression fixtures. No client, real HOME, project initialization, hook, or network."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))
from test_inventory_observe import Fixture  # noqa: E402
import agent_pack_config as core  # noqa: E402
import agent_pack_dedupe as dedupe  # noqa: E402
import agent_pack_inventory as inv  # noqa: E402
import agent_pack_static_inventory as static  # noqa: E402


class StaticTests(Fixture):
    def setUp(self):
        super().setUp()
        self.projects = [self.root / p for p in ("A/app", "B/app", "中文", "项目")]
        for n, project in enumerate(self.projects):
            self.skill(project / ".agents/skills", "writer")
            self.write(project / ".codex/config.toml", f'[mcp_servers.docs]\ncommand="tool-{n}"')

    def scan(self, **kwargs):
        kwargs.setdefault("clients", ["codex"])
        return static.observe_projects(self.home, self.projects, **kwargs)

    def test_no_profile_distinct_projects_stable_source_and_read_only_resolution(self):
        alias = self.root / "alias"
        alias.symlink_to(self.projects[0])
        self.projects.append(alias)
        report = self.scan()
        self.assertEqual(len(report["projects"]), 4)
        self.assertEqual(len({core.project_id(p) for p in self.projects}), 4)
        self.assertEqual(core.project_id(alias), core.project_id(self.projects[0]))
        self.assertEqual(report["mcp_hints"][0]["target_relation"], "different")
        self.assertNotIn("removable", json.dumps(report))
        self.projects.reverse()
        other = self.scan()
        self.assertEqual(report["snapshot_id"], other["snapshot_id"])
        for key in ("skills", "mcps"):
            rows = report[key]
            self.assertEqual(len(rows), 4)
            for attr in ("ref", "source_id", "project_id", "file_id"):
                self.assertEqual(len({r[attr] for r in rows}), 4)
            for attr in ("legacy_ref", "logical_id"):
                self.assertEqual(len({r[attr] for r in rows}), 1)
            with self.assertRaisesRegex(ValueError, "ambiguous-ref"):
                static.resolve_ref(report, rows[0]["legacy_ref"])
            for r in rows:
                self.assertEqual(static.resolve_ref(other, r["ref"], revision=r["revision"]), r)
                self.assertEqual(static.resolve_ref(report, r["legacy_ref"], project_id=r["project_id"]), r)
            with self.assertRaisesRegex(ValueError, "ref-not-found"):
                static.resolve_ref(report, rows[0]["ref"], project_id=rows[1]["project_id"])

    def test_reread_after_manual_edit_rejects_old_revision_without_touching_other_projects(self):
        a, b = self.projects[:2]
        first = self.scan()
        self.write(a / ".codex/config.toml", '[mcp_servers.docs]\ncommand="different"\nargs=["hidden-arg"]')
        self.write(a / ".agents/skills/writer/SKILL.md", "---\nname: author\nversion: 3.1\ndescription: ok\n---")
        now = self.scan()
        for key in ("skills", "mcps"):
            old = first[key][0]
            self.assertEqual(old["ref"], now[key][0]["ref"])
            self.assertEqual(old["source_id"], now[key][0]["source_id"])
            with self.assertRaisesRegex(ValueError, "stale-revision"):
                static.resolve_ref(now, old["ref"], revision=old["revision"])
            self.assertEqual(first[key][1:], now[key][1:])
        self.assertEqual((now["skills"][0]["logical_name"], now["skills"][0]["version"]), ("author", "3.1"))
        self.assertIn("different", (a / ".codex/config.toml").read_text())
        self.assertIn("tool-1", (b / ".codex/config.toml").read_text())
        with self.assertRaisesRegex(ValueError, "stale-snapshot"):
            static.resolve_ref(now, first["mcps"][1]["ref"], snapshot_id=first["snapshot_id"])

    def test_bad_selection_and_missing_context_fail_closed(self):
        with self.assertRaises(static.InvalidProject):
            static.observe_projects(self.home, [self.root / "missing"])
        self.write(self.projects[0] / ".mcp.json", {"mcpServers": {"only": {"command": "node"}}})
        report = self.scan(clients=["claude"])
        row = report["mcps"][0]
        with self.assertRaisesRegex(ValueError, "project-required"):
            static.resolve_ref(report, row["legacy_ref"])
        one = static.observe_projects(self.home, self.projects[:1], clients=["claude"])
        self.assertEqual(static.resolve_ref(one, row["legacy_ref"])["ref"], row["ref"])

    def test_target_comparison_keeps_project_context_without_disclosing_paths(self):
        for project in self.projects:
            self.write(project / ".codex/config.toml", f'[mcp_servers.docs]\ncommand="{project}/bin/docs"')
        report = self.scan()
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertEqual(report["mcp_hints"][0]["target_relation"], "different")
        for project in self.projects:
            self.write(project / ".codex/config.toml", '[mcp_servers.docs]\ncommand="node"\nargs=["./docs.js"]')
        self.assertEqual(self.scan()["mcp_hints"][0]["target_relation"], "unknown")

    def test_shared_mcp_file_keeps_both_entries_and_does_not_leak_headers(self):
        a = self.projects[0]
        path = a / ".mcp.json"
        self.write(path, {"mcpServers": {"docs": {"command": "runner", "headers": {"X-Auth": "first"}}}})
        (a / ".cursor").mkdir()
        (a / ".cursor/mcp.json").hardlink_to(path)
        before = self.scan(clients=["claude", "cursor"])
        self.assertEqual(len(before["shared_sources"]), 1)
        self.assertEqual(len({r["ref"] for r in before["mcps"]}), 2)
        self.assertEqual(len({r["file_id"] for r in before["mcps"]}), 1)
        self.write(path, {"mcpServers": {"docs": {"command": "runner", "headers": {"X-Auth": "second"}}}})
        after = self.scan(clients=["claude", "cursor"])
        self.assertNotEqual(before["snapshot_id"], after["snapshot_id"])
        self.assertNotIn("second", json.dumps(after))
        self.assertNotIn("X-Auth", json.dumps(after))

    def test_native_compat_local_and_shared_impact(self):
        a, b = self.projects[:2]
        self.skill(a / ".claude/skills", "writer")
        self.skill(a / ".cursor/skills", "writer")
        self.write(a / ".mcp.json", {"mcpServers": {"docs": {"command": "a"}}})
        self.write(a / ".cursor/mcp.json", {"mcpServers": {"docs": {"command": "b"}}})
        self.write(self.home / ".claude.json", {"mcpServers": {"docs": {"command": "user"}},
                   "projects": {str(p): {"mcpServers": {"docs": {"command": p.parent.name}}} for p in (a, b)}})
        report = self.scan(clients=["claude", "codex", "cursor"])
        rows = report["mcps"]
        self.assertEqual({r["loaded"] for r in rows + report["skills"]}, {"unknown"})
        self.assertEqual({r["client"] for r in rows}, {"claude", "codex", "cursor"})
        self.assertEqual({r["project_id"] for r in rows if r["scope"] == "local"}, {core.project_id(a), core.project_id(b)})
        global_rows = [r for r in rows if r["scope"] == "user"]
        self.assertEqual(len(global_rows), 1)
        self.assertIsNone(global_rows[0]["project_id"])
        self.assertEqual(len(global_rows[0]["project_ids"]), 4)
        self.assertTrue(any("project-approval-unknown" in r["notes"] for r in rows))
        self.assertTrue(any("codex-project-requires-trust" in r["notes"] for r in rows))
        compat = [s for s in report["skills"] if s["source_kind"] == "compat"]
        self.assertEqual([(s["client"], s["store"]) for s in compat], [("cursor", "<project>/.claude/skills")])
        self.assertIsNone(compat[0]["legacy_ref"])
        self.assertTrue(any(g["clients"] == ["codex", "cursor"] for g in report["shared_sources"]))
        self.assertEqual(len({s["ref"] for s in report["skills"]}), len(report["skills"]))
        self.assertEqual(self.scan(scope="project", types="mcp")["skills"], [])
        self.assertEqual(self.scan(scope="user")["mcps"], [])

    def test_no_ownership_from_slug_or_first_state_and_no_merging_plugins(self):
        state = self.home / ".claude/agent-pack/state"
        self.write(state / "app.json", {"schema_version": 1, "mcps": {"docs": {}}})
        self.write(self.home / ".claude.json", {"mcpServers": {"docs": {"command": "user"}}})
        self.assertEqual(self.scan(clients=["claude"])["mcps"][0]["ownership"],
                         {"status": "legacy", "project_id": None})
        self.write(state / "app.json", {"schema_version": 1, "mcps": {"docs": {}},
                                        "project_id": core.project_id(self.projects[0])})
        self.assertEqual(self.scan(clients=["claude"])["mcps"][0]["ownership"]["project_id"],
                         core.project_id(self.projects[0]))
        self.write(state / "other.json", {"schema_version": 1, "mcps": {"docs": {}}})
        self.assertEqual(self.scan(clients=["claude"])["mcps"][0]["ownership"]["status"], "ambiguous")
        self.assertEqual(inv.observe(self.home, clients=["claude"])["mcps"][0]["origin"]["kind"], "unknown")
        for name in ("one", "two"):
            root = core.package_parent("cursor", self.home) / name
            self.write(root / "plugin.json", {"name": "same", "version": "1.2"})
            self.write(root / "mcp.json", {"mcpServers": {"docs": {"command": name}}})
            self.skill(root / "skills", "writer")
        self.write(self.home / ".cursor/mcp.json", {"mcpServers": {"docs": {"command": "another"}}})
        report = self.scan(clients=["cursor"], scope="user")
        rows = report["mcps"]
        self.assertEqual(len({r["ref"] for r in rows}), 3)
        self.assertEqual({r["source_kind"] for r in rows}, {"plugin", "native"})
        self.assertEqual(report["mcp_hints"][0]["target_relation"], "different")
        self.assertEqual({s["version"] for s in report["skills"]}, {"1.2"})

    def test_cli_zero_effects_and_allowlisted_output(self):
        a, b = self.projects[:2]
        marker = self.root / "ran"
        for executable in ("agy", "claude", "cursor", "codex", "gemini"):
            script = self.root / "bin" / executable
            self.write(script, f'#!/bin/sh\necho ran > "{marker}"\n')
            script.chmod(0o755)
        self.write(a / core.PROJECT_PROFILE_RELATIVE, "invalid profile")
        self.write(a / ".mcp.json", {"mcpServers": {
            "docs": {"command": str(self.root / "bin/agy"), "args": ["argument-secret"],
                     "env": {"PASSWORD": "hidden-value"}},
            "remote": {"type": "http", "url": "https://user:password@example.test/hidden-path?q=token",
                       "headers": {"X-Private": "header-secret"}}}})
        self.write(b / ".mcp.json", "broken")
        self.write(self.home / ".claude/skills", "invalid store")

        def snapshot():
            return {p: (p.read_bytes() if p.is_file() else None) for p in self.root.rglob("*")}

        before = snapshot()
        env = {"HOME": str(self.home), "PATH": str(self.root / "bin"), "PYTHONDONTWRITEBYTECODE": "1"}
        for args in (["--static"], ["--project", str(b)]):
            for fmt in ("json", "text"):
                proc = subprocess.run([sys.executable, "-B", str(RUNTIME / "agenthelm.py"), "inventory",
                                       "--client", "all", "--project", str(a), *args, "--output", fmt, "--lang", "en"],
                                      cwd=self.root, env=env, capture_output=True, text=True)
                self.assertEqual((proc.returncode, proc.stderr), (0, ""))
                for secret in (str(self.root), "argument-secret", "hidden-value", "example.test", "hidden-path",
                               "X-Private", "header-secret", "password", '"args":', '"headers":'):
                    self.assertNotIn(secret, proc.stdout)
                if fmt == "json":
                    report = json.loads(proc.stdout)
                    self.assertNotIn("cli", report)
                    self.assertEqual(report["mode"], "static")
                    if len(args) == 2:
                        self.assertTrue(any(r["reason"] == "invalid-json" and r["project_id"] == core.project_id(b)
                                            for r in report["unknown"]))
                else:
                    self.assertIn("Static inventory", proc.stdout)
        self.assertFalse(marker.exists())
        self.assertEqual(before, snapshot())
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError), \
             mock.patch.object(core, "load_project_layout", side_effect=AssertionError):
            self.scan(clients=["all"])

    def test_ambiguous_legacy_alias_and_shared_skill_is_not_a_cleanup_group(self):
        target = self.skill(self.root / "external", "writer")
        for folder in ("config", "antigravity-cli", ""):
            store = self.home / ".gemini" / folder / "skills"
            store.mkdir(parents=True)
            (store / "writer").symlink_to(target)
        report = self.scan(clients=["agy"], scope="user")
        self.assertEqual(len({r["ref"] for r in report["skills"]}), 3)
        self.assertEqual(len(report["shared_sources"][0]["refs"]), 3)
        with self.assertRaisesRegex(ValueError, "ambiguous-ref"):
            static.resolve_ref(report, "skill:writer@agy:user#agents")
        legacy = inv.observe(self.home, clients=["agy"])
        self.assertEqual(dedupe.list_groups(legacy), [])
        self.assertEqual(len(legacy["shared_sources"][0]["stores"]), 3)
        self.assertNotIn(str(target), json.dumps(report))
        copy = self.skill(self.home / ".agents/skills", "writer")
        copies = self.scan(clients=["agy", "codex"], scope="user")
        self.assertIn("same-name-separate-copies", [h["kind"] for h in copies["skill_hints"]])
        self.write(copy / "SKILL.md", "---\nname: writer\ndescription: drift\n---")
        for data in (self.scan(clients=["agy", "codex"], scope="user"), inv.observe(self.home, clients=["agy", "codex"])):
            self.assertEqual({h["kind"] for h in data["skill_hints"]},
                             {"same-name-different-content", "same-name-mixed-links"})
            self.assertTrue(all(h["hint_only"] for h in data["skill_hints"]))


class SkillRootTests(Fixture):
    def setUp(self):
        super().setUp()
        self.link = self.project / ".agents/skills"
        self.write(self.project / core.PROJECT_PROFILE_RELATIVE,
                   {"schema_version": "1.0", "capabilities": {"skill_roots": [".agents/skills"]}})

    def test_internal_relative_root_with_and_without_plugin_and_doctor(self):
        self.link.symlink_to("../skills")
        self.skill(self.project / "skills", "writer")
        for client in ("cursor", "codex"):
            self.skill(core.package_parent(client, self.home) / self.project.name / "skills", "writer")
        for plugin in (False, True):
            if plugin:
                self.write(self.link.parent / "plugin.json", {"$schema": core.AGENT_PLUGIN_SCHEMA, "name": "pack"})
            self.assertEqual([r.name for r in core.inventory_project(self.project).skills], ["writer"])
            self.assertEqual([r["name"] for r in self.observe(clients=["codex"])["skills"]], ["writer"])
            doctor = core.doctor(self.project, ["codex", "cursor"], self.home)
            self.assertEqual(doctor["counts"]["skills"], 1)
            for client in ("cursor", "codex"):
                self.assertEqual(doctor["clients"][client]["stale"], [])
        standalone = self.root / "plugin"
        self.write(standalone / "plugin.json", {"$schema": core.AGENT_PLUGIN_SCHEMA, "name": "pack"})
        self.skill(standalone / "internal", "writer")
        (standalone / "skills").symlink_to("internal")
        self.assertEqual(len(core.inventory_source(f"plugin:{standalone}").skills), 1)

    def test_escape_broken_and_loop_are_diagnostics_not_an_empty_authority(self):
        self.skill(self.root / "external", "private")
        for target, code in (("../../external", "outside-root"), ("missing", "broken-symlink"), ("skills", "symlink-loop")):
            with self.subTest(target=target):
                self.link.symlink_to(target)
                self.addCleanup(self.link.unlink, missing_ok=True)
                for scan in (core.inventory_project, core.doctor):
                    with self.assertRaisesRegex(core.AgentPackError, code):
                        scan(self.project)
                for report in (self.observe(clients=["codex"]),
                               static.observe_projects(self.home, [self.project], clients=["codex"])):
                    self.assertEqual(report["unknown"][0]["reason"], code)
                    self.assertEqual(report["skills"], [])
                self.link.unlink()


if __name__ == "__main__":
    unittest.main()
