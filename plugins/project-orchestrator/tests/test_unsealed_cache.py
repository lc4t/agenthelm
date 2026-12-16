"""Pre-seal v3 compatibility. Exercise real publication, then restore the old wire format."""
import contextlib
import hashlib
import json
import shutil
import sqlite3
from unittest import mock

from test_assets import assets, write
from test_asset_privacy import intercept
from test_choice_loss import CacheCase
import graph_view
import project_menu
import search_state


def unseal(project, state, *, page=True):
    database = state / assets.DB_NAME
    with contextlib.closing(sqlite3.connect(database)) as conn:
        conn.execute("DELETE FROM meta WHERE key='cache_owner'")
        conn.commit()
    (state / assets.LOCK_NAME).write_bytes(b"")
    if page:
        html = state / assets.GRAPH_EXPORT_NAME
        html.write_bytes(html.read_bytes().split(b"\n<!-- agenthelm-graph ")[0])
    last = state / assets.LAST_NAME
    rows = json.loads(last.read_bytes())
    del rows[0]["seal"]
    # Historical v3 predates both the choice-file stamp and the batch token.
    snap = rows[0]["snapshot"]
    snap.pop("batch")
    root = project.root.stat()
    db = database.stat()
    scope = hashlib.sha256(json.dumps([str(project.root), root.st_dev, root.st_ino, project.roots,
                                      3, db.st_dev, db.st_ino, db.st_mtime_ns, db.st_size]).encode())
    profile = project.root / assets.PROFILE
    info = profile.stat()
    scope.update(f"{info.st_dev}:{info.st_ino}:{info.st_ctime_ns}".encode())
    scope.update(profile.read_bytes())
    snap["scope"] = scope.hexdigest()
    last.write_text(json.dumps(rows, ensure_ascii=False))


class Unsealed(CacheCase):
    def prepare(self, name, title, *, page, legacy=True):
        self.fresh(name)
        write(self.root / "docs/Visible.md", f"---\ntitle: {title}\nsummary: {title}\n---\n# {title}\n")
        assets.rebuild(self.p, private_mode="include")
        self.assertTrue(search_state.search(self.p, ["Visible"])["results"])
        if page:
            graph_view.export(self.p)
        unseal(self.p, self.state, page=page)
        if legacy:
            self.state.rename(self.old)
        return self.old if legacy else self.state

    def test_mixed_legacy_files_are_preserved_while_new_index_works(self):
        for page, target, same in ((True, assets.GRAPH_EXPORT_NAME, False),
                                   (True, assets.GRAPH_EXPORT_NAME, True),
                                   (True, assets.LAST_NAME, False),
                                   (False, assets.LAST_NAME, False),
                                   (False, assets.LAST_NAME, True)):
            with self.subTest(target=target, same=same, page=page):
                name = f"{target}-{page}-{same}"
                other = self.prepare(name + "-b", "First" if same else "Second", page=page)
                state = self.prepare(name + "-a", "First", page=page)
                shutil.copyfile(other / target, state / target)
                before = self.tree()
                with mock.patch.object(graph_view, "_open", side_effect=AssertionError):
                    self.assertFalse(search_state.load_last(self.p))
                    project_menu.graph_call(self.root, "build", private_mode="exclude", apply=False)
                    self.assertEqual(before, self.tree())
                    report = project_menu.graph_call(self.root, "build", private_mode="exclude", apply=True)
                self.assertEqual(report["legacy_cache"], "unverified")
                self.assertEqual(report["legacy_files"][target], "unverified")
                self.assertNotIn("Second", str(report))
                self.assertTrue(assets.find(self.p, ["First"])["results"])
                self.assertFalse(assets.find(self.p, ["Second"])["results"])
                graph_view.export(self.p)
                self.assertNotIn("Second", (self.state / assets.GRAPH_EXPORT_NAME).read_text())
                after = self.tree()
                for path in (state, other):
                    self.assertEqual({p: v for p, v in before.items() if path in p.parents},
                                     {p: v for p, v in after.items() if path in p.parents})

    def test_scope_alone_must_match_without_visiting_source_files(self):
        for valid in (True, False):
            with self.subTest(valid=valid):
                state = self.prepare("scope" + str(valid), "Visible", page=False)
                last = state / assets.LAST_NAME
                if not valid:
                    rows = json.loads(last.read_bytes())
                    rows[0]["snapshot"]["scope"] = "0" * 64
                    last.write_text(json.dumps(rows))
                before = self.tree()
                with intercept(self.root / "docs"):
                    outcome = assets.discard_stale(self.root, legacy=True)
                if valid:
                    self.assertEqual(outcome, "retired")
                    self.assertFalse(last.exists())
                else:
                    self.assertEqual(outcome, "unverified")
                    self.assertEqual(before, self.tree())

    def test_unmarked_page_is_preserved_without_reading_or_executing_it(self):
        state = self.prepare("current", "First", page=True, legacy=False)
        page = state / assets.GRAPH_EXPORT_NAME
        before = self.tree()
        with mock.patch.object(graph_view, "_open", side_effect=AssertionError), \
                mock.patch.object(assets.cache, "read_verified", wraps=assets.cache.read_verified) as reads:
            for action in (lambda: assets.rebuild(self.p, private_mode="exclude"),
                           lambda: graph_view.export(self.p, open_browser=True),
                           lambda: search_state.search(self.p, ["Visible"])):
                with self.assertRaises(assets.AssetError):
                    action()
                self.assertEqual(before, self.tree())
            self.assertNotIn(page, [call.args[0] for call in reads.call_args_list])
        page.rename(state.with_name("preserved.html"))
        self.assertEqual(assets.rebuild(self.p, private_mode="exclude")["action"], "rebuilt")
