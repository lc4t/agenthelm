"""Projection, access and performance fixtures for the built-in graph."""
from contextlib import closing
import json
import os
import platform
import sqlite3
import time
from unittest import mock

from test_asset_privacy import intercept
from test_cache_versions import seed_v2
from test_assets import AssetTestCase, assets, case_record, write


class Graph(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / "state")})
        environment.start()
        self.addCleanup(environment.stop)
        git = mock.patch.object(assets, "_git", return_value=None)
        git.start()
        self.addCleanup(git.stop)
        self.settings = {"work": {"case": {"id_pattern": "^REQ-[0-9]+$"}, "assets": {"roots": ["docs"]}},
                         "memory": {"provider": "project-orchestrator", "root": "notes"}, "sop": {"root": "flows"}}
        self.configure()
        self.p = self.project()

    def configure(self):
        write(self.root / assets.PROFILE, json.dumps(self.settings))

    def sources(self):
        self.case = case_record(self.root, "REQ-1", "季度知识图谱 Quarterly Report", deliverables=("docs/plan.md",),
                                evidence=("docs/plan.md",), files={"docs/plan.md": "# Plan\n"})
        with (self.case / "CASE.md").open("a") as f:
            f.write("[plan](docs/plan.md) [[plan]]\n")
        write(self.root / "docs/team/summary.md", "---\ntags: [报告, review]\naliases: [总结, Notes]\n"
              "summary: 业务观察\n---\n# Team\nsee REQ-1\n")
        write(self.root / "notes/MEM-a.md", "---\nid: MEM-a\ntype: assumption\nstatus: retired\n"
              "sensitivity: shared\ndescription: Old data\n---\n")
        write(self.root / "notes/MEM-b.md", "---\nid: MEM-b\ntype: conflict\nstatus: active\n"
              "sensitivity: shared\ndescription: 知识来源 Knowledge\nobserved_at: 2026-01-02\n"
              "verified_at: 2026-01-07\nreview_after: 2026-03-01\nsources:\n  - REQ-1\n"
              "  - docs/team/summary.md\nsupersedes: MEM-a\nconflicts_with: [MEM-a]\n---\nNeverIndexBody")
        write(self.root / "flows/check/SOP.md", "---\nid: check\ntitle: 核对流程\nsensitivity: shared\n"
              "status: active\nsources: [cases/REQ-1/CASE.md]\n---\n")
        assets.rebuild(self.p, private_mode="exclude")

    def snapshot(self, **kwargs):
        return assets.graph_snapshot(self.p, refresh=False, **kwargs)

    def test_nodes_evidence_dates_and_determinism(self):
        self.sources()
        graph = self.snapshot()
        nodes = {n["node_id"]: n for n in graph["nodes"]}
        self.assertEqual({n["kind"] for n in nodes.values()}, {"container", "document", "memory", "sop", "topic"})
        self.assertEqual(nodes["mem:MEM-b"]["subtype"], "conflict")
        self.assertEqual(nodes["mem:MEM-b"]["review_after"], "2026-03-01")
        self.assertEqual(nodes["sop:check"]["provider"], "builtin:sop")
        self.assertNotIn("NeverIndexBody", json.dumps(graph))
        relations = {(e["src"], e["dst"], e["relation"]) for e in graph["edges"]}
        for relation in ("contains", "declares_deliverable", "declares_evidence", "links_to"):
            self.assertIn(("case:REQ-1", "doc:cases/REQ-1/docs/plan.md", relation), relations)
        self.assertEqual({e["evidence_kind"] for e in graph["edges"] if e["relation"] == "links_to"},
                         {"link", "wikilink"})
        self.assertIn(("mem:MEM-b", "mem:MEM-a", "supersedes"), relations)
        self.assertIn(("mem:MEM-b", "mem:MEM-a", "conflicts_with"), relations)
        self.assertIn(("mem:MEM-b", "case:REQ-1", "supported_by"), relations)
        self.assertIn(("sop:check", "case:REQ-1", "supported_by"), relations)
        self.assertIn(("mem:MEM-b", "doc:docs/team/summary.md", "supported_by"), relations)
        self.assertIn(("doc:docs/team/summary.md", "case:REQ-1", "mentions_case"), relations)
        self.assertIn(("doc:docs/team/summary.md", "topic:报告", "tagged_as"), relations)
        self.assertEqual(assets.rebuild(self.p, force=True)["action"], "rebuilt")
        self.assertEqual(self.snapshot(), graph)
        self.assertEqual(assets.find(self.p, ["Knowledge"])["files"], 0)

    def test_search(self):
        self.sources()
        self.assert_search()

    def assert_search(self):
        for word in ("知识图", "图谱", "图", "quarterly"):
            self.assertEqual(self.snapshot(terms=[word])["nodes"][0]["node_id"], "case:REQ-1")
        for word in ("总结", "review", "观察"):
            self.assertEqual(self.snapshot(terms=[word], kind="document")["nodes"][0]["title"], "Team")
        filters = dict(kind="memory", sensitivity="shared", status="active", time_field="observed_at")
        self.assertEqual(len(self.snapshot(terms=["知识", "Knowledge"], since="2026-01-01", **filters)["nodes"]), 1)
        self.assertFalse(self.snapshot(until="2026-01-01", **filters)["nodes"])

    def test_no_fts5(self):
        class NoFTS(sqlite3.Connection):
            def execute(self, sql, *args):
                if "CREATE VIRTUAL TABLE" in sql:
                    raise sqlite3.OperationalError("no such module: fts5")
                return super().execute(sql, *args)

        real = sqlite3.connect
        with mock.patch.object(sqlite3, "connect", lambda *a, **kw: real(*a, **kw, factory=NoFTS)):
            self.sources()
            self.assertEqual(assets.status(self.p)["search_backend"], "scan")
            self.assert_search()

    def test_redaction_and_private_index_are_independent(self):
        case_record(self.root, "REQ-42", "SealedReport", sensitivity="private",
                    deliverables=("docs/SealedName.md",), files={"docs/SealedName.md": "# SealedTitle"})
        write(self.root / "docs/dept/public.md", "# Public\n[see](cases/REQ-42/docs/SealedName.md)\n")
        write(self.root / "notes/MEM-sensitive.md", "---\nid: MEM-sensitive\ndescription: SealedMemo\n---\n")
        assets.rebuild(self.p, private_mode="include")
        graph = self.snapshot()
        self.assertNotIn("Sealed", json.dumps(graph))
        for row in graph["nodes"]:
            if row["sensitivity"] == "private":
                self.assertEqual(set(row), {"node_id", "kind", "status", "sensitivity"})
        self.assertTrue(any(e["dst"].startswith("private:") for e in graph["edges"]))
        self.assertFalse(self.snapshot(terms=["SealedTitle"])["nodes"])
        private = self.snapshot(include_private=True)
        self.assertNotEqual(private["cache_key"], graph["cache_key"])
        self.assertIn("SealedMemo", json.dumps(private))
        self.assertEqual(len(self.snapshot(terms=["SealedTitle"], include_private=True)["nodes"]), 1)
        assets.rebuild(self.p, private_mode="exclude")
        self.assertNotIn("Sealed", json.dumps(self.snapshot(include_private=True)))
        self.assertNotIn(b"Sealed", (self.p.state_dir() / assets.DB_NAME).read_bytes())

    def test_policy_and_provider_changes_reject_stale_snapshots(self):
        self.sources()
        original = self.snapshot()["cache_key"]
        self.settings["memory"] = {"provider": "project", "root": "notes", "index_command": "never-run"}
        self.settings["privacy"] = {"forbidden_default_reads": ["flows"]}
        self.configure()
        with intercept(self.root / "notes", self.root / "flows"), mock.patch("subprocess.run", side_effect=AssertionError):
            with self.assertRaises(assets.AssetError):
                self.snapshot()
            graph = assets.graph_snapshot(self.p)
            self.assertNotEqual(original, graph["cache_key"])
            self.assertFalse({"sop", "memory"} & {node["kind"] for node in graph["nodes"]})
        with mock.patch.object(assets.asset_policy, "RULES", 33):
            self.assertEqual(assets.status(self.p)["status"], "stale")

    def test_v2_and_unselected_do_not_expand_scope(self):
        db = self.p.state_dir(create=True) / assets.DB_NAME
        with closing(sqlite3.connect(db)) as connection:
            connection.executescript("PRAGMA user_version=2; CREATE TABLE files(path); INSERT INTO files VALUES('old');")
        with intercept(self.root / "notes", self.root / "flows"):
            with self.assertRaises(assets.AssetError):
                self.snapshot()
            before = db.read_bytes()
            with self.assertRaises(assets.AssetError):
                assets.graph_snapshot(self.p)
            self.assertEqual(db.read_bytes(), before)
            db.rename(db.parent.parent / "unverified")
            seed_v2(db.parent, self.root)
            self.assertEqual(assets.graph_snapshot(self.p)["nodes"], [])
            self.assertEqual(assets.rebuild(self.p)["action"], "no-op")
        with closing(sqlite3.connect(db)) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)

    def test_benchmark(self):
        for i in range(120):
            case_record(self.root, f"REQ-{i}", f"Quarterly 计划 {i}", deliverables=("docs/plan-0.md",),
                        files={f"docs/plan-{j}.md": f"# Doc {j} 季度报告\nREQ-{(i+1)%120}\n" for j in range(4)})
            write(self.root / f"notes/MEM-{i}.md", f"---\nid: MEM-{i}\nsensitivity: shared\ndescription: 记录 {i}\n"
                  f"sources: [REQ-{i}]\n---\n")
        start = time.perf_counter()
        full = assets.rebuild(self.p, private_mode="exclude")
        split = time.perf_counter()
        incremental = assets.rebuild(self.p)
        end = time.perf_counter()
        graph = self.snapshot()
        print(platform.system(), platform.machine(), platform.python_version(), sqlite3.sqlite_version,
              graph["search_backend"], len(graph["nodes"]), len(graph["edges"]), "full", round(split-start, 4),
              "no-op", round(end-split, 4))
        self.assertEqual((full["action"], incremental["action"]), ("rebuilt", "no-op"))
        self.assertEqual(len(graph["nodes"]), 720)
        self.assertLess(split-start, 3)

    def test_invalid_regex_and_read_only_external_memory_under_scanned_parent(self):
        self.settings["work"]["case"]["id_pattern"] = "["
        self.configure()
        with self.assertRaises(assets.AssetError):
            self.project()
        self.settings["work"]["case"]["id_pattern"] = "T-[0-9]+"
        self.settings["memory"] = {"provider": "project", "root": "docs/managed"}
        self.configure()
        write(self.root / "docs/managed/MEM-x.md", "# Unreadable")
        with intercept(self.root / "docs/managed"):
            self.assertEqual(assets.rebuild(self.p, private_mode="include")["file_count"], 0)
            self.assertEqual(self.snapshot(include_private=True)["nodes"], [])

    def test_default_scope_and_malformed_records_stay_restricted(self):
        case_record(self.root, "legacy", "Private Topic", sensitivity="local-only",
                    files={"docs/data.md": "# Private Doc"})
        write(self.root / "cases/unknown/CASE.md", "---\ntitle: Hidden\n---\n")
        graph = assets.graph_snapshot(self.p)
        self.assertTrue(graph["nodes"])
        self.assertEqual({n["sensitivity"] for n in graph["nodes"]}, {"private"})
        self.assertFalse(self.snapshot(terms=["Hidden"])["nodes"])
        self.assertEqual(assets.find(self.p, ["Private Topic"])["files"], 2)
