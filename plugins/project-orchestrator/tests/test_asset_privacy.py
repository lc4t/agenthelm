"""Regression fixtures for collection consent, hard boundaries and cache reuse."""
import builtins
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
from unittest import mock

from test_assets import AssetTestCase, assets, case_record, write
import graph_view
import search_state


@contextlib.contextmanager
def intercept(*forbidden):
    """Observe both open implementations, directory enumeration and metadata probes."""
    def guard(fn):
        def call(path, *args, **kwargs):
            if isinstance(path, (str, Path)):
                for base in forbidden:
                    if Path(path) == base or base in Path(path).parents:
                        raise AssertionError((fn, path))
            return fn(path, *args, **kwargs)
        return call

    with contextlib.ExitStack() as stack:
        for obj, key in ((builtins, "open"), (io, "open"), (os, "scandir"), (os, "listdir"),
                         (os, "stat"), (os, "lstat")):
            stack.enter_context(mock.patch.object(obj, key, guard(getattr(obj, key))))
        yield


class Privacy(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        home = self.root.parent / "home"
        env = mock.patch.dict(os.environ, {"HOME": str(home), "XDG_STATE_HOME": str(home / "state"),
                                          "XDG_CONFIG_HOME": str(home / "config")})
        env.start()
        self.addCleanup(env.stop)
        git = mock.patch.object(assets, "_git", return_value=None)
        git.start()
        self.addCleanup(git.stop)
        self.configure([])
        self.private = case_record(self.root, "Hidden-42", "SealedTitle", sensitivity="private",
                                   files={"docs/SealedName.md": "# SealedHeader\nSealedBody"})
        self.pub = write(self.root / "docs/area/start.md", "# Normal\n[ref](cases/Hidden-42/docs/SealedName.md)\n"
                         "[[cases/Hidden-42/docs/SealedMissing.md]]\n")

    def configure(self, deny):
        write(self.root / assets.PROFILE, json.dumps({"privacy": {"forbidden_default_reads": deny},
              "work": {"assets": {"roots": ["docs", "vault"]}}}))

    def test_legacy_choice_cli_persistence_isolation_and_cache_loss(self):
        (self.root.parent / "other").mkdir()
        other = assets.Project(self.root.parent / "other")
        p = self.project()
        self.assertEqual(assets.status(p)["private_mode"], "legacy")
        self.assertEqual(assets.find(p, ["SealedTitle"])["files"], 2)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            assets.parser().parse_args(["rebuild", "--index-private", "--exclude-private"])
        for flag, mode, hits in [("--exclude-private", "exclude", 0), ("--index-private", "include", 2)]:
            code, result = self.run_cli("rebuild", "--project", str(self.root), "--output", "json", flag)
            self.assertEqual((code, result["private_mode"]), (0, mode))
            self.assertEqual(assets.status(self.project())["private_mode"], mode)
            (p.state_dir() / assets.DB_NAME).unlink()
            self.assertEqual(assets.find(self.project(), ["SealedTitle"])["files"], hits)
            self.assertEqual(assets.status(other)["private_mode"], "legacy")
            self.assertEqual(assets.rebuild(p)["action"], "no-op")

    def test_prune_before_scandir_and_all_content_operations(self):
        targets = ["cases/Hidden-42", "cases/Blocked/CASE.md", "docs/nested", "docs/one.md", "vault"]
        case_record(self.root, "Blocked", "BlockedTitle", files={"docs/also.md": "Restricted"})
        write(self.root / "vault/data.txt", "Restricted")
        write(self.root / "docs/nested/deeper.md", "Restricted")
        write(self.root / "docs/one.md", "Restricted")
        (self.root / "docs/redirect.md").symlink_to(self.root / "docs/one.md")
        (self.root / "docs/jump").symlink_to(self.private, target_is_directory=True)
        os.link(self.root / "docs/one.md", self.root / "docs/alias.md")
        with self.pub.open("a") as f:
            f.write("[a](../nested/deeper.md) [[docs/one.md]] [b](docs/jump/docs/SealedName.md)\n"
                    "[c](docs/redirect.md) [d](vault/data.txt)\n")
        self.configure(targets)
        placeholder = write(self.root / "docs/cloud.md", "# Restricted")
        inode = placeholder.stat().st_ino
        with intercept(*(self.root / t for t in targets)), \
                mock.patch.object(assets, "_is_dataless", lambda st: st.st_ino == inode):
            for mode in ("include", "exclude"):
                p = self.project()
                result = assets.rebuild(p, private_mode=mode)
                self.assertEqual(result["file_count"], 1)
                self.assertEqual(assets.find(p, ["Restricted"], content=True)["total"], 0)
                self.assertEqual(assets.check(p)["broken"], {})
                self.assertEqual(assets.refs(p, "docs/area/start.md")["outbound"], [])
                self.assertEqual(assets.cases(p)["total"], 0)

    def test_exclude_is_not_a_display_filter(self):
        p = self.project()
        assets.rebuild(p, private_mode="include")
        last = p.state_dir() / assets.LAST_NAME
        self.assertTrue(search_state.search(p, ["SealedName"])["results"])
        with intercept(self.private / "docs"):
            assets.rebuild(p, private_mode="exclude")
            self.assertFalse(last.exists())
            self.assertEqual(assets.find(p, ["SealedName"], content=True)["total"], 0)
            self.assertEqual(assets.check(p)["broken"], {})
            for file in p.state_dir().iterdir():
                for canary in (b"Hidden-42", b"Sealed"):
                    self.assertNotIn(canary, file.read_bytes(), file)

    def test_malformed_conflict_unknown_and_document_override(self):
        for name, header in (("A", "sensitivity: [shared]"), ("B", "sensitivity: shared\nsensitivity: private"),
                             ("C", "status: open"), ("D", "sensitivity: future")):
            write(self.root / f"cases/{name}/CASE.md", f"---\n{header}\n---\n")
            write(self.root / f"cases/{name}/docs/x.md", "SealedBody")
        write(self.root / "docs/area/solo.md", "---\nsensitivity: private\n---\n# SealedTitle")
        result = assets.rebuild(self.project(), private_mode="exclude")
        self.assertEqual(result["file_count"], 1)
        self.assertEqual(result["classification"], {"unknown": 2, "malformed": 1, "conflict": 1, "private": 2})
        self.configure("../bad")
        with self.assertRaises(assets.AssetError):
            self.project()

    def test_stale_policy_restart_force_and_failure(self):
        p = self.project()
        assets.rebuild(p, private_mode="include")
        last = p.state_dir() / assets.LAST_NAME
        self.assertTrue(search_state.search(p, ["SealedName"])["results"])
        self.configure(["cases"])
        with intercept(self.root / "cases"):
            self.assertEqual(assets.status(p)["status"], "stale")
            self.assertIn("SealedName", last.read_text())
            with self.assertRaisesRegex(assets.AssetError, "."):
                assets.find(p, ["SealedBody"], content=True, refresh=False)
            self.assertEqual(assets.rebuild(p)["action"], "rebuilt")
            self.assertFalse((self.project().state_dir() / assets.LAST_NAME).exists())
            self.assertEqual(assets.find(p, [])["files"], 1)
        self.configure([])
        self.assertEqual(assets.find(p, [])["files"], 3)
        with mock.patch.object(assets, "_write_database", side_effect=sqlite3.OperationalError):
            with self.assertRaises(assets.AssetError):
                assets.rebuild(p, private_mode="exclude")
        with self.assertRaises(assets.AssetError):
            assets.find(self.project(), [], refresh=False)
        self.assertEqual(assets.rebuild(p, force=True)["private_mode"], "exclude")
        self.assertEqual(assets.find(p, [])["files"], 1)

    def test_managed_view_and_lost_preference_fail_closed(self):
        p = self.project()
        assets.rebuild(p, private_mode="exclude")
        view = p.state_dir() / assets.GRAPH_EXPORT_NAME
        graph_view.export(p)
        old = view.read_bytes()
        self.configure(["docs"])
        self.assertEqual(view.read_bytes(), old)
        with self.assertRaises(assets.AssetError):
            assets.graph_snapshot(p, refresh=False)
        assets.rebuild(p)
        self.assertFalse((self.project().state_dir() / assets.GRAPH_EXPORT_NAME).exists())
        graph_view.export(p)
        assets.rebuild(p, force=True)
        self.assertFalse(view.exists())
        state = Path(os.environ["XDG_STATE_HOME"]) / "agenthelm/assets"
        pref = next(state.glob("*.json"))
        pref.write_text("invalid")
        with self.assertRaises(assets.AssetError):
            assets.rebuild(p)
        pref.unlink()
        self.assertEqual(assets.status(p)["status"], "choice-missing")
        with self.assertRaises(assets.AssetError):
            assets.rebuild(p)
        self.assertEqual(assets.rebuild(p, private_mode="exclude")["file_count"], 0)

    def test_changed_sensitivity_rejects_no_refresh_even_with_restored_mtime(self):
        p = self.project()
        assets.rebuild(p, private_mode="exclude")
        before = self.pub.stat()
        self.pub.write_text("---\nsensitivity: private\n---\n# Restricted")
        os.utime(self.pub, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaises(assets.AssetError):
            assets.find(p, ["Restricted"], content=True, refresh=False)
        self.assertEqual(assets.find(p, [])["files"], 0)
