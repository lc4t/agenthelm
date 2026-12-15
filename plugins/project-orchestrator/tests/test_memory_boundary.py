"""#64: intercept reads and traversal, including the subprocess used for health."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from test_memory_startup_detail import DetailCase, SHARED, SCRIPT, memory
import project_real


class StartupBoundaryTests(DetailCase):
    def setUp(self):
        super().setUp()
        self.profile = {"memory": {"provider": "project", "root": "docs/owned", "policy": "policy.json"},
                        "privacy": {"forbidden_default_reads": ["DOCS/NoRead", "cases", ".agent-doc/hidden"]}}
        self.policy = {"startup_bundle": {"max_bytes": 10, "files": ["AGENTS.md"]},
                       "chat_summary": {"path": "docs/summary.md"}}
        self.size = len(self.write("AGENTS.md", "## Move me\n" + SHARED + "\n" + "a" * 1100))
        self.write("docs/public.md", SHARED)
        self.save()

    def save(self):
        self.write(memory.PROJECT_PROFILE, json.dumps(self.profile))
        self.write("policy.json", json.dumps(self.policy))

    def check_report(self, *extra):
        args = memory.build_parser().parse_args(["check", "--project", str(self.project), *extra])
        code, output = memory.run(args)
        result = json.loads(output)
        self.assertEqual(code, 0 if result["ok"] else 1)
        return result

    def test_health_and_cli_never_open_or_list_excluded_paths(self):
        self.write("docs/noread/leak.md", "## CANARY\n" + SHARED)
        for name in ("docs/summary.md", ".agent-doc/chat-summary.md", ".agent-doc/hidden/x.md",
                     "cases/a/CASE.md", "docs/owned/MEM-20260101-001-test.md", "private/m.md"):
            self.write(name, "## CANARY\n" + SHARED)
        self.policy["startup_bundle"]["files"] += ["docs/noread/leak.md", "private/m.md", "docs/owned/MEM-20260101-001-test.md"]
        self.save()
        # Observe the actual child interpreter, not just the parsed health result.
        base = self.project.parent
        (base / "sitecustomize.py").write_text("""
import os, sys
def observe(event, args):
    if event in ('open', 'os.scandir', 'os.listdir') and str(args[0]).startswith(os.environ['FIXTURE'] + '/'):
        with open(os.environ['TRACE'], 'a') as out:
            print(event, os.path.relpath(args[0], os.environ['FIXTURE']), file=out)
sys.addaudithook(observe)
""", encoding="utf-8")
        provider = project_real.RealProvider(self.project, True, offline=True)
        log = base / "trace"
        env = {"PYTHONPATH": str(base), "FIXTURE": str(self.project), "TRACE": str(log)}
        with patch.dict(os.environ, env):
            findings = []
            provider._check_memory(findings, [])
            cli = subprocess.run([sys.executable, str(SCRIPT), "check", "--project", str(self.project)],
                                 capture_output=True, text=True, check=False)
        trace = log.read_text()
        self.assertIn("open AGENTS.md", trace)
        self.assertIn("open docs/public.md", trace)
        self.assertNotRegex(trace, r"owned|noread|summary|hidden|cases|private")
        self.assertNotRegex(cli.stdout + json.dumps(findings), r"owned|noread|summary|hidden|cases/|private/m.md|CANARY")
        self.assertEqual(cli.returncode, 1)
        detail = json.loads(cli.stdout)["problems"][0]["detail"]
        self.assertEqual(detail["total_bytes"], self.size)
        self.assertEqual(detail["candidates"][0]["source"], "docs/public.md")
        self.assertIn("Move me", findings[0]["reason"])

    def test_only_declared_files_count_and_no_index_is_generated(self):
        with patch.object(memory, "load_entries", side_effect=AssertionError), patch.object(memory, "index_lines", side_effect=AssertionError):
            before = self.check_report()
            meta = {"id": "MEM-20260101-001-test", "type": "project", "description": "CANARY", "status": "active",
                    "created": "2026-01-01", "verified_at": "2026-01-01", "schema_version": "1.0"}
            self.write("docs/owned/MEM-20260101-001-test.md", memory.render_entry(meta, "CANARY"))
            self.write("docs/summary.md", "unchanged budget")
            self.assertEqual(before, self.check_report("--root", "docs/other"))
            (self.project / "docs/owned/MEM-20260101-001-test.md").unlink()
            self.assertEqual(before, self.check_report())
            self.assertEqual(before["problems"][0]["detail"]["total_bytes"], self.size)
            self.assertNotIn("index", json.dumps(before))
            self.policy["startup_bundle"]["max_bytes"] = self.size
            self.save()
            self.assertTrue(self.check_report()["ok"])
            self.policy.clear()
            self.save()
            self.assertEqual(self.check_report()["status"], "not-configured")

    def test_overlap_and_summary_metadata_only(self):
        self.write("docs/summary.md", "## CANARY\n")
        self.policy["startup_bundle"]["files"] += ["./AGENTS.md", "docs/summary.md", "gone.md"]
        self.save()
        read = Path.read_bytes

        def observe(path):
            self.assertNotEqual(path.name, "summary.md")
            return read(path)

        with patch.object(Path, "read_bytes", observe):
            result = self.check_report()
        detail = result["problems"][0]["detail"]
        self.assertEqual(detail["total_bytes"], self.size + 10)
        self.assertEqual(len(detail["files"]), 3)
        self.assertEqual(detail["files"][1]["content"], "metadata-only")
        self.assertTrue(detail["files"][2]["missing"])
        self.assertNotIn("CANARY", json.dumps(detail))
        self.assertEqual(detail["files"][0]["percent"], round(self.size * 100 / (self.size + 10), 1))

    def test_no_metadata_probes_below_denied_or_linked_ancestors(self):
        from test_asset_privacy import intercept
        outside = self.project.parent / "outside"
        outside.mkdir()
        (outside / "escape.md").write_text("## CANARY\n" + SHARED)
        (self.project / "docs/link").symlink_to(outside, target_is_directory=True)
        self.write("docs/noread/hidden.md", SHARED)
        self.write("docs/owned/file.md", SHARED)
        self.write("docs/cloud.md", SHARED)
        self.write("docs/excluded.md", SHARED)
        self.write("docs/summary.md", SHARED)
        self.write("docs/blocked/CASE.md", SHARED)
        self.write("private/no.md", SHARED)
        os.link(outside / "escape.md", self.project / "docs/alias.md")
        self.profile["work"] = {"case": {"root": "docs", "state": {"index": "docs/excluded.md"}}}
        self.profile["privacy"]["forbidden_default_reads"].append("docs/blocked/CASE.md")
        self.policy["startup_bundle"]["files"] += ["docs/link/escape.md", "docs/noread/hidden.md", "docs/owned/file.md",
                                                    "docs/cloud.md", "docs/alias.md", "private/no.md", "docs/excluded.md"]
        self.save()
        inode = (self.project / "docs/cloud.md").stat().st_ino
        forbidden = ("docs/noread", "docs/owned", "docs/link/escape.md", "private", "cases", "docs/summary.md",
                     "docs/blocked/CASE.md", "docs/excluded.md")
        with intercept(outside, *(self.project / path for path in forbidden)), \
                patch.object(memory.assets, "_is_dataless", lambda info: info.st_ino == inode):
            result = self.check_report()
        self.assertEqual(result["total_bytes"], self.size)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([p["code"] for p in result["problems"]], ["startup-too-large", "startup-incomplete"])
        self.assertNotRegex(json.dumps(result), r"CANARY|cloud.md|noread|owned|alias.md|excluded.md|escape.md")

    def test_read_failure_keeps_the_overrun_and_other_sections(self):
        self.write("RULES.md", "## Other\nline\n")
        self.policy["startup_bundle"]["files"].append("RULES.md")
        self.save()
        read = Path.read_bytes

        def fault(path):
            if path.name == "AGENTS.md":
                raise PermissionError("CANARY")
            return read(path)

        with patch.object(Path, "read_bytes", fault):
            result = self.check_report()
        detail = result["problems"][0]["detail"]
        self.assertEqual(detail["files"][0]["content"], "unreadable")
        self.assertEqual(detail["sections"][0]["heading"], "## Other")
        self.assertNotIn("CANARY", json.dumps(result))

    def test_policy_and_profile_fail_closed(self):
        from test_asset_privacy import intercept
        self.write("docs/noread/policy.json", json.dumps(self.policy))
        self.profile["memory"]["policy"] = "docs/noread/policy.json"
        self.save()
        with intercept(self.project / "docs/noread", self.project / "docs/owned"):
            with self.assertRaisesRegex(memory.EntryError, "记忆参数文件"):
                self.check_report()
        self.profile["privacy"]["forbidden_default_reads"] = "not-a-list"
        self.save()
        with intercept(self.project / "docs", self.project / "policy.json"):
            with self.assertRaises(memory.EntryError):
                self.check_report()
        self.profile["privacy"] = {}
        self.profile["memory"]["policy"] = "policy.json"
        for broken in ({"files": "AGENTS.md", "max_bytes": 1}, {"files": ["../outside"], "max_bytes": 1},
                       {"files": ["AGENTS.md"], "max_bytes": -1}, {"files": [None], "max_bytes": 1}):
            self.policy["startup_bundle"] = broken
            self.save()
            with self.subTest(broken=broken), self.assertRaises(memory.EntryError):
                self.check_report()
        profile = self.project / memory.PROJECT_PROFILE
        target = self.project.parent / "external.json"
        profile.rename(target)
        profile.symlink_to(target)
        with intercept(target), self.assertRaises(memory.EntryError):
            self.check_report()

    def test_project_policy_under_own_root_and_english_output(self):
        self.profile["memory"]["policy"] = "docs/owned/policy.json"
        self.save()
        self.write("docs/owned/policy.json", json.dumps(self.policy))
        result = subprocess.run([sys.executable, str(SCRIPT), "check", "--project", str(self.project), "--output", "text"],
                                capture_output=True, text=True, env={**os.environ, "AGENTHELM_LANG": "en"})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Checking startup size only", result.stdout)
        self.assertIn("docs/public.md", result.stdout)
        self.assertNotIn("owned", result.stdout)

    def test_managed_index_and_summary_check_stay_separate(self):
        self.profile["memory"]["provider"] = "project-orchestrator"
        self.write("docs/owned/MEM-20260101-001-test.md", "broken")
        self.write("docs/summary.md", "missing sections")
        self.save()
        result = self.check_report()
        self.assertTrue({"unreadable", "summary-section-missing", "startup-too-large"} <= {p["code"] for p in result["problems"]})
        self.assertIn("index_bytes", result)
        self.assertEqual(self.check_report("--startup-only")["scope"], "startup")

    def test_restricted_case_and_document_cannot_supply_candidate_evidence(self):
        from test_asset_privacy import intercept
        self.profile["privacy"] = {}
        self.save()
        self.write("cases/closed/CASE.md", "---\nsensitivity: private\n---\n# CANARY\n")
        self.write("cases/closed/data/match.md", SHARED)
        self.write("docs/public.md", "---\nsensitivity: local-only\n---\n" + SHARED)
        with intercept(self.project / "cases/closed/data"):
            detail = self.check_report()["problems"][0]["detail"]
        self.assertEqual(detail["candidates"], [])
        self.assertNotIn("CANARY", json.dumps(detail))

    def test_summary_only_overrun_still_has_a_runnable_next_step(self):
        self.write("docs/summary.md", "## CANARY\n" * 10)
        self.policy["startup_bundle"]["files"] = ["docs/summary.md"]
        self.save()
        provider = project_real.RealProvider(self.project, True, offline=True)
        findings = []
        provider._check_memory(findings, [])
        self.assertIn("memory.py", findings[0]["next"][0]["label"])
        self.assertNotIn("CANARY", json.dumps(findings))

    def test_policy_override_cannot_open_an_entry_or_the_default_summary(self):
        from test_asset_privacy import intercept
        for rel in ("docs/owned/unrelated.json", "docs/owned/MEM-20260101-001-test.md", ".agent-doc/chat-summary.md"):
            self.write(rel, "CANARY")
            with self.subTest(path=rel), intercept(self.project / rel), self.assertRaises(memory.EntryError):
                self.check_report("--policy", rel)
