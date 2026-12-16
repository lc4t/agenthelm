"""Historical v2 cache format, including untrusted migration inputs, without Git."""
import contextlib
import hashlib
import os
import sqlite3
from unittest import mock

from test_assets import AssetTestCase, assets, write
from test_asset_privacy import intercept
import graph_view
import project_graph
import project_menu
import search_state


def seed_v2(directory, root):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    write(directory / assets.LOCK_NAME, "").chmod(0o600)
    path = directory / assets.DB_NAME
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript("PRAGMA user_version=2;" + assets.CREATE_SQL)
        db.executemany("INSERT INTO meta VALUES (?,?)", {
            "schema_version": "2", "project": str(root), "fingerprint": "a"*64, "file_count": "1",
            "edge_count": "0", "built_at": "2026-01-01", "roots": '["docs"]', "git": "0"}.items())
        db.execute("INSERT INTO files VALUES ('docs/Canary.md','Canary.md','md','docs','root','source',1,"
                   "'shared',1,NULL,'none',0,NULL,0,'Canary','Canary','')")
        db.commit()
    path.chmod(0o600)


class CacheVersions(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.root.parent / "home"), "XDG_CACHE_HOME": str(self.cache),
            "AGENTHELM_LANG": "zh", "PATH": ""}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.profile({"assets": {"roots": ["docs"]}})
        write(self.root / "docs/Canary.md", "---\nsensitivity: private\n---\n# Canary")
        self.p = self.project()
        digest = hashlib.sha256(str(self.root).encode()).hexdigest()[:16]
        self.old = self.cache / "agenthelm/assets" / digest
        self.old_db = self.old / "assets.sqlite3"
        self.old_last = self.old / "wf-last.json"

    def seed(self, owner=None):
        seed_v2(self.old, owner or self.root)
        write(self.old_last, '[{"path":"docs/Canary.md","name":"Canary.md","modified":"2026","title":"Canary","versions":[]}]').chmod(0o600)

    def test_isolation_and_no_files_at_old_location(self):
        with intercept(self.old_last, self.old / 'graph.html', self.old / 'assets.lock'):
            self.assertTrue(search_state.search(self.p, ["Canary"])["results"])
            self.assertTrue(search_state.load_last(self.p))
            graph_view.export(self.p)
            self.assertEqual(assets.status(self.p)["status"], "fresh")
            self.assertEqual(project_menu.graph_call(self.root, "build", private_mode="exclude",
                                                     apply=False)["applied"], False)
        self.assertFalse(self.old.exists())
        self.assertNotEqual(self.old, self.p.state_dir())

    def test_explicit_choice_retires_only_v2_artifacts(self):
        self.seed()
        keep = write(self.old / "graph.html", "user copy, v2 had no page")
        old = {p: p.read_bytes() for p in self.old.iterdir()}
        with intercept(self.old_last, self.old / 'graph.html', self.old / 'assets.lock'):
            self.assertFalse(search_state.load_last(self.p))
            self.assertEqual(assets.status(self.p)["status"], "missing")
            assets.rebuild(self.p, force=True)
        self.assertEqual(old, {p: p.read_bytes() for p in self.old.iterdir()})
        self.assertTrue(self.old_db.exists() and self.old_last.exists())
        report = project_menu.graph_call(self.root, "build", private_mode="exclude", apply=True)
        self.assertEqual(report["legacy_cache"], "retired")
        self.assertFalse(self.old_db.exists() or self.old_last.exists())
        self.assertEqual(keep.read_text(), "user copy, v2 had no page")
        self.assertEqual(assets.find(self.p, ["Canary"])["total"], 0)
        # The remaining page cannot be attributed once the v2 ledger is gone.
        self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "unverified")
        self.assertEqual(keep.read_text(), "user copy, v2 had no page")
        keep.rename(keep.with_name("saved.html"))
        self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "absent")

    def test_unprefixed_v3_page_requires_explicit_retirement(self):
        assets.rebuild(self.p, private_mode="include")
        search_state.search(self.p, ["Canary"])
        graph_view.export(self.p)
        self.p.state_dir().rename(self.old)
        saved = write(self.old / "saved.html", "user copy")
        managed = [self.old / name for name in (*assets.DERIVED_FILES, assets.DB_NAME)]
        with intercept(self.old):
            self.assertFalse(search_state.load_last(self.p))
            self.assertEqual(assets.status(self.p)["status"], "missing")
            project_menu.graph_call(self.root, "build", private_mode="exclude", apply=False)
        self.assertTrue(all(path.is_file() for path in managed))
        self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "retired")
        self.assertFalse(any(path.exists() for path in managed))
        self.assertEqual(saved.read_text(), "user copy")

    def test_foreign_or_unverified_state_is_preserved_and_reported(self):
        self.seed(owner=self.root.parent)
        report = project_menu.graph_call(self.root, "build", private_mode="exclude", apply=True)
        self.assertEqual(report["legacy_cache"], "unverified")
        self.assertIn("旧版", str(project_graph.render(report)))
        self.assertTrue(self.old_db.exists() and self.old_last.exists())
        self.old_db.unlink()
        self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "unverified")
        self.assertTrue(self.old_last.exists())

    def test_old_alias_and_lock_are_never_followed(self):
        self.seed()
        other = self.root.parent / "other"
        self.old.rename(other)
        self.old.symlink_to(other)
        with intercept(other):
            self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "unverified")
        self.old.unlink()
        other.rename(self.old)
        with assets._Lock(self.old / "assets.lock"):
            self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "unverified")
        self.old_last.unlink()
        self.old_last.symlink_to(self.root / "docs/Canary.md")
        self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "unverified")
        self.assertTrue(self.old_db.is_file() and self.old_last.is_symlink())
