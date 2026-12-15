"""Two callers share the ledger. Keep the first menu process alive between inputs."""
import contextlib
import io
import json
import os
from unittest import mock

from test_assets import AssetTestCase, assets, case_record, write
from test_asset_privacy import intercept
import project_cli
import project_menu
import project_real
import search_state
import wf


class Sessions(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.root.parent / "home"), "XDG_CACHE_HOME": str(self.cache),
            "AGENTHELM_LANG": "zh", "PATH": "", "NO_COLOR": "1"}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.profile({})
        self.provider = project_real.RealProvider(self.root, True)
        self.folder = case_record(self.root, "Restricted", "Sensitive", sensitivity="private",
                                  files={"docs/Canary_v1.md": "# Canary", "docs/Canary_v2.md": "# Canary"})
        self.head = self.folder / "docs/Canary_v2.md"
        self.other = assets.Project(self.root)
        write(self.root / "cases/Public/other.md", "# Separate")

    def session(self, change, *, legacy=False, first="Canary"):
        out = io.StringIO()
        keys = ["o1", "f1", "c1", "p1", "v1", "r1 2" if legacy else "r1 --depth 2", "1"]

        def commands():
            yield first
            self.assertIn("Canary_v2", out.getvalue())
            change()
            out.seek(0)
            out.truncate()
            yield from keys
            yield "q"

        with mock.patch("builtins.input", side_effect=commands()), contextlib.redirect_stdout(out), \
                mock.patch.object(self.provider, "act", return_value={"message": "called"}) as act, \
                mock.patch.object(self.provider, "refs", wraps=self.provider.refs) as refs, \
                mock.patch.object(wf, "do_action") as old_act, mock.patch.object(wf, "show_refs") as old_refs:
            if legacy:
                self.assertEqual(wf.interactive(self.project()), 0)
            else:
                with self.assertRaises(project_menu.Quit):
                    project_menu.find_screen(self.provider)
        return out.getvalue(), act.call_count + old_act.call_count, refs.call_count + old_refs.call_count

    def test_session_checks_every_action_and_version(self):
        def replace():
            info = self.head.stat()
            path = write(self.root / "replacement", self.head.read_bytes())
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
            path.replace(self.head)

        def deny():
            write(self.root / assets.PROFILE, json.dumps({"privacy": {"forbidden_default_reads": ["cases/Restricted"]}}))
            assets.rebuild(self.other)
            guards.enter_context(intercept(self.folder))

        def failed():
            with mock.patch.object(assets, "Inventory", side_effect=assets.AssetError("fail")), \
                    self.assertRaises(assets.AssetError):
                assets.rebuild(self.other, force=True)

        def reissue():
            replace()
            assets.rebuild(self.other, force=True)
            search_state.search(self.other, ["Canary"])

        for change in (deny, failed, replace, lambda: self.head.with_name("Canary_v1.md").write_text("edited"),
                       lambda: assets.rebuild(self.other, private_mode="exclude"),
                       lambda: search_state.search(self.other, ["Separate"]),
                       lambda: search_state.search(self.other, ["Canary"]), reissue):
            for legacy in (False, True):
                with self.subTest(change=change, wf=legacy), contextlib.ExitStack() as guards:
                    self.profile({})
                    assets.rebuild(self.other, private_mode="include")
                    text, actions, refs = self.session(change, legacy=legacy)
                    self.assertEqual((actions, refs), (0, 0), text)
                    self.assertNotRegex(text, "Canary|Restricted|Separate")
                    self.assertEqual(text.count("重新查找"), 7, text)

    def test_live_batches_and_recent(self):
        for legacy in (False, True):
            text, actions, refs = self.session(lambda: None, legacy=legacy)
            self.assertEqual((actions, refs), (5, 1))
            self.assertIn("Canary_v1", text)
        text, actions, refs = self.session(lambda: search_state.recent(self.other), legacy=True, first="recent")
        self.assertEqual((actions, refs), (0, 0), text)
        self.assertNotIn("Canary", text)

    def test_back_to_home_does_not_unbind_the_displayed_batch(self):
        def drive(reopen, replacement):
            out = io.StringIO()

            def commands():
                yield "Canary"
                self.assertIn("Canary_v2", out.getvalue())
                yield ""  # Back to the static home.
                if replacement:
                    search_state.search(self.other, [replacement])
                out.seek(0)
                out.truncate()
                if reopen:
                    yield "1"
                yield from ("o1", "f1", "c1", "p1", "v1", "r1 --depth 2", "q")

            with mock.patch("builtins.input", side_effect=commands()), contextlib.redirect_stdout(out), \
                    mock.patch.object(self.provider, "act", return_value={"message": "called"}) as act, \
                    mock.patch.object(self.provider, "refs", wraps=self.provider.refs) as refs:
                project_menu.run(self.provider)
            return out.getvalue(), act.call_count, refs.call_count

        for reopen in (False, True):
            for replacement in ("Separate", "Canary"):
                with self.subTest(reopen=reopen, replacement=replacement):
                    text, actions, refs = drive(reopen, replacement)
                    self.assertEqual((actions, refs), (0, 0), text)
                    self.assertNotRegex(text, "Canary|Separate|Restricted")
                    self.assertEqual(text.count("重新查找"), 6)
            self.assertEqual(drive(reopen, None)[1:], (4, 1))

        # A new menu can still use the newest validated WF list.
        search_state.search(self.other, ["Separate"])
        with mock.patch("builtins.input", side_effect=["o1", "q"]), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(self.provider, "act", return_value={"message": "called"}) as act:
            project_menu.run(self.provider)
            act.assert_called_once_with("open", "cases/Public/other.md")

    def test_shortcuts_cannot_act_on_a_reissued_batch(self):
        def replace(*args, **kwargs):
            lines = render(*args, **kwargs)
            search_state.search(self.other, ["Canary"])
            return lines

        for module, name in ((project_cli, "render_find"), (wf, "render_groups")):
            render = getattr(module, name)
            with self.subTest(module=module), mock.patch.object(module, name, side_effect=replace), \
                    mock.patch.object(wf, "do_action") as action, mock.patch.object(project_real.RealProvider, "act", return_value={"message": "called"}) as act, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                args = ["--project", str(self.root)] + (["find"] if module is project_cli else [])
                self.assertNotEqual(module.main(args + ["-o", "Canary"]), 0)
                act.assert_not_called()
                action.assert_not_called()
