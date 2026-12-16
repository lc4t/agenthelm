"""The route checker accepts reduced evidence and never forwards rule bodies or raw inventory."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inbox_routes import RouteBase
from test_inbox import SCRIPT


class OpinionRouteCheck(RouteBase):
    def check(self, inventory=None, *, code=0, file=False, language="en"):
        args = [sys.executable, str(SCRIPT), "routes", "check", "--project", str(self.root)]
        stdin = None
        if inventory is not None:
            stdin = json.dumps(inventory)
            if file:
                path = self.root / "inventory.json"
                path.write_text(stdin)
                args.extend(["--inventory", str(path)])
                stdin = None
            else:
                args.extend(["--inventory", "-"])
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=10, cwd=self.root,
                                env={"HOME": str(self.root), "AGENTHELM_LANG": language,
                                     "PYTHONDONTWRITEBYTECODE": "1", "PATH": ""})
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("PRIVATE", result.stdout)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        return json.loads(result.stdout)

    def test_optional_inventory_and_unsupported_schema(self):
        self.route("PRIVATE")
        result = self.check()
        self.assertEqual(result["routes"][0]["target"]["status"], "unknown")
        self.assertIn("skill_exists", result["unchecked"])
        for schema in (2, True, "PRIVATE"):
            self.assertIn("schema_version", self.check({"schema_version": schema, "skills": []}, code=2)["error"])

    def test_only_protocol_fields_and_static_evidence_survive(self):
        identity = self.route("PRIVATE", route_final=True)["id"]
        skill = {"name": "humanizer-zh", "client": "codex", "scope": "user", "evidence": "file",
                 "source_id": "PRIVATE", "ref": "PRIVATE", "description": "PRIVATE", "loaded": "yes"}
        for state, expected in ((False, "disabled"), (True, "found"), ("unknown", "found")):
            payload = {"schema_version": 1, "skills": [{**skill, "enabled": state}], "mcps": ["PRIVATE"]}
            result = self.check(payload, file=True, language="zh")
            route = result["routes"][0]
            self.assertEqual((route["rule"], route["status"]), (identity, "pending"))
            self.assertEqual(route["target"]["status"], expected)
            self.assertEqual(route["target"]["matches"][0]["loaded"], "unknown")
        self.assertEqual(self.check({"schema_version": 1, "skills": [{**skill, "evidence": "PRIVATE"}]})
                         ["routes"][0]["target"]["status"], "unknown")

    def test_rules_are_read_from_this_directory_only(self):
        self.route("PRIVATE")
        self.root = self.root / "child"
        self.root.mkdir()
        self.assertEqual(self.check()["routes"], [])
        (self.root / "OPINION.md").write_text("## User-defined rules\nUnstructured skill PRIVATE\n")
        self.assertEqual(self.check()["summary"]["unstructured"], 1)

    def test_invalid_candidate_or_damaged_store_is_not_a_clean_result(self):
        self.route("PRIVATE")
        store = self.root / ".opinion/inbox.json"
        data = json.loads(store.read_text())
        next(iter(data["candidates"].values()))["route"]["skill"] = "PRIVATE"
        for text in (json.dumps(data), "PRIVATE"):
            store.write_text(text)
            self.assertFalse(self.check(code=2)["ok"])
