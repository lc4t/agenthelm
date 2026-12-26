"""#244. Isolated local ledger, graph projection and cross-process result numbers."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest import mock

from test_assets import AssetTestCase, assets, case_record, write
from test_asset_privacy import intercept
import graph_query as graph
import project_cli
import search_state

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
HOST = RUNTIME.parents[1] / "agent-pack/runtime/agenthelm.py"


class GraphQueries(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        base = self.root.parent
        self.bin = base / "bin"
        self.marker = base / "executed"
        for name in ("list-items", "case-tool", "open", "pbcopy", "xdg-open", "git"):
            write(self.bin / name, f'#!/bin/sh\necho {name} >> "{self.marker}"\n').chmod(0o700)
        env = mock.patch.dict(os.environ, {"HOME": str(base / "home"), "PATH": str(self.bin),
                              "XDG_CACHE_HOME": str(self.cache), "XDG_STATE_HOME": str(base / "state"),
                              "TMPDIR": str(base), "PYTHONDONTWRITEBYTECODE": "1", "AGENTHELM_LANG": "zh"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.profile_path = self.root / assets.PROFILE
        self.settings = {"work": {"mode": "legacy", "case": {"command": ["case-tool"]}},
                         "entry": {"items": {"command": ["list-items"]}}}
        self.configure([])
        self.p = self.project()

    def configure(self, deny):
        self.settings["privacy"] = {"forbidden_default_reads": deny}
        write(self.profile_path, json.dumps(self.settings))

    def tearDown(self):
        self.assertFalse(self.marker.exists())

    def call(self, *args, tool="host", code=0, machine=True):
        entry = [HOST, "project"] if tool == "host" else [RUNTIME / (tool + ".py")]
        result = subprocess.run([sys.executable, *entry, "--project", str(self.root), *args,
                                 *(["--output", "json"] if machine else [])], cwd=self.root,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, (args, result.stderr, result.stdout))
        if machine:
            self.assertEqual(result.stderr, "")
            return json.loads(result.stdout)
        return result.stdout + result.stderr

    def seed(self):
        case_record(self.root, "A", "Alpha", deliverables=["docs/plan.md"], evidence=["docs/plan.md"],
                    files={"docs/plan.md": "# Roadmap\n[bad](docs/missing.md)",
                           "docs/drafts/plan.md": "# Roadmap"})
        write(self.root / "memory/MEM-1.md", "---\nid: MEM-1\ntitle: Alpha 复核\nstatus: active\nsensitivity: shared\n"
              "verified_at: 2025-04-01\nreview_after: 2025-05-01\nupdated_at: 2025-03-01\nsources: [A]\n"
              "supersedes: MEM-2\nconflicts_with: MEM-2\n---\nHiddenBody")
        write(self.root / "memory/MEM-2.md", "---\nid: MEM-2\ntitle: Old\nsensitivity: shared\n"
              "supported_by: MEM-1\n---\n")
        write(self.root / "memory/MEM-3.md", "---\nid: MEM-3\nsensitivity: shared\nsupersedes: MEM-1\n---\n")
        write(self.root / "memory/MEM-4.md", "---\nid: MEM-4\nsensitivity: shared\n---\n")
        write(self.root / assets.SYNONYMS, '{"groups":[["audit","复核"],["alpha","first"]]}')
        assets.rebuild(self.p, private_mode="include")

    def private(self):
        hidden = case_record(self.root, "SealedCase", "SealedTitle", sensitivity="private",
                             files={"docs/SealedFile.md": "---\naliases: [SealedAlias]\nsummary: SealedSummary\n"
                                    "updated_at: 2025-01-01\n---\n# SealedLabel\nSealedBody"})
        case_record(self.root, "B", "Public", files={
            "docs/b.md": "[1](cases/SealedCase/docs/SealedFile.md)\n[2](c.md#cases/SealedCase/docs/SealedFile.md)",
            "docs/c.md": "# Visible"})
        assets.rebuild(self.p, private_mode="include")
        return hidden

    def test_matching_lines_preserve_full_evidence_and_repeated_locations(self):
        line = "related: [CASE-003](docs/three.md)" + "字" * 300
        text = "other source\r\n" + line + "\r\n" + line
        terms = ["source", "related", "CASE-", "CASE-"]
        self.assertEqual(list(graph.matching_lines(text, terms)), [(1, "other source"), (2, line), (3, line)])
        self.assertEqual(list(graph.matching_lines(text, terms, references=["docs/three.md"])),
                         [(2, line), (3, line)])
        self.assertEqual(list(graph.matching_lines(text, terms, references=[])), [])
        for invalid in ([], [""], "CASE-", ["a\nb"]):
            with self.assertRaises(assets.AssetError):
                list(graph.matching_lines(text, invalid))
        with self.assertRaises(assets.AssetError):
            list(graph.matching_lines(text, terms, references=[""]))

    def test_compact_queries_retain_paths_edges_and_machine_contract(self):
        self.seed()
        for args in (("overview",), ("search", "Roadmap"), ("neighbors", "case:A"),
                     ("lineage", "mem:MEM-1"), ("path", "case:A", "mem:MEM-2")):
            with self.subTest(args=args):
                normal = self.call("graph", *args)["data"]
                compact = self.call("graph", *args, "--compact", machine=False)
                self.assertEqual(normal, self.call("graph", *args, "--compact")["data"])
                self.assertIn(normal["visibility"] + "/" + normal["private_mode"], compact)
                self.assertNotIn("HiddenBody", compact)
                numbers = {}
                for num, node in enumerate(normal.get("nodes", []), 1):
                    numbers[node["node_id"]] = num
                    self.assertIn(node["node_id"], compact)
                    if node.get("source_path"):
                        self.assertIn(node["source_path"], compact)
                    if node.get("verified_at"):
                        self.assertIn(node["verified_at"], compact)
                for edge in normal.get("edges", []):
                    self.assertIn(f'{numbers[edge["src"]]} {edge["relation"]} {numbers[edge["dst"]]} ', compact)
                    self.assertIn(edge["origin"] + "/" + edge["evidence_kind"], compact)
        self.assertEqual(self.call("graph", "search", "Roadmap", "--compact", machine=False)
                         .count("cases/A/docs/plan.md"), 1)

    def test_compact_respects_redaction_limits_and_empty_result(self):
        self.private()
        for args in (("overview",), ("search", "--kind", "container"), ("neighbors", "case:B")):
            text = self.call("graph", *args, "--compact", machine=False)
            self.assertNotIn("Sealed", text)
        empty = self.call("graph", "search", "SealedTitle", "--compact", code=1, machine=False)
        self.assertIn(project_cli._("没有匹配节点"), empty)
        limited = self.call("graph", "search", "--kind", "container", "--limit", "1",
                            "--compact", machine=False)
        self.assertIn(project_cli._("已截断"), limited)

    def test_host_five_commands_text_json_no_external_actions_or_project_writes(self):
        self.seed()

        def tree():
            return {f: f.read_bytes() for f in self.root.rglob("*") if f.is_file()}

        before = tree()
        for args in (("overview",), ("search", "audit", "first"), ("neighbors", "case:A", "--depth", "2"),
                     ("lineage", "mem:MEM-1"), ("path", "case:A", "mem:MEM-2")):
            payload = self.call("graph", *args)
            self.assertEqual(payload["data"]["operation"], args[0])
            self.assertNotIn("HiddenBody", str(payload))
            self.assertIn(args[0], self.call("graph", *args, machine=False))
        refs = self.call("refs", "cases/A/docs/plan.md")["data"]
        self.assertTrue(refs["inbound_details"])
        self.assertIn("outbound_details", refs)
        self.assertEqual(before, tree())
        self.assertFalse((self.p.state_dir() / assets.LAST_NAME).exists())

    def test_static_no_provider_no_profile_entry_version_and_empty(self):
        self.profile_path.unlink()
        with mock.patch("subprocess.Popen", side_effect=AssertionError), \
                mock.patch.object(project_cli, "open_provider", side_effect=AssertionError), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(project_cli.main(["--output=json", "graph", "--project", str(self.root), "overview"]), 0)
        self.assertEqual(json.loads(out.getvalue())["data"]["counts"], {})
        self.assertEqual(self.call("graph", "search", "missing", code=1)["data"]["outcome"], "empty")
        case_record(self.root, "Z", "Test")
        self.assertEqual(self.call("graph", "search", "Test")["data"]["private_mode"], "legacy")
        self.settings["entry"]["api"] = 9999
        self.configure([])
        self.assertEqual(self.call("graph", "overview", code=3)["error"]["code"], "runtime-incompatible")
        self.call("graph", "overview", "--demo", "study", code=4)

    def test_overview_bounded_search_role_filters_synonyms_and_scan(self):
        self.seed()
        info = graph.overview(self.p)
        self.assertEqual((info["case_status"], info["due_count"], info["conflict_count"]), ({"active": 1}, 1, 2))
        self.assertIn("mem:MEM-1", info["due"])
        self.assertTrue(info["broken_count"])
        for i in range(25):
            write(self.root / f"memory/MEM-{i+10}.md", "---\nid: " + "长"*180 + str(i) +
                  "\nsensitivity: shared\nsources: [A]\nreview_after: 2000-01-01\n---\n")
        output = self.call("graph", "overview")
        self.assertLessEqual(len(json.dumps(output, ensure_ascii=False, indent=2).encode()), 4096)
        self.assertTrue(output["data"]["truncated"])
        first = graph.search(self.p, "roadmap", kind="document", limit=1)
        self.assertEqual(first["nodes"][0]["subtype"], "deliverable")
        self.assertEqual(first["total"], 2)
        self.assertTrue(first["truncated"])
        self.assertEqual(graph.search(self.p, "audit first", kind="memory", status="active",
                                      sensitivity="shared", updated_after="2025-03-01")["nodes"][0]["node_id"], "mem:MEM-1")
        self.assertFalse(graph.search(self.p, "audit", updated_after="2025-03-02")["nodes"])
        self.assertFalse(graph.search(self.p, "HiddenBody", include_private=True)["nodes"])
        with mock.patch.object(assets.asset_graph, "_search_table", side_effect=self.scan_table):
            assets.rebuild(self.p, force=True)
            result = graph.search(self.p, "audit first")
            self.assertEqual((result["search_backend"], result["total"]), ("scan", 1))

    @staticmethod
    def scan_table(db):
        db.execute("CREATE TABLE fts_nodes(node_id,title,summary,tags,aliases,grams)")
        return "scan"

    def test_byte_limit_preserves_connecting_edges_and_marks_truncated(self):
        header = "---\ntitle: " + "测试"*100 + "\nsummary: " + "配置"*160 + "\n---\n"
        case_record(self.root, "A", "Shared", files={f"docs/{i}.md": header for i in range(120)})
        for result in (graph.neighbors(self.p, "case:A", limit=100), graph.search(self.p, "测试", limit=100)):
            self.assertTrue(result["truncated"])
            self.assertLess(len(json.dumps({"data": result}, ensure_ascii=False, indent=2).encode()), graph.MAX_BYTES)
            self.assertGreater(len(result["nodes"]), 1)
            if result["operation"] == "neighbors":
                self.assertEqual({edge["dst"] for edge in result["edges"]},
                                 {n["node_id"] for n in result["nodes"][1:]})

    def test_neighbors_parallel_evidence_directions_multiple_seeds_and_cycles(self):
        self.seed()
        result = graph.neighbors(self.p, ["case:A", "mem:MEM-2"], depth=2, direction="out")
        self.assertEqual(result, graph.neighbors(self.p, ["case:A", "mem:MEM-2"], depth=2, direction="out"))
        self.assertEqual([n["depth"] for n in result["nodes"][:2]], [0, 0])
        self.assertEqual({e["relation"] for e in result["edges"] if e["dst"] == "doc:cases/A/docs/plan.md"},
                         {"contains", "declares_deliverable", "declares_evidence"})
        filtered = graph.neighbors(self.p, "case:A", direction="in", relations=["supported_by"])
        self.assertEqual([e["evidence_kind"] for e in filtered["edges"]], ["sources"])
        lineage = graph.lineage(self.p, "mem:MEM-1")
        self.assertEqual({n["node_id"] for n in lineage["nodes"]}, {"mem:MEM-1", "mem:MEM-2", "case:A"})
        self.assertEqual(lineage["nodes"][0]["verified_at"], "2025-04-01")
        self.assertEqual(len(lineage["edges"]), 4)
        self.assertTrue(graph.lineage(self.p, "mem:MEM-1", limit=2)["truncated"])
        with mock.patch.object(graph, "MAX_EVIDENCE", 1):
            result = graph.neighbors(self.p, "case:A")
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["edges"]), 1)

    def test_shortest_path_zero_reverse_unreachable_and_budget_exhaustion(self):
        self.seed()
        start, end = "case:A", "mem:MEM-2"
        route = graph.path(self.p, start, end)
        self.assertEqual(route["hops"], 2)
        self.assertEqual([n["node_id"] for n in route["nodes"]], [start, "mem:MEM-1", end])
        self.assertEqual(route["edges"][0]["dst"], start)
        self.assertEqual(graph.path(self.p, start, start)["hops"], 0)
        self.assertEqual(graph.path(self.p, start, end, direction="out")["outcome"], "no_path")
        self.assertEqual(graph.path(self.p, start, "mem:MEM-4")["outcome"], "no_path")
        self.assertTrue(graph.path(self.p, start, end, limit=2)["truncated"])
        for name in ("MAX_STEPS", "MAX_VISITS", "MAX_NODES", "MAX_EDGES"):
            with mock.patch.object(graph, name, 1):
                result = graph.path(self.p, start, end)
                self.assertIn(result["outcome"], ("graph_limit", "traversal_limit"))
                self.assertTrue(result["truncated"])

    def test_redaction_terms_paths_evidence_local_number_is_not_graph_consent(self):
        hidden = self.private()
        local = search_state.search(self.p, ["SealedFile"])
        self.assertEqual(local["files"], 1)
        self.assertTrue(search_state.load_last(self.p))
        masked = graph.search(self.p, sensitivity="private")
        key = masked["nodes"][0]["node_id"]
        self.assertTrue(key.startswith("private:"))
        self.assertNotIn("Sealed", str(masked))
        self.assertIn("Sealed", str(graph.neighbors(self.p, key, include_private=True)))
        self.assertNotIn("Sealed", str(graph.neighbors(self.p, key)))
        for word in ("SealedAlias", "SealedTitle", "SealedFile", "SealedSummary", "SealedBody"):
            self.assertFalse(graph.search(self.p, word)["nodes"])
        self.assertFalse(graph.search(self.p, updated_after="2000-01-01", sensitivity="private")["nodes"])
        for result in (graph.overview(self.p), graph.neighbors(self.p, "case:B", depth=3),
                       graph.lineage(self.p, key), graph.path(self.p, key, "case:B")):
            self.assertNotIn("Sealed", str(result))
        private = self.call("graph", "search", "SealedAlias", "--include-private")["data"]
        self.assertNotEqual(private["cache_key"], masked["cache_key"])
        self.assertIn("SealedSummary", str(private))
        self.assertNotIn("SealedBody", str(private))
        self.assertNotIn("Sealed", self.call("graph", "neighbors", "case:B", "--depth", "3", machine=False))
        self.assertTrue(search_state.load_last(self.p))
        with intercept(hidden / "docs"):
            assets.rebuild(self.p, private_mode="exclude")
            self.assertFalse(graph.search(self.p, "SealedAlias", include_private=True)["nodes"])
            self.assertFalse(search_state.load_last(self.p))
        for tool in ("wf", "host"):
            for key in "ofcpvr":
                self.assertNotIn("Sealed", self.call(key, "1", tool=tool, machine=False, code=1))

    def test_failures_restart_policy_rules_and_no_refresh_do_not_revive_old_numbers(self):
        hidden = self.private()
        for failure in ("early", "write", "strict", "rule"):
            self.configure([])
            self.assertTrue(search_state.search(self.p, ["SealedFile"])["results"])
            last = self.p.state_dir() / assets.LAST_NAME
            self.configure(["cases/SealedCase", assets.SYNONYMS.as_posix()])
            with intercept(hidden, self.root / assets.SYNONYMS):
                if failure == "strict":
                    with self.assertRaises(assets.AssetError):
                        graph.search(self.p, "SealedFile", refresh=False, include_private=True)
                    with self.assertRaises(assets.AssetError):
                        assets.find(self.p, ["SealedBody"], content=True, refresh=False)
                elif failure == "rule":
                    with mock.patch.object(assets.asset_policy, "RULES", -1):
                        self.assertFalse(search_state.load_last(self.project()))
                else:
                    with mock.patch.object(assets, "Inventory" if failure == "early" else "_write_database",
                                           side_effect=assets.AssetError("fail") if failure == "early" else sqlite3.Error):
                        with self.assertRaises(assets.AssetError):
                            assets.rebuild(self.p)
                if failure in ("strict", "rule"):
                    self.assertTrue(last.exists())  # read-only rejection preserves managed artifacts
                    self.assertFalse(search_state.load_last(self.project()))
                    self.assertEqual(assets.rebuild(self.p)["action"], "rebuilt")
                self.assertFalse(last.exists())
                self.assertFalse(graph.search(self.p, "SealedFile", include_private=True)["nodes"])
            self.configure([])
            self.assertFalse(search_state.load_last(self.project()))
            self.call("p", "1", code=1)
        self.assertTrue(search_state.search(self.p, ["SealedFile"])["results"])
        with mock.patch.object(assets, "_write_database", side_effect=sqlite3.Error):
            with self.assertRaises(assets.AssetError):
                assets.rebuild(self.p, private_mode="exclude")
        self.call("graph", "overview", "--no-refresh", code=4)
        self.assertEqual(self.call("graph", "overview")["data"]["private_mode"], "exclude")
        self.call("o", "1", tool="wf", code=1)

    def test_policy_changes_between_search_and_saving_or_reusing_numbers(self):
        hidden = self.private()
        groups = search_state.search(self.p, ["SealedFile"])["results"]
        self.configure(["cases/SealedCase"])
        with intercept(hidden):
            with self.assertRaises(assets.AssetError):
                search_state.save_last(self.p, groups)
            self.assertFalse(search_state.load_last(self.p, expected=groups))
        self.configure([])
        self.assertFalse(search_state.load_last(self.project()))
        search_state.search(self.p, ["SealedFile"])
        with mock.patch.object(assets.asset_policy, "RULES", -1):
            self.assertFalse(search_state.load_last(self.p))
        self.assertFalse(search_state.load_last(self.project()))

    def test_unknown_ids_invalid_inputs_and_flags_never_echo(self):
        self.private()
        for options in (("neighbors", "case:SealedCase"), ("lineage", "case:SealedCase"),
                        ("path", "case:B", "case:SealedCase")):
            self.assertNotIn("Sealed", str(self.call("graph", *options, code=1)))
        for options in (("neighbors", "case:B", "--depth", "4"), ("neighbors", "case:B", "--relations", "Sealed"),
                        ("search", "--kind", "Sealed"), ("search", "Sealed", "--updated-after", "not-a-date"),
                        ("search", "Sealed", "--include-p"), ("search", "Sealed", "--limit", "0"),
                        ("search",), ("path", "Sealed"), ("overview", "--index-private")):
            self.assertNotIn("Sealed", str(self.call("graph", *options, code=2)))
        self.configure(["cases/SealedCase"])
        self.assertNotIn("Sealed", str(self.call("graph", "search", "Sealed", "--no-refresh", code=4)))
        self.call("o", "1", code=1)
