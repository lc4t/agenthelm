"""Fault injection against synthetic caches. No clients or source projects."""
import hashlib
import os
from pathlib import Path
from unittest import mock

from test_assets import AssetTestCase, assets, write
from test_asset_privacy import intercept
import asset_policy
import graph_view
import search_state


class CacheCase(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.base = self.root.parent
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.base / "home"),
            "XDG_CACHE_HOME": str(self.cache), "AGENTHELM_LANG": "zh", "PATH": ""}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.fresh("main")

    def fresh(self, name):
        self.root = self.base / name
        self.profile({"assets": {"roots": ["docs"]}})
        self.target = write(self.root / "docs/Canary.md", "---\nsensitivity: private\n---\n# Canary")
        self.p = self.project()
        self.state = self.p.state_dir()
        self.old = assets.cache_location(self.root, legacy=True)
        self.choice = asset_policy.choice_path(self.root)

    def seed(self, mode="include", *, legacy=False):
        assets.rebuild(self.p, private_mode=mode)
        write(self.root / "docs/Visible.md", "# Visible")
        search_state.search(self.p, ["Visible"])
        graph_view.export(self.p)
        if legacy:
            self.state.rename(self.old)

    def tree(self):
        return {p: (p.lstat().st_mode, p.lstat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest()
                    if p.is_file() and not p.is_symlink() else None)
                for parent in (self.cache, Path.home()) for p in parent.rglob("*")}


class ChoiceLoss(CacheCase):
    def test_unprefixed_choice_loss_stops_before_scan_and_survives_restart(self):
        for mode in ("include", "exclude"):
            with self.subTest(mode=mode):
                self.fresh(mode)
                self.seed(mode, legacy=True)
                self.choice.unlink()
                before = self.tree()
                with intercept(self.target):
                    self.assertEqual(assets.status(self.project())["status"], "choice-missing")
                    self.assertFalse(search_state.load_last(self.project()))
                    for action in (lambda: assets.find(self.project(), []),
                                   lambda: assets.graph_snapshot(self.project(), include_private=True),
                                   lambda: assets.rebuild(self.project(), force=True)):
                        with self.assertRaises(assets.AssetError) as blocked:
                            action()
                        self.assertEqual(blocked.exception.code, "choice-missing")
                self.assertEqual(before, self.tree())
                self.assertEqual(assets.rebuild(self.project(), private_mode="exclude")["private_mode"], "exclude")
                self.assertEqual(assets.find(self.p, ["Canary"])["total"], 0)

    def test_brand_new_legacy_and_unrelated_project_remain_searchable(self):
        self.assertTrue(assets.find(self.p, ["Canary"])["total"])
        self.fresh("old")
        self.seed("exclude", legacy=True)
        self.choice.unlink()
        foreign = self.old
        self.fresh("new")
        foreign.rename(self.old)
        self.assertTrue(assets.find(self.p, ["Canary"])["total"])
        self.assertTrue((self.old / assets.DB_NAME).is_file())
