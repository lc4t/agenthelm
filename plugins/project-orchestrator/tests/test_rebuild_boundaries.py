"""Mutation belongs to confirmed rebuilds, never static reads or previews."""
import contextlib
import io
import os
import shutil
from unittest import mock

from test_assets import AssetTestCase, assets, write
from test_asset_privacy import intercept
import graph_view
import project_cli
import project_menu
import project_real
import search_state
import wf


class RebuildBoundaries(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.base = self.root.parent
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.base / "home"),
            "XDG_CACHE_HOME": str(self.cache), "PATH": "", "AGENTHELM_LANG": "zh"}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.profile_path = self.root / assets.PROFILE
        self.original = '{"work":{"assets":{"roots":["docs"]}}}'
        write(self.profile_path, self.original)
        self.target = write(self.root / "docs/Canary.md", "# Canary")
        self.p = self.project()
        self.directory = self.p._cache_dir()
        self.page, self.last = (self.directory / n for n in (assets.GRAPH_EXPORT_NAME, assets.LAST_NAME))
        self.provider = project_real.RealProvider(self.root, True)

    def seed(self):
        write(self.profile_path, self.original)
        self.assertTrue(search_state.search(self.p, ["Canary"])["results"])
        graph_view.export(self.p)
        self.assertTrue(self.page.exists() and self.last.exists())

    def call(self, module, *args, implicit=False):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            options = [] if implicit else ["--project", str(self.root)]
            code = module.main([*options, *args, "--output=json"])
        self.assertNotIn("Canary", out.getvalue() + err.getvalue())
        return code

    def tree(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in self.base.rglob("*")}

    def test_only_explicit_actions_discard_both_managed_files(self):
        saved = self.base / "saved.html"
        other = self.base / "other"
        write(other / assets.PROFILE, self.original)
        write(other / "docs/keep.md", "# keep")
        second = assets.Project(other)
        search_state.search(second, ["keep"])
        graph_view.export(second)
        for module, args in ((assets, ["rebuild"]), (wf, ["rebuild"]),
                             (project_cli, ["graph", "build", "--exclude-private", "--apply"]),
                             (project_cli, ["fix", "rebuild-index", "--apply"]),
                             (project_cli, ["graph", "view"])):
            with self.subTest(args=args, module=module):
                self.seed()
                saved.write_bytes(self.page.read_bytes())
                write(self.profile_path, '{"privacy":{"forbidden_default_reads":["docs"]},')
                with intercept(self.target):
                    self.assertNotEqual(self.call(module, *args), 0)
                self.assertFalse(self.page.exists())
                self.assertFalse(self.last.exists())
                write(self.profile_path, self.original)
                self.assertFalse(search_state.load_last(self.p))
                self.assertFalse(self.page.exists())
                self.assertTrue(saved.read_bytes())
                for name in assets.DERIVED_FILES:
                    self.assertTrue((second._cache_dir() / name).is_file())

    def test_implicit_discovery_and_duplicate_keys(self):
        self.seed()
        write(self.profile_path, '{"privacy":{"forbidden_default_reads":["docs"]},"privacy":{}}')
        with contextlib.chdir(self.root / "docs"), intercept(self.target):
            self.assertNotEqual(self.call(assets, "rebuild", implicit=True), 0)
        self.assertFalse(self.last.exists() or self.page.exists())

    def test_read_only_and_cancel_do_not_run_health_git_or_clean(self):
        self.seed()
        write(self.profile_path, '{"privacy":{"forbidden_default_reads":["docs"]}}')
        (self.root / ".git").mkdir()
        before = self.tree()
        with intercept(self.target), mock.patch.object(assets, "_git", side_effect=AssertionError), \
                mock.patch.object(project_real.RealProvider, "health", side_effect=AssertionError), \
                mock.patch.object(assets, "_invalidate_views", side_effect=AssertionError):
            self.assertIsNone(self.provider.overview()["graph"]["total"])
            self.assertEqual(self.call(project_cli, "graph", "build", "--exclude-private"), 0)
            self.assertEqual(self.call(project_cli, "fix", "rebuild-index"), 0)
            with mock.patch("builtins.input", side_effect=["1", "2", "", ""]), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(project_menu.Back):
                project_menu.graph_screen(self.root)
            with mock.patch("builtins.input", side_effect=["2", ""]), contextlib.redirect_stdout(io.StringIO()):
                project_menu.fix_screen(self.provider, ["rebuild-index"])
            with self.assertRaises(assets.AssetError):
                assets.graph_snapshot(assets.Project(self.root, static_check=True), refresh=False)
        self.assertEqual(self.tree(), before)

    def test_invalid_config_preview_and_read_only_queries_keep_artifacts(self):
        for bad in ("{", '{"privacy":[]}', '{"privacy":{},"privacy":{}}'):
            self.seed()
            write(self.profile_path, bad)
            before = self.tree()
            with intercept(self.target):
                self.assertNotEqual(self.call(project_cli, "graph", "build", "--index-private"), 0)
                self.assertNotEqual(self.call(project_cli, "fix", "rebuild-index"), 0)
                self.assertNotEqual(self.call(project_cli, "graph", "overview", "--no-refresh"), 0)
                self.assertIsNone(self.provider.overview()["graph"]["total"])
                self.assertFalse(search_state.load_last(self.p))
            self.assertEqual(self.tree(), before)
        self.seed()
        write(self.profile_path, '{"privacy":{"forbidden_default_reads":["docs"]}}')
        before = self.tree()
        self.assertEqual(assets.status(self.p)["status"], "stale")
        self.assertNotEqual(self.call(project_cli, "graph", "overview", "--no-refresh"), 0)
        self.assertFalse(search_state.load_last(self.p))
        self.assertEqual(before, self.tree())

    def test_temporary_staleness_rejects_only_the_old_batch_without_deleting(self):
        self.seed()
        extra = write(self.root / "docs/extra.md", "new")
        before = self.tree()
        self.assertFalse(search_state.load_last(self.p))
        self.assertEqual(self.tree(), before)
        extra.unlink()
        self.assertEqual(assets.status(self.p)["status"], "fresh")
        self.assertFalse(search_state.load_last(self.project()))
        self.assertTrue(search_state.search(self.p, ["Canary"])["results"])
        self.assertTrue(search_state.load_last(self.project()))

    def test_changed_policy_cancels_before_authorizing_menu_cleanup(self):
        for screen in ("graph", "fix"):
            self.seed()
            def answer():
                if screen == "graph":
                    yield "1"
                yield "2"
                write(self.profile_path, "{")
                yield "yes"
                yield ""

            with self.subTest(screen=screen), mock.patch("builtins.input", side_effect=answer()), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                if screen == "graph":
                    with mock.patch.object(project_cli, "interactive", return_value=True):
                        self.assertNotEqual(project_cli.main(["graph", "--project", str(self.root)]), 0)
                else:
                    project_menu.fix_screen(self.provider, ["rebuild-index"])
                self.assertTrue(self.page.exists() and self.last.exists())
                self.assertFalse(search_state.load_last(self.p))
                self.assertNotEqual(self.call(assets, "rebuild"), 0)
                self.assertFalse(self.page.exists() or self.last.exists())

    def test_unsafe_or_unrelated_cache_is_never_cleaned(self):
        outside = self.base / "sentinel"
        outside.write_text("safe")
        for variant in ("parent", "key", "foreign", "unowned", "symlink", "hardlink", "lock", "git"):
            with self.subTest(variant=variant):
                self.seed()
                write(self.profile_path, "{")
                cache = self.base / variant
                folder = cache / "agenthelm/assets" / self.directory.name
                if variant in ("parent", "key"):
                    link = folder if variant == "key" else folder.parent
                    link.parent.mkdir(parents=True)
                    link.symlink_to(self.directory if variant == "key" else self.directory.parent)
                else:
                    shutil.copytree(self.directory, folder)
                    if variant == "foreign":
                        import sqlite3
                        with contextlib.closing(sqlite3.connect(folder / assets.DB_NAME)) as db:
                            db.execute("UPDATE meta SET value='another project' WHERE key='project'")
                            db.commit()
                    elif variant == "unowned":
                        (folder / assets.DB_NAME).unlink()
                    elif variant == "git":
                        (cache / ".git").mkdir()
                    else:
                        for name in ([assets.LOCK_NAME] if variant == "lock" else assets.DERIVED_FILES):
                            path = folder / name
                            path.unlink()
                            (os.link if variant == "hardlink" else os.symlink)(outside, path)
                with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
                    for module, args in ((assets, ["rebuild"]), (project_cli, ["graph", "view"])):
                        self.assertNotEqual(self.call(module, *args), 0)
                self.assertTrue(all((folder / name).exists() for name in assets.DERIVED_FILES))
                self.assertEqual(outside.read_text(), "safe")
