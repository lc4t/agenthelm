"""Synthetic records and cloud markers. No cloud provider or desktop program."""
import builtins
import io
import json
import os
from pathlib import Path
from unittest import mock

from test_asset_privacy import intercept
from test_assets import AssetTestCase, assets, write
import asset_policy
import graph_query
import graph_view
import project_real
import search_state


class Overlap(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.root.parent / "home"), "XDG_CACHE_HOME": str(self.cache),
            "AGENTHELM_LANG": "zh", "PATH": ""}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.config = {"work": {"assets": {"roots": ["docs"]}},
                       "memory": {"root": "docs/store"}, "sop": {"root": "docs/flows"}}
        self.save()
        self.p = self.project()
        self.page = self.p._cache_dir() / assets.GRAPH_EXPORT_NAME

    def save(self):
        write(self.root / assets.PROFILE, json.dumps(self.config))

    def home(self):
        return project_real.RealProvider(self.root, True).overview()

    def test_overlapping_records_keep_local_search_but_hide_metadata(self):
        mem = "docs/store/MEM-Canary.md"
        sop = "docs/flows/CanaryFlow/SOP.md"
        write(self.root / mem, "---\nid: MEM-Canary\ndescription: CanaryMemo\ntags: [CanaryTag]\n---\n# CanaryHead")
        write(self.root / sop, "---\nid: CanaryFlow\ntitle: CanaryTitle\nsummary: CanarySummary\n---\n")
        write(self.root / "docs/ref.md", f"---\naliases: [{mem}]\nsummary: {sop}\ntags: [MEM-Canary]\n---\n"
              f"[memory]({mem}) [flow]({sop}) [[MEM-Canary]]\n")
        for mode in (None, "include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                local = assets.find(self.p, ["Canary"])
                self.assertEqual(local["files"], 0 if mode == "exclude" else 2)
                expanded = assets.graph_snapshot(self.p, include_private=True)
                if mode == "exclude":
                    self.assertNotIn("Canary", str(expanded))
                    self.assertEqual(assets.refs(self.p, "docs/ref.md")["outbound"], [])
                else:
                    self.assertIn("CanaryMemo", str(expanded))
                    self.assertIn("CanarySummary", str(expanded))
                    self.assertIn(mem, str(assets.refs(self.p, "docs/ref.md")["outbound"]))
                self.assertNotIn("Canary", str(assets.graph_snapshot(self.p)))
                self.assertEqual(graph_query.search(self.p, "CanaryMemo")["nodes"], [])
                self.assertNotIn("Canary", str(graph_query.neighbors(self.p, ["doc:docs/ref.md"])))
                self.assertNotIn("Canary", str(graph_query.overview(self.p)))
                graph_view.export(self.p)
                self.assertNotIn("Canary", self.page.read_text())
                data = self.home()
                self.assertNotIn("Canary", str(data))
                self.assertIn(data["index"]["file_count"], (None, 1))

    def test_unrelated_record_filenames_cannot_expose_restricted_ids(self):
        memory = write(self.root / "docs/store/MEM-0001.md", "---\nid: CanaryMemo\n---\n")
        flow = write(self.root / "docs/flows/Run/SOP.md", "---\nid: CanaryFlow\n---\n")
        write(self.root / "docs/ref.md", "---\naliases: [CanaryFlow]\ntags: [CanaryMemo]\n---\n")
        for mode in (None, "include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                self.assertNotIn("Canary", str(assets.graph_snapshot(self.p)))
                graph_view.export(self.p)
                self.assertNotIn("Canary", self.page.read_text())
                self.assertEqual("Canary" in str(assets.graph_snapshot(self.p, include_private=True)),
                                 mode != "exclude")
        # A changed excluded header changes masking, even when the file list stays unchanged.
        for path in (memory, flow):
            write(path, "---\nid: Other\n---\n")
        with self.assertRaises(assets.AssetError):
            assets.graph_snapshot(self.p, refresh=False)

    def test_han_text_preserves_similar_ids_but_hides_adjacent_restricted_references(self):
        self.config["name"] = "参见MEM-0001更新"
        self.save()
        write(self.root / "docs/store/MEM-0001.md", "---\nid: MEM-0001\nsensitivity: private\n---\n")
        write(self.root / "docs/flows/Flow/SOP.md", "---\nid: SOP-045\nsensitivity: private\n---\n")
        write(self.root / "docs/ref.md", "---\nsummary: 参见MEM-0001更新\n"
              "aliases: [参见SOP-045更新, SOP-045-free]\ntags: [按MEM-0001执行, MEM-00012]\n---\n"
              "[ref](docs/见MEM-0001记录.md) [flow](docs/flows/Flow/SOP.md)\n")
        write(self.root / "docs/见MEM-0001记录.md", "# Details")
        write(self.root / "docs/按SOP-045执行.md", "# More")
        for mode in (None, "include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                snapshot = assets.graph_snapshot(self.p)
                graph_view.export(self.p)
                for output in (str(snapshot), self.page.read_text(), str(self.home()),
                               str(graph_query.neighbors(self.p, ["doc:docs/ref.md"]))):
                    self.assertNotRegex(output.casefold(), "mem-0001(?!2)|sop-045(?!-free)")
                self.assertIn("MEM-00012", str(snapshot))
                self.assertIn("SOP-045-free", self.page.read_text())
                expanded = assets.graph_snapshot(self.p, include_private=True)
                if mode == "exclude":
                    self.assertNotRegex(str(expanded).casefold(), "mem-0001(?!2)|sop-045(?!-free)")
                    self.assertFalse(assets.refs(self.p, "docs/ref.md")["outbound"])
                else:
                    self.assertIn("mem:MEM-0001", str(expanded))
                    self.assertTrue(assets.find(self.p, ["见MEM-0001记录"])["files"])

    def test_custom_ids_in_chinese_titles_aliases_and_tags(self):
        write(self.root / "docs/store/MEM-0001.md", "---\nid: SecretMemo77\nsensitivity: private\n---\n")
        write(self.root / "docs/flows/Run/SOP.md", "---\nid: SecretFlow77\nsensitivity: private\n---\n")
        write(self.root / "docs/ref.md", "---\naliases: [中文SecretFlow77结束, SecretFlow77]\n"
              "tags: [前缀SecretMemo77后缀, SecretMemo77]\ntitle: 关联SecretMemo77记录\n---\n")
        for mode in ("include", "exclude"):
            with self.subTest(mode=mode):
                assets.rebuild(self.p, private_mode=mode)
                graph_view.export(self.p)
                for key in ("SecretMemo77", "SecretFlow77"):
                    self.assertNotIn(key, self.page.read_text())
                    self.assertFalse(graph_query.search(self.p, key)["nodes"])
                    self.assertNotIn(key, str(self.home()))
                    if mode == "exclude":
                        self.assertNotIn(key, str(assets.graph_snapshot(self.p, include_private=True)))

    def test_matching_roots_case_variants_and_private_parent(self):
        self.config.update(memory={"root": "cases/C/docs"}, sop={"root": "cases/C/docs"})
        self.save()
        write(self.root / "cases/C/CASE.md", "---\nsensitivity: private\n---\n")
        write(self.root / "cases/C/docs/MEM-Canary.md", "---\nid: X\nsensitivity: shared\n---\n")
        write(self.root / "cases/C/docs/Canary/SOP.md", "---\nid: Y\nsensitivity: shared\n---\n")
        assets.rebuild(self.p, private_mode="include")
        self.assertNotIn("Canary", str(assets.graph_snapshot(self.p)))
        self.config.update(memory={"root": "DOCS"}, sop={"root": "docs"})
        self.save()
        write(self.root / "docs/MEM-Canary.md", "---\nid: MEM-Z\n---\n")
        write(self.root / "docs/Canary/sop.md", "---\nid: Z\n---\n")
        self.assertNotIn("Canary", str(assets.graph_snapshot(self.p)))

    def test_no_legacy_expansion_and_no_managed_store_reads(self):
        self.config.update(memory={"root": "outside"}, sop={"root": "flows"})
        self.save()
        with intercept(self.root / "outside", self.root / "flows"):
            self.assertFalse(assets.graph_snapshot(self.p)["nodes"])
            self.home()
        self.config.update(memory={"root": "docs/store", "provider": "project"}, sop={"root": "docs/store"})
        self.save()
        write(self.root / "docs/store/MEM-Canary.md", "# Canary")
        with intercept(self.root / "docs/store"):
            for mode in (None, "include", "exclude"):
                assets.rebuild(self.p, private_mode=mode)
                self.assertFalse(assets.graph_snapshot(self.p, include_private=True)["nodes"])
                self.home()

    def test_old_rules_cannot_supply_a_snapshot_or_numbers(self):
        write(self.root / "docs/store/MEM-Canary.md", "# Canary")
        with mock.patch.object(asset_policy, "RULES", 1):
            search_state.search(self.p, ["Canary"])
            graph_view.export(self.p)
        self.assertIsNone(self.home()["graph"]["total"])
        with self.assertRaises(assets.AssetError):
            assets.graph_snapshot(self.p, refresh=False)
        self.assertFalse(search_state.load_last(self.p))
        self.assertEqual(assets.rebuild(self.p)["action"], "rebuilt")
        self.assertFalse(self.page.exists())

    def test_placeholder_hash_is_never_requested(self):
        target = write(self.root / "docs/.plan.md.icloud", "opaque")
        self.config["privacy"] = {"forbidden_default_reads": ["docs/plan.md"]}
        self.save()
        with intercept(target):
            self.assertEqual(assets.rebuild(self.p)["file_count"], 0)

    def test_cloud_markers_never_open_or_leave_evidence(self):
        self.config.update(privacy={"forbidden_default_reads": ["docs/Canary.md"]})
        self.save()
        flag = write(self.root / "docs/CanaryFlag.md", "# Forbidden")
        inode = flag.stat().st_ino
        hidden = write(self.root / "docs/.Canary.md.iCloud", "Forbidden")
        folder = self.root / "docs/nested.icloud"
        write(folder / "CanaryNested.md", "# Forbidden")
        write(self.root / "docs/ref.md", "---\nsummary: docs/.Canary.md.iCloud\n---\n"
              "[p](.Canary.md.iCloud) [[CanaryFlag]] [[docs/CanaryFlag.md]] [[Canary]]\n"
              "[q](nested.icloud/CanaryNested.md) [encoded](%2ECanary.md.icloud)\n")
        def guard(fn):
            def check(path, *args, **kw):
                if isinstance(path, (Path, str)) and Path(path) in (hidden, flag):
                    raise AssertionError(path)
                return fn(path, *args, **kw)
            return check

        with mock.patch.object(assets, "_is_dataless", lambda st: st.st_ino == inode), \
                mock.patch("builtins.open", guard(builtins.open)), mock.patch("io.open", guard(io.open)), \
                mock.patch("os.open", guard(os.open)), intercept(folder / "CanaryNested.md"):
            for mode in (None, "include", "exclude"):
                with self.subTest(mode=mode):
                    self.assertEqual(assets.rebuild(self.p, private_mode=mode)["file_count"], 1)
                    self.assertEqual(assets.find(self.p, ["Forbidden"], content=True)["files"], 0)
                    self.assertFalse(assets.refs(self.p, "docs/ref.md")["outbound"])
                    self.assertFalse(assets.check(self.p)["broken"])
                    self.assertNotIn("Canary", str(assets.graph_snapshot(self.p, include_private=True)))
                    graph_view.export(self.p)
                    self.assertNotIn("Canary", self.page.read_text())
                    self.assertNotIn(b"Canary", (self.page.parent / assets.DB_NAME).read_bytes())
                    self.assertEqual(self.home()["index"]["file_count"], 1)
