"""Shared sources and untrusted references have different identity evidence."""
import json
import os
from pathlib import Path
from unittest import mock

from test_assets import ALPHA, BETA, AssetTestCase, assets, case_record, write
from test_asset_privacy import intercept
from test_graph_view import embedded
import asset_policy
import graph_query
import graph_view
import project_real
import search_state


class SourceIdentity(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": "", "HOME": str(self.root.parent / "home"), "XDG_CACHE_HOME": str(self.cache),
            "AGENTHELM_LANG": "zh"}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.profile({"mode": "case-workspace", "assets": {"roots": ["docs"]}})
        self.p = self.project()
        self.path = f"cases/{ALPHA}/docs/report.md"
        self.key = "doc:" + self.path
        self.other = f"cases/{BETA}/docs/report.md"

    def pair(self):
        case_record(self.root, ALPHA, "Public", deliverables=("docs/report.md",),
                    files={"docs/report.md": "# BlueNeedle 共享季度报告",
                           "docs/control.md": "# Control\n[local](report.md)"})
        case_record(self.root, BETA, "Restricted", sensitivity="private", deliverables=("docs/report.md",),
                    files={"docs/report.md": "# SecretBody"})

    def page(self):
        return embedded(Path(graph_view.export(self.p)["path"]).read_text())

    def assert_public(self, data, *, page=False):
        nodes = data["nodes"]
        indexed = {n["node_id"]: n for n in nodes}
        self.assertIn(self.key, indexed.keys())
        doc = indexed[self.key]
        self.assertEqual((doc["source_path"], doc["title"], doc["sensitivity"]),
                         (self.path, "BlueNeedle 共享季度报告", "shared"))
        def key(endpoint):
            return nodes[endpoint]["node_id"] if page else endpoint
        incoming = {(key(e["src"]), e["relation"]) for e in data["edges"] if key(e["dst"]) == self.key}
        self.assertTrue({("case:" + ALPHA, "contains"), ("case:" + ALPHA, "declares_deliverable"),
                         (f"doc:cases/{ALPHA}/docs/control.md", "links_to")} <= incoming)
        for value in (BETA, "SecretBody", "Restricted"):
            self.assertNotIn(value, str(data))

    def test_same_tail_in_independent_cases(self):
        self.pair()
        for mode in (None, "include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                self.assertEqual(assets.find(self.p, ["BlueNeedle"])["results"][0]["path"], self.path)
                self.assert_public(assets.graph_snapshot(self.p, refresh=False))
                for lang, word in (("zh", "季度报告"), ("en", "BlueNeedle")):
                    os.environ["AGENTHELM_LANG"] = lang
                    results = graph_query.search(self.p, word, refresh=False)
                    self.assertEqual([n["node_id"] for n in results["nodes"]], [self.key])
                    self.assertEqual(graph_query.search(self.p, "SecretBody")["total"], 0)
                    detail = graph_query.search(self.p, "SecretBody", include_private=True)
                    self.assertEqual(detail["total"], int(mode != "exclude"))
                    page = self.page()
                    self.assertEqual(page["lang"], lang)
                    self.assert_public(page, page=True)
                self.assertEqual({e["src"] for e in assets.refs(self.p, self.path)["inbound"]},
                                 {f"cases/{ALPHA}/CASE.md", f"cases/{ALPHA}/docs/control.md"})
                self.assert_public(graph_query.neighbors(self.p, self.key))
                self.assertEqual(project_real.RealProvider(self.root, True).overview()["graph"]["visible"], 3)

    def test_only_other_filename_changes(self):
        self.pair()
        assets.rebuild(self.p, private_mode="include")
        private = self.root / self.other
        for name in ("different.md", "report.md", "REPORT.md"):
            with self.subTest(name=name):
                private = private.rename(private.with_name(name))
                self.assert_public(assets.graph_snapshot(self.p))
                self.assertEqual(assets.rebuild(self.p)["action"], "no-op")

    def test_cross_case_links_do_not_publish_the_private_target_or_ambiguous_text(self):
        self.pair()
        write(self.root / "docs/index.md",
              f"---\nsources: [{self.path}, {self.other}]\nsummary: See docs/report.md\n"
              f"aliases: [report.md, {self.other}]\n---\n# Public index\n"
              f"[public]({self.path}#{BETA}) [private]({self.other}) [[report.md]]\n")
        assets.rebuild(self.p, private_mode="include")
        graph = assets.graph_snapshot(self.p)
        self.assert_public(graph)
        source = "doc:docs/index.md"
        index = next(n for n in graph["nodes"] if n["node_id"] == source)
        self.assertEqual((index["summary"], index["meta"]["aliases"]), ("", []))
        links = [e for e in graph["edges"] if e["src"] == source]
        self.assertTrue(any(e["dst"] == self.key and e["relation"] == "links_to" for e in links))
        self.assertTrue(any(e["dst"].startswith("private:") for e in links))
        self.assertFalse(any(e.get("evidence_raw") for e in links))
        lineage = graph_query.lineage(self.p, source)
        self.assertIn(self.key, {n["node_id"] for n in lineage["nodes"]})
        self.assertNotIn(BETA, str(lineage))
        expanded = graph_query.lineage(self.p, source, include_private=True)
        self.assertIn("doc:" + self.other, {n["node_id"] for n in expanded["nodes"]})
        self.assert_public(self.page(), page=True)
        with intercept((self.root / self.other).parent):
            assets.rebuild(self.p, private_mode="exclude")
            self.assert_public(assets.graph_snapshot(self.p, include_private=True))
            self.assertEqual([e["dst"] for e in assets.refs(self.p, "docs/index.md")["outbound"]], [self.path])

    def test_separate_document_policies_and_filename_fallback(self):
        # Exclusion prunes just the restricted file here, not the other Case's whole subtree.
        write(self.root / "docs/team/docs/report.md", "plain text")
        write(self.root / "docs/team/docs/index.md", "# Other\n[report](report.md)")
        write(self.root / "docs/closed/docs/report.md", "---\nsensitivity: private\n---\n# ClosedTitle")
        for mode in (None, "include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                target = "docs/team/docs/report.md"
                indexed = {n["node_id"]: n for n in self.page()["nodes"]}
                self.assertIn("doc:" + target, indexed.keys())
                self.assertEqual(indexed["doc:" + target]["title"], "report.md")
                self.assertNotIn("ClosedTitle", str(indexed))
                self.assertEqual(assets.refs(self.p, target)["inbound"][0]["src"], "docs/team/docs/index.md")
                self.assertEqual(graph_query.search(self.p, "report.md")["total"], 1)

    def test_hard_blocked_namesake_and_normalized_path(self):
        denied = "docs/closed/RÉSUMÉ.md"
        target = "docs/team/Re\u0301sume\u0301.md"
        write(self.root / assets.PROFILE, json.dumps({"work": {"assets": {"roots": ["docs"]}},
                                                    "privacy": {"forbidden_default_reads": [denied]}}))
        hidden = write(self.root / denied, "# NeverOpened")
        write(self.root / target, "# BlueNeedle")
        write(self.root / "docs/index.md", f"---\nsources: [{target}, {denied}]\n---\n[wrong]({denied})")
        with intercept(hidden):
            for mode in (None, "include", "exclude"):
                with self.subTest(mode=mode):
                    assets.rebuild(self.p, private_mode=mode)
                    graph = assets.graph_snapshot(self.p, include_private=True)
                    self.assertNotIn("closed", str(graph))
                    self.assertNotIn("NeverOpened", str(graph))
                    target_id = "doc:" + target
                    self.assertIn(target_id, {n["node_id"] for n in self.page()["nodes"]})
                    sources = graph_query.lineage(self.p, "doc:docs/index.md")
                    self.assertIn(target_id, {n["node_id"] for n in sources["nodes"]})
                    self.assertTrue(all(not e.get("evidence_raw") for e in sources["edges"]))

    def test_forbidden_peer_directory_does_not_own_other_cases_docs(self):
        self.pair()
        denied = f"cases/{BETA}/docs"
        write(self.root / assets.PROFILE, json.dumps({"work": {"mode": "case-workspace"},
                                                    "privacy": {"forbidden_default_reads": [denied]}}))
        with intercept(self.root / denied):
            for mode in (None, "include", "exclude"):
                with self.subTest(mode=mode):
                    assets.rebuild(self.p, private_mode=mode)
                    self.assert_public(self.page(), page=True)
                    self.assertEqual(graph_query.search(self.p, "BlueNeedle")["total"], 1)
                    self.assertNotIn(self.other, str(assets.graph_snapshot(self.p, include_private=True)))

    def test_matching_leaf_cannot_cancel_embedded_record_id(self):
        write(self.root / "docs/MEM-0001.md", "---\nid: MEM-0001\nsensitivity: private\n---\n")
        write(self.root / assets.PROFILE, json.dumps({"memory": {"root": "docs"},
                                                    "work": {"assets": {"roots": ["docs"]}}}))
        secret, near = "参见MEM-0001更新.md", "参见MEM-00012更新.md"
        for name in (secret, near):
            write(self.root / "docs/team" / name, "# Public")
            write(self.root / "docs/closed" / name, "---\nsensitivity: private\n---\n# Secret")
        for mode in (None, "include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                for data in (assets.graph_snapshot(self.p), self.page()):
                    self.assertNotIn(secret, str(data))
                    self.assertIn("doc:docs/team/" + near, {n["node_id"] for n in data["nodes"]})
                if mode == "exclude":
                    self.assertNotIn(secret, str(assets.graph_snapshot(self.p, include_private=True)))

    def test_unambiguous_case_relative_target_but_no_bare_guess(self):
        self.pair()
        case_record(self.root, BETA, "Public2", files={
            "docs/report.md": "---\nsensitivity: private\n---\n# SecretBody"})
        write(self.root / f"cases/{ALPHA}/docs/control.md", "# Control\n[local](docs/report.md)")
        write(self.root / "docs/notes.md", "# Notes\n[[report.md]]")
        assets.rebuild(self.p, private_mode="exclude")
        refs = assets.refs(self.p, self.path)
        self.assertIn(f"cases/{ALPHA}/docs/control.md", {r["src"] for r in refs["inbound"]})
        self.assertEqual(assets.refs(self.p, "docs/notes.md")["outbound"], [])
        self.assertNotIn("SecretBody", str(assets.graph_snapshot(self.p, include_private=True)))

    def test_shared_only_and_private_only(self):
        write(self.root / "docs/team/report.md", "# BlueNeedle")
        assets.rebuild(self.p, private_mode="include")
        self.assertEqual(graph_query.search(self.p, "BlueNeedle")["total"], 1)
        write(self.root / "docs/team/report.md", "---\nsensitivity: private\n---\n# BlueNeedle")
        self.assertEqual(graph_query.search(self.p, "BlueNeedle")["total"], 0)
        self.assertNotIn("BlueNeedle", str(self.page()))
        self.assertEqual(graph_query.search(self.p, "BlueNeedle", include_private=True)["total"], 1)

    def test_old_projection_and_numbers_expire_without_static_cleanup(self):
        self.pair()
        with mock.patch.object(asset_policy, "RULES", 3):
            assets.rebuild(self.p, private_mode="include")
            shown = search_state.search(self.p, ["BlueNeedle"])["results"]
            self.assertTrue(shown)
            self.page()
        state = self.p.state_dir()
        def snapshot():
            return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in state.iterdir()}
        before = snapshot()
        self.assertEqual(project_real.RealProvider(self.root, True).overview()["index"]["status"], "stale")
        self.assertFalse(search_state.load_last(self.p, expected=shown))
        with self.assertRaises(assets.AssetError):
            assets.graph_snapshot(self.p, refresh=False)
        self.assertEqual(snapshot(), before)
        self.assertEqual(assets.rebuild(self.p)["action"], "rebuilt")
        self.assertFalse((state / assets.LAST_NAME).exists())
        self.assertFalse((state / assets.GRAPH_EXPORT_NAME).exists())
        self.assert_public(self.page(), page=True)
