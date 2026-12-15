"""Route checks use a single A1 snapshot and an isolated opinion-manager subprocess."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))
import agent_pack_config as core
import agent_pack_static_inventory as static
import agenthelm_routes as routes
from test_inventory_observe import Fixture

MANAGER = RUNTIME.parents[1] / "opinion-manager"
SECRET = "PRIVATE"


def rule(name):
    return f"- **{SECRET}** (Applies to: writing): {SECRET} [route skill={name} when=after]"


class RouteCheck(Fixture):
    def setUp(self):
        super().setUp()
        self.other = self.root / "other/proj"
        self.other.mkdir(parents=True)
        self.opinion = self.project / "OPINION.md"
        self.rules("writer")
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.home), "AGENTHELM_LANG": "en"}))

    def rules(self, *names):
        self.write(self.opinion, "\n".join(["## User-defined rules", *(rule(n) for n in names)]))

    def tree(self):
        return {p.relative_to(self.root): (p.lstat().st_mtime_ns,
                os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*")}

    def run_check(self, *args, code=0, language="en", output="json"):
        before = self.tree()
        result = subprocess.run([sys.executable, RUNTIME / "agenthelm.py", "routes", "check", "--output", output,
                                 "--project", self.project, *args], cwd=self.project, text=True, capture_output=True,
                                env={"HOME": str(self.home), "PATH": "", "AGENTHELM_LANG": language,
                                     "PYTHONDONTWRITEBYTECODE": "1"}, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(SECRET, result.stdout)
        self.assertEqual(before, self.tree())
        return json.loads(result.stdout) if output == "json" else result.stdout

    def test_same_basename_cross_project_clients_and_no_implicit_scans(self):
        self.rules("writer", "editor", "other", "missing", "broken")
        self.skill(self.project / ".agents/skills", "writer", SECRET)
        self.skill(self.project / ".claude/skills", "editor")
        self.skill(self.other / ".agents/skills", "other")
        self.skill(self.project / ".agents/skills", "broken", text=SECRET)
        self.skill(self.root / ".agents/skills", "missing")
        self.write(self.project / ".agents/mcp.json", SECRET)
        self.write(self.other / "OPINION.md", SECRET)
        self.write(self.project / "sitecustomize.py", "raise SystemExit(9)")
        result = self.run_check("--project", self.other, "--client", "codex", "--strict")
        self.assertEqual([r["target"]["status"] for r in result["routes"]],
                         ["found", "found-other-client", "found-other-scope", "missing", "unknown"])
        self.assertEqual(result["selected_project_id"], core.project_id(self.project))
        self.assertIn("session_loaded", result["unchecked"])
        self.assertEqual(result["routes"][0]["target"]["enabled"], "unknown")
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertEqual(result["summary"]["warnings"], 4)
        for row in result["routes"]:
            self.assertEqual(row["target"]["loaded"], "unknown")
            for item in row["target"]["matches"]:
                self.assertTrue({"ref", "source_id", "file_id"} <= item.keys())
                self.assertEqual(item["loaded"], "unknown")
        self.assertEqual(self.run_check()["routes"][2]["target"]["status"], "missing")
        self.assertIn("仅在其他客户端找到", self.run_check("--client", "codex", output="text", language="zh"))
        self.assertIn("agenthelm inventory --static", self.run_check(output="text"))

    def test_shared_aliases_not_ambiguous_but_different_files_are(self):
        self.skill(self.project / ".agents/skills", "writer")
        self.assertEqual(self.run_check()["routes"][0]["target"]["status"], "found")
        self.skill(self.home / ".codex/skills", "writer")
        result = self.run_check("--client", "codex")
        self.assertEqual(result["routes"][0]["target"]["status"], "ambiguous")

    def test_unsafe_links_unknown_and_invalid_directory(self):
        outside = self.skill(self.other / ".agents/skills", "writer")
        base = self.project / ".agents/skills"
        base.mkdir(parents=True)
        (base / "writer").symlink_to(outside)
        self.assertEqual(self.run_check("--client", "codex")["routes"][0]["target"]["status"], "unknown")
        (self.project / ".opinion").symlink_to(self.other)
        self.assertEqual(self.run_check()["reason"], "routes-unreadable")
        self.assertEqual(self.run_check("--project", self.root / SECRET, code=2)["reason"], "invalid-project")

    def test_damaged_marker_and_conflicts_do_not_leak_text(self):
        self.rules("writer", "writer", "Bad_Name")
        self.assertEqual(self.run_check()["summary"]["errors"], 1)
        result = self.run_check("--strict", code=1)
        self.assertEqual(result["conflicts"][0]["code"], "duplicate_route")
        self.assertEqual(result["routes"][-1]["issues"][0]["code"], "marker_damaged")
        self.write(self.opinion, "")
        self.assertEqual(self.run_check()["routes"], [])

    def test_impact_reuses_snapshot_and_scopes_user_and_project_sources(self):
        self.skill(self.home / ".codex/skills", "writer", SECRET)
        self.write(self.other / "OPINION.md", self.opinion.read_text())
        self.skill(self.other / ".agents/skills", "writer")
        roots = [self.project, self.other]
        before = self.tree()
        snapshot = static.observe_projects(self.home, roots, ["codex"], types="skills")
        user, local = sorted(snapshot["skills"], key=lambda row: row["scope"], reverse=True)
        user["enabled"] = False
        user["extra"] = SECRET
        payload = routes.inventory_input(snapshot, core.project_id(self.project), "codex")
        self.assertNotIn(SECRET, json.dumps(payload))
        self.assertNotIn("mcps", payload)
        with mock.patch.object(static, "observe_projects", side_effect=AssertionError):
            report = routes.route_impacts(MANAGER, snapshot, roots, user["ref"])
            self.assertEqual([r["status"] for r in report["impacts"]], ["disabled", "found"])
            self.assertEqual(report["unknown_projects"], [])
            partial = routes.route_impacts(MANAGER, snapshot, roots[:1], user["ref"])
            self.assertEqual(partial["unknown_projects"], [core.project_id(self.other)])
            scoped = routes.route_impacts(MANAGER, snapshot, roots, local["ref"])
            self.assertEqual([r["project_id"] for r in scoped["impacts"]], [core.project_id(self.other)])
            with self.assertRaises(ValueError):
                routes.route_impacts(MANAGER, snapshot, roots, user["legacy_ref"])
        self.assertEqual(self.tree(), before)

    def test_old_or_missing_plugin_and_corrupt_output_are_unknown(self):
        with mock.patch.object(subprocess, "run") as call:
            for manager in (None, self.other):
                result = routes.check_project(manager, self.project, None)
                self.assertEqual(result["reason"], "opinion-manager-unavailable")
                self.assertIn("opinion-manager", routes.render(result))
            call.assert_not_called()
            call.return_value = subprocess.CompletedProcess([], 0, SECRET, SECRET)
            result = routes.check_project(MANAGER, self.project, None)
            self.assertNotIn(SECRET, str(result))
            self.assertEqual(result["status"], "unknown")
        fallback = routes.check_project(MANAGER, self.project, None)
        self.assertFalse(fallback["inventory"]["provided"])
        self.assertEqual(fallback["routes"][0]["target"]["status"], "unknown")

    def test_unknown_skill_stores_no_false_missing_and_alias_preview(self):
        base = self.skill(self.project / ".agents/skills", "writer")
        copy = self.other / ".agents/skills/writer"
        copy.mkdir(parents=True)
        os.link(base / "SKILL.md", copy / "SKILL.md")
        self.write(self.other / "OPINION.md", self.opinion.read_text())
        roots = [self.project, self.other]
        snapshot = static.observe_projects(self.home, roots, ["codex"], types="skills")
        ref = snapshot["skills"][0]["ref"]
        report = routes.route_impacts(MANAGER, snapshot, roots, ref)
        self.assertEqual({row["project_id"] for row in report["impacts"]}, {core.project_id(p) for p in roots})
        self.assertEqual(self.run_check("--client", "claude-desktop")["routes"][0]["target"]["status"], "unknown")
        self.rules("alias", "real")
        self.skill(self.project / ".agents/skills", "alias", text="---\nname: real\ndescription: PRIVATE\n---\n")
        self.assertEqual([row["target"]["status"] for row in self.run_check()["routes"]], ["unknown", "unknown"])

    def test_optional_readiness_is_source_and_project_bound(self):
        self.skill(self.home / ".codex/skills", "writer")
        snapshot = static.observe_projects(self.home, [self.project], ["codex"], types="skills")
        row, = snapshot["skills"]
        pid = core.project_id(self.project)
        snapshot["checked_at"] = "2026-01-01T00:00:00Z"
        row["status"] = {"plugin_enabled": {"state": "no", "evidence": "setting"}}
        state = mock.Mock()
        with mock.patch.dict(sys.modules, {"agent_pack_capability_state": None}):
            self.assertEqual(routes.static_switches(snapshot, row, pid), {})
        with mock.patch.dict(sys.modules, {"agent_pack_capability_state": state}):
            fact = {"subject": row["ref"], "client": "codex", "kind": "plugin_enabled", "evidence": "setting", "state": "no"}
            state.readiness.return_value = [fact, {**fact, "kind": "loaded", "state": "yes"},
                                           {**fact, "kind": "enabled", "evidence": "client-report"},
                                           {**fact, "kind": "enabled", "subject": "different"}]
            self.assertEqual(routes.static_switches(snapshot, row, core.project_id(self.other)), {})
            result = routes.check_project(MANAGER, self.project, snapshot, "codex")
            state.readiness.assert_called_once_with(snapshot, row)
            self.assertEqual(result["selected_project_id"], pid)
            target = result["routes"][0]["target"]
            self.assertEqual(target["status"], "disabled")
            self.assertIsNone(target["matches"][0]["project_id"])
            self.assertIs(target["matches"][0]["plugin_enabled"], False)
            self.assertEqual(target["matches"][0]["enabled"], "unknown")
            for facts in ([{**fact, "state": "yes"}], [{"kind": "connected", "state": "yes"}], []):
                state.readiness.return_value = facts
                target = routes.check_project(MANAGER, self.project, snapshot, "codex")["routes"][0]["target"]
                self.assertEqual((target["status"], target["enabled"], target["loaded"]), ("found", "unknown", "unknown"))
            state.readiness.side_effect = KeyError("status")
            self.assertEqual(routes.static_switches(snapshot, row, pid), {})
