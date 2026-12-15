"""Drive the actual menu dispatcher, including the paths from the static home."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import shutil
import sys
from unittest import mock, skipIf

from test_assets import AssetTestCase, assets, write
import asset_policy
import graph_view
import project_cli
import project_real
import search_state


class PolicyMenu(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.base = self.root.parent
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.base / "home"), "PATH": "", "NO_COLOR": "1",
            "XDG_CACHE_HOME": str(self.cache), "AGENTHELM_LANG": "zh",
            "PYTHONDONTWRITEBYTECODE": "1"}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.config = '{"work":{"assets":{"roots":["docs"]}},"entry":{"items":{"command":["item-tool"]}}}'
        write(self.root / assets.PROFILE, self.config)
        write(self.root / "docs/Needle.md", "# Needle")

    def tree(self):
        return {path: (path.stat().st_mode, path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
                for folder in (self.cache, Path.home()) for path in folder.rglob("*")}

    def drive(self, args, commands, out=None):
        with mock.patch("builtins.input", side_effect=commands), mock.patch.object(project_cli, "interactive",
                return_value=True), contextlib.redirect_stdout(out or io.StringIO()) as text, \
                contextlib.redirect_stderr(text):
            return project_cli.main(args), text.getvalue()

    def seed(self, root):
        write(root / assets.PROFILE, self.config)
        write(root / "docs/Needle.md", "# Needle")
        p = assets.Project(root)
        assets.rebuild(p, private_mode="exclude")
        search_state.search(p, ["Needle"])
        graph_view.export(p)

    def test_changed_preview_never_writes_or_cleans(self):
        self.seed(self.root)
        for route in ("standalone", "home", "alias", "fix"):
            for change in ("remove", "add", "root", "rule", "preference", "redirect"):
                if route == "alias" and change == "add":
                    continue  # Explicit root selection bypasses upward discovery.
                if change == "redirect" and route != "alias":
                    continue
                with self.subTest(route=route, change=change):
                    child = self.root / (route + change)
                    self.seed(child)
                    if change == "add":
                        (child / assets.PROFILE).unlink()
                    alias = self.base / (route + change)
                    alias.symlink_to(child, target_is_directory=True)
                    args = ["graph"] if route in ("standalone", "alias") else []
                    if route == "alias":
                        args.extend(["--project", str(alias)])
                    before = {}
                    def inputs():
                        if route == "home":
                            yield "g"
                        if route == "fix":
                            yield "5"
                        yield "1"
                        yield "1"
                        profile = child / assets.PROFILE
                        if change == "remove":
                            profile.unlink()
                        elif change == "add":
                            write(profile, self.config)
                        elif change == "root":
                            other = self.base / ("old" + child.name)
                            child.rename(other)
                            shutil.copytree(other, child)
                        elif change == "rule":
                            write(profile, '{"privacy":{"forbidden_default_reads":["docs"]}}')
                        elif change == "preference":
                            asset_policy.choice(child, "include")
                        else:
                            alias.unlink()
                            alias.symlink_to(self.root, target_is_directory=True)
                        before.update(self.tree())
                        yield "yes"
                        yield "q"
                    with contextlib.chdir(child / "docs"):
                        code, text = self.drive(args, inputs())
                    self.assertTrue(before)
                    self.assertEqual(before, self.tree())
                    self.assertNotEqual(code, 0, text)
                    self.assertIn("重新预览", text)

    def test_menu_five_only_previews(self):
        for state in ("missing", "fresh", "stale"):
            if state == "fresh":
                self.seed(self.root)
            if state == "stale":
                write(self.root / "docs/Needle.md", "changed")
            before = self.tree()
            with self.subTest(state=state), mock.patch.object(assets, "_git", side_effect=AssertionError), \
                    mock.patch.object(project_real.RealProvider, "health", side_effect=AssertionError), \
                    mock.patch.object(project_real.RealProvider, "_run_items_tool", side_effect=AssertionError), \
                    mock.patch("socket.socket", side_effect=AssertionError), \
                    mock.patch("os.unlink", side_effect=AssertionError), mock.patch("os.replace", side_effect=AssertionError):
                code, text = self.drive(["--project", str(self.root)], ["5", "", "5", "1", "2", "", "q"])
                self.assertIn("查看影响", text)
                self.assertEqual(code, 0, text)
            self.assertEqual(before, self.tree())

    @skipIf(sys.platform == "win32", "POSIX pseudo-terminal")
    def test_real_home_preview_blocks_even_transient_writes(self):
        from test_project_cli import drive
        from test_project_dashboard import GUARD
        self.seed(self.root)
        write(self.root / "docs/Needle.md", "changed")
        (self.root / ".git").mkdir()
        write(self.base / "sitecustomize.py", GUARD)
        before = self.tree()
        code, text = drive([sys.executable, project_cli.__file__], ["5", "", "5", "1", "2", "", "q"],
                           dict(os.environ, PYTHONPATH=str(self.base)), str(self.root))
        self.assertEqual(code, 0, text)
        self.assertIn("查看影响", text)
        self.assertEqual(before, self.tree())

    def test_read_only_rejection_permanently_expires_display(self):
        choice = asset_policy.choice_path(self.root)
        for where in ("home", "action"):
            out = io.StringIO()
            def inputs():
                yield "Needle"
                self.assertIn("Needle.md", out.getvalue())
                before = self.tree()
                write(choice, '{"private_mode":"exclude","private_mode":"include"}')
                yield "" if where == "home" else "p1"
                choice.unlink()
                if where == "action":
                    yield ""
                self.assertEqual({p: v for p, v in before.items() if p.is_file()},
                                 {p: v for p, v in self.tree().items() if p.is_file()})
                out.seek(0)
                out.truncate()
                yield "p1"
                self.assertIn("重新查找", out.getvalue())
                self.assertNotIn("Needle.md", out.getvalue())
                yield "Needle"
                yield "p1"
                self.assertIn(str(self.root / "docs/Needle.md"), out.getvalue())
                yield "q"

            with self.subTest(where=where):
                self.drive(["--project", str(self.root)], inputs(), out)

    @skipIf(sys.platform == "win32", "POSIX pseudo-terminal")
    def test_implicit_terminal_does_not_switch_to_a_new_child(self):
        from test_project_cli import drive
        self.seed(self.root)
        child = self.root / "new"
        child.mkdir()
        before = self.tree()

        def commands():
            yield "1"
            yield "2"
            write(child / assets.PROFILE, self.config)
            write(child / "docs/Other.md", "# Other")
            yield "yes"

        code, text = drive([sys.executable, project_cli.__file__, "graph"], commands(), dict(os.environ), str(child))
        self.assertEqual(before, self.tree())
        self.assertIn("重新预览", text)
        self.assertNotEqual(code, 0)

    @skipIf(sys.platform == "win32", "POSIX pseudo-terminal")
    def test_implicit_terminal_does_not_fall_back_to_parent(self):
        from test_project_cli import drive
        self.seed(self.root)
        child = self.root / "child"
        self.seed(child)
        before = self.tree()
        def commands():
            yield "1"
            yield "1"
            (child / assets.PROFILE).unlink()
            yield "yes"  # A changed target must terminate the standalone preview.
        code, text = drive([sys.executable, project_cli.__file__, "graph"], commands(), dict(os.environ),
                           str(child / "docs"))
        self.assertEqual(before, self.tree())
        self.assertIn("重新预览", text)
        self.assertNotEqual(code, 0)
