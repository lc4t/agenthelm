"""Real graph menu and launcher, isolated projects only."""
import contextlib
import io
import json
import os
import sys
from unittest import mock, skipIf

from test_assets import ALPHA, AssetTestCase, assets, case_record
from test_project_cli import drive
import project_cli
import project_graph
import project_menu
import project_real


class MenuGraph(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        base = self.root.parent
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(base / "home"), "PATH": "",
            "XDG_CACHE_HOME": str(self.cache), "XDG_STATE_HOME": str(base / "state"),
            "AGENTHELM_LANG": "zh"}, clear=True))
        self.profile({"mode": "case-workspace"})
        case_record(self.root, ALPHA, "Example", files={f"docs/test-{i}.md": "sample" for i in range(8)})
        self.provider = project_real.RealProvider(self.root, True)

    def menu(self, *inputs):
        output = io.StringIO()
        with mock.patch("builtins.input", side_effect=[*inputs, ""]), contextlib.redirect_stdout(output):
            code = project_menu.standalone(project_menu.graph_screen, self.root)
        return code, output.getvalue()

    def test_cancel_and_preview_never_scan_then_force_and_verify(self):
        with mock.patch.object(assets, "Inventory", side_effect=AssertionError):
            self.assertIn("已取消", self.menu("1", "1", "")[1])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(project_cli.main(["graph", "build", "--project", str(self.root),
                                                   "--index-private", "--output=json"]), 0)
            self.assertFalse(json.loads(output.getvalue())["data"]["applied"])
        self.assertFalse(self.cache.exists())
        self.assertEqual(project_menu.graph_call(self.root)["private_mode"], "legacy")
        for key, mode in (("2", "exclude"), ("1", "include"), ("1", "include")):
            self.assertIn("已重建并读回", self.menu("1", key, "yes")[1])
            self.assertEqual(project_menu.graph_call(self.root)["private_mode"], mode)
        ok = []
        self.provider._check_index([], ok)
        self.assertIn("8 份", str(ok))
        self.assertEqual(len(assets.check(self.project(), limit=5)["unclaimed"][ALPHA]), 5)

    def test_queries_preserve_numbers_and_export_only_opens_on_request(self):
        self.provider.find(["test"])
        saved = self.provider.last()
        self.assertTrue(saved)
        code, output = self.menu("2", "3", "xyz-not-found", "4", "case:"+ALPHA, "5", "case:"+ALPHA,
                                 "6", "case:"+ALPHA, "case:"+ALPHA)
        for term in ("overview", "没有匹配节点", "neighbors", "lineage", "path"):
            self.assertIn(term, output)
        self.assertEqual(saved, self.provider.last())
        with mock.patch.object(project_graph.graph_view, "_open", return_value=False) as launch:
            self.assertIn("离线图已生成", self.menu("7")[1])
            launch.assert_not_called()
            self.assertIn("浏览器未能打开", self.menu("8")[1])
            launch.assert_called_once()
            with mock.patch.object(project_graph.graph_view, "export", side_effect=assets.AssetError("hidden")):
                code, output = self.menu("8")
                self.assertEqual(code, 1)
                self.assertNotIn("hidden", output)
                launch.assert_called_once()

    def test_numbered_actions_revalidate_and_respect_depth(self):
        self.provider.find(["test"])
        with mock.patch.object(self.provider, "refs", wraps=self.provider.refs) as refs, \
                mock.patch("builtins.input", side_effect=["p 1", "r1 --depth 2", ""]), \
                contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(project_menu.Back):
            project_menu.find_screen(self.provider)
        self.assertIn(str(self.root), out.getvalue())
        self.assertEqual(refs.call_args.kwargs["depth"], 2)
        self.assertFalse(self.provider.last(expected=[]))

    @skipIf(sys.platform == "win32", "requires a POSIX pseudo-terminal")
    def test_terminal(self):
        code, text = drive([sys.executable, project_cli.__file__, "--project", str(self.root), "graph"],
                           ["1", "2", "yes", "2", "q"], dict(os.environ), str(self.root))
        self.assertEqual(code, 0, text)
        self.assertIn("已重建并读回", text)
        self.assertIn("overview", text)
