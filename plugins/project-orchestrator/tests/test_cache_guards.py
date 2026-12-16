"""Fault injection against synthetic caches. No clients or source projects."""
import contextlib
import io
import json
import os
import sqlite3
from unittest import mock

from test_assets import assets, write
from test_choice_loss import CacheCase
import asset_policy
import graph_view
import project_cli
import project_menu
import search_state


class Guards(CacheCase):
    def test_no_partial_write_for_unverified_destination(self):
        for case in ("empty-meta", "wrong-project", "future", "broken", "no-db", "lock", "last", "page",
                     "public-directory", "read-only", "empty", "foreign-lock", "sidecar", "orphan-page",
                     "symlink", "git", "empty-list", "empty-lock"):
            with self.subTest(case=case):
                self.fresh(case)
                if case == "empty":
                    self.state.mkdir(mode=0o700, parents=True)
                elif case in ("foreign-lock", "orphan-page"):
                    self.state.mkdir(mode=0o700, parents=True)
                    write(self.state / (assets.LOCK_NAME if case == "foreign-lock" else assets.GRAPH_EXPORT_NAME),
                          "unrelated").chmod(0o600)
                else:
                    self.seed()
                    db = self.state / assets.DB_NAME
                    if case in ("empty-meta", "wrong-project", "future"):
                        with contextlib.closing(sqlite3.connect(db)) as conn:
                            conn.execute({"empty-meta": "DELETE FROM meta",
                                          "wrong-project": "UPDATE meta SET value='other' WHERE key='project'",
                                          "future": "PRAGMA user_version=999"}[case])
                            conn.commit()
                    elif case == "no-db":
                        db.unlink()
                    elif case == "public-directory":
                        self.state.chmod(0o755)
                    elif case == "read-only":
                        (self.state / assets.DB_NAME).chmod(0o400)
                    elif case == "empty-list":
                        (self.state / assets.LAST_NAME).write_bytes(b"[]")
                    elif case == "empty-lock":
                        (self.state / assets.LOCK_NAME).write_bytes(b"")
                    elif case == "git":
                        (self.state / ".git").mkdir()
                    elif case == "symlink":
                        (self.state / assets.LAST_NAME).unlink()
                        (self.state / assets.LAST_NAME).symlink_to(self.target)
                    else:
                        write(self.state / {"lock": assets.LOCK_NAME, "page": assets.GRAPH_EXPORT_NAME,
                              "last": assets.LAST_NAME, "broken": assets.DB_NAME,
                              "sidecar": assets.DB_NAME + "-wal"}[case], "unrelated")
                before = self.tree()
                with mock.patch.object(graph_view, "_open", side_effect=AssertionError) as opened:
                    for action in (lambda: assets.rebuild(self.p, force=True, private_mode="exclude"),
                                   lambda: search_state.search(self.p, ["Visible"]),
                                   lambda: graph_view.export(self.p, open_browser=True)):
                        with self.assertRaises(assets.AssetError):
                            action()
                        self.assertEqual(before, self.tree())
                    opened.assert_not_called()

    def test_old_cleanup_revalidates_every_name_under_lock(self):
        for name in (assets.DB_NAME, assets.LOCK_NAME, *assets.DERIVED_FILES):
            for how in ("replace", "edit", "remove"):
                with self.subTest(name=name, how=how):
                    self.fresh(name + how)
                    self.seed(legacy=True)
                    original = assets._invalidate_views
                    path = self.old / name
                    def race(state, *args, **kw):
                        if state == self.old:
                            if how == "replace":
                                write(self.base / "replacement", "sentinel").replace(path)
                            elif how == "edit":
                                path.write_text("sentinel")
                            else:
                                path.unlink()
                        return original(state, *args, **kw)
                    with mock.patch.object(assets, "_invalidate_views", side_effect=race):
                        report = assets.rebuild(self.p, private_mode="exclude")
                    self.assertEqual(report["legacy_cache"], "unverified")
                    if how != "remove":
                        self.assertEqual(path.read_text(), "sentinel")
                    self.assertTrue(all((self.old / n).exists() for n in (*assets.DERIVED_FILES, assets.DB_NAME)
                                        if n != name))

    def test_build_failure_does_not_retire_old_cache(self):
        for locked in (False, True):
            with self.subTest(locked=locked):
                self.fresh("locked" if locked else "ready")
                self.seed(legacy=True)
                before = {p: p.read_bytes() for p in self.old.iterdir()}
                lock = assets._Lock(self.old / assets.LOCK_NAME) if locked else contextlib.nullcontext()
                with lock, mock.patch.object(assets, "_write_database", side_effect=sqlite3.OperationalError):
                    for tool, command in ((assets, ["rebuild"]), (project_cli, ["graph", "build", "--apply"])):
                        for machine in (False, True):
                            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
                                code = tool.main(["--project", str(self.root), *command, "--exclude-private",
                                                  *(["--output=json"] if machine else [])])
                            self.assertNotEqual(code, 0)
                            self.assertEqual(before, {p: p.read_bytes() for p in self.old.iterdir()})
                            if machine:
                                data = json.loads(out.getvalue())
                                self.assertEqual((data if tool == assets else data["error"])["legacy_cache"], "not-run")
                            else:
                                self.assertIn("未执行旧版缓存清理", out.getvalue())
                    with mock.patch("builtins.input", side_effect=["1", "2", "yes", "q"]), \
                            contextlib.redirect_stdout(io.StringIO()) as menu:
                        project_menu.standalone(project_menu.graph_screen, self.root)
                    self.assertIn("未执行旧版缓存清理", menu.getvalue())
                    self.assertEqual(before, {p: p.read_bytes() for p in self.old.iterdir()})
                self.assertEqual(asset_policy.choice(self.root), "exclude")
                self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["legacy_cache"], "retired")

    def test_partial_cleanup_reports_remaining_files_and_retry(self):
        self.seed(legacy=True)
        original = os.unlink

        def deny_page(path, **kwargs):
            if os.path.basename(path) == assets.GRAPH_EXPORT_NAME:
                raise PermissionError
            return original(path, **kwargs)

        with mock.patch.object(os, "unlink", side_effect=deny_page):
            report = project_menu.graph_call(self.root, "build", private_mode="exclude", apply=True)
        self.assertEqual(report["legacy_cache"], "partial")
        self.assertEqual(report["legacy_files"], {assets.LAST_NAME: "removed", assets.DB_NAME: "preserved",
                         assets.GRAPH_EXPORT_NAME: "failed", assets.LOCK_NAME: "preserved"})
        self.assertIn("仅部分清除", str(project_menu.project_graph.render(report)))
        self.assertFalse((self.old / assets.LAST_NAME).exists())
        self.assertTrue((self.old / assets.GRAPH_EXPORT_NAME).is_file())
        self.assertTrue((self.old / assets.DB_NAME).is_file())
        with assets._Lock(self.old / assets.LOCK_NAME):
            report = assets.rebuild(self.p, private_mode="exclude")
            self.assertEqual(report["legacy_cache"], "unverified")
            self.assertEqual(report["legacy_files"][assets.DB_NAME], "preserved")
        report = assets.rebuild(self.p, private_mode="exclude")
        self.assertEqual(report["legacy_cache"], "retired")
        self.assertEqual(report["legacy_files"][assets.DB_NAME], "removed")
        self.assertEqual(report["legacy_files"][assets.LAST_NAME], "absent")
        self.assertEqual(list(self.old.iterdir()), [self.old / assets.LOCK_NAME])

    def test_skipped_disposition_never_reports_success(self):
        self.seed(legacy=True)
        with mock.patch.object(assets, "_invalidate_views"):
            report = assets.rebuild(self.p, private_mode="exclude")
        self.assertEqual(report["legacy_cache"], "unverified")
        self.assertEqual(set(report["legacy_files"].values()), {"preserved"})

    def test_refresh_and_upgrade_earlier_v3_with_original_formats(self):
        self.seed()
        db = self.state / assets.DB_NAME
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("DELETE FROM meta WHERE key='cache_owner'")
            conn.commit()
        (self.state / assets.LOCK_NAME).write_bytes(b"")
        page = self.state / assets.GRAPH_EXPORT_NAME
        page.write_bytes(page.read_bytes().split(b"\n<!-- agenthelm-graph ")[0])
        last = self.state / assets.LAST_NAME
        rows = json.loads(last.read_bytes())
        del rows[0]["seal"]
        # Converting the ledger changed its stamp. Earlier issuers ran after this write.
        rows[0]["snapshot"]["scope"] = search_state._scope(self.p)
        last.write_text(json.dumps(rows, ensure_ascii=False))
        self.assertFalse(search_state.load_last(self.p))
        before = self.tree()
        with self.assertRaises(assets.AssetError):
            assets.rebuild(self.p)
        self.assertEqual(before, self.tree())
        page.rename(self.base / "retained.html")
        self.assertEqual(assets.rebuild(self.p)["action"], "rebuilt")
        self.assertFalse(last.exists() or page.exists())
        self.assertTrue(search_state.search(self.p, ["Visible"])["results"])
        graph_view.export(self.p)
        self.assertEqual(assets.rebuild(self.p)["action"], "no-op")
        self.assertTrue(search_state.load_last(self.p))
        write(self.root / "docs/extra.md", "# Added")
        self.assertTrue(assets.find(self.p, ["extra"])["results"])
        self.assertFalse(last.exists() or page.exists())

    def test_unchanged_bytes_with_replaced_identity_are_preserved(self):
        for name in (assets.DB_NAME, assets.LOCK_NAME, *assets.DERIVED_FILES):
            with self.subTest(name=name):
                self.fresh(name)
                self.seed()
                path = self.state / name
                replacement = write(self.base / "duplicate", path.read_bytes())
                replacement.chmod(0o600)
                replacement.replace(path)
                before = self.tree()
                with self.assertRaises(assets.AssetError):
                    assets.rebuild(self.p, force=True, private_mode="exclude")
                self.assertEqual(before, self.tree())

    def test_wrong_project_destination_never_retires_even_verified_old_files(self):
        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                self.fresh("foreign" if foreign else "owned")
                self.seed(legacy=True)
                search_state.search(self.p, ["Visible"])
                for folder in ([self.state, self.old] if foreign else [self.state]):
                    with contextlib.closing(sqlite3.connect(folder / assets.DB_NAME)) as db:
                        db.execute("UPDATE meta SET value='other' WHERE key='project'")
                        db.commit()
                before = self.tree()
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    code = project_cli.main(["graph", "build", "--project", str(self.root),
                                             "--exclude-private", "--apply", "--output=json"])
                self.assertNotEqual(code, 0)
                self.assertEqual(json.loads(out.getvalue())["error"]["legacy_cache"], "not-run")
                self.assertEqual(before, self.tree())

    def test_readback_failure_reports_the_actual_cleanup_stage(self):
        for after in (False, True):
            with self.subTest(after=after):
                self.fresh("after" if after else "before")
                self.seed(legacy=True)
                original = assets.status
                calls = []

                def fail(project):
                    calls.append(project)
                    if after and len(calls) == 1:
                        return original(project)
                    raise assets.AssetError("failed readback")

                with mock.patch.object(assets, "status", side_effect=fail), contextlib.redirect_stdout(io.StringIO()) as out:
                    code = project_cli.main(["graph", "build", "--project", str(self.root),
                                             "--exclude-private", "--apply", "--output=json"])
                self.assertNotEqual(code, 0)
                error = json.loads(out.getvalue())["error"]
                self.assertEqual(error["legacy_cache"], "retired" if after else "not-run")
                for name in (assets.DB_NAME, *assets.DERIVED_FILES):
                    self.assertEqual((self.old / name).exists(), not after)

    def test_home_five_cancel_and_apply_report_legacy_disposition(self):
        for action in ("cancel", "retired", "unverified", "not-run"):
            with self.subTest(action=action):
                self.fresh(action)
                self.seed(legacy=True)
                search_state.search(self.p, ["Visible"])
                graph_view.export(self.p)
                write(self.root / "docs/extra.md", "# Added")
                if action == "unverified":
                    (self.old / assets.LAST_NAME).write_text("user data")
                before = self.tree()
                commands = ["5", "", "5", "1", "2", "" if action == "cancel" else "yes", "q"]
                if action == "not-run":
                    fault = mock.patch.object(assets, "_write_database", side_effect=sqlite3.OperationalError)
                else:
                    fault = contextlib.nullcontext()
                with mock.patch("builtins.input", side_effect=commands), mock.patch.object(project_cli, "interactive",
                        return_value=True), contextlib.redirect_stdout(io.StringIO()) as out, fault:
                    project_cli.main(["--project", str(self.root), "--offline"])
                if action == "cancel":
                    self.assertEqual(before, self.tree())
                else:
                    self.assertIn({"retired": "已清除本项目", "unverified": "无法确认旧版",
                                   "not-run": "未执行旧版缓存清理"}[action], out.getvalue())
                self.assertEqual((self.old / assets.DB_NAME).exists(), action != "retired")
