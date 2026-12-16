"""S2 authority and reachability checks with synthetic profiles and commands."""
import contextlib
import io
import json
import os
import sys
from unittest import mock

from test_assets import AssetTestCase, assets, write
import project_base as base
import project_menu as menu
import project_real
import project_write
import sop


class Authority(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.root.parent / "home"), "PATH": "",
                                                     "AGENTHELM_LANG": "zh"}, clear=True))
        self.profile(None)
        self.provider = self.open()

    def open(self):
        return project_real.RealProvider(self.root, True, offline=True)

    def test_tools_malformed_unavailable_and_drift(self):
        self.assertEqual(self.provider.tools(), [])
        file = self.root / base.DEFAULT_TOOLS
        for extra in ({"requires": ["bad"]}, {"requires": {"env": "TOKEN"}}, {"network": "false"}, {"writes": 1}):
            write(file, json.dumps({"tools": [dict(id="try", command=["x"], **extra)]}))
            with self.assertRaises(base.EntryError):
                self.provider.tools()
        write(self.root / "local", "unexecutable").chmod(0o600)
        write(file, json.dumps({"tools": [dict(id="try", command=["./local"], requires={"commands": ["missing"]})]}))
        state = next(r for r in self.provider.capabilities() if r["id"] == "tools")
        self.assertEqual(state["state"], "unavailable")
        for expected in ("local", "missing"):
            self.assertIn(expected, state["reason"])
        tool = self.provider.tools()[0]
        write(file, json.dumps({"tools": [dict(id="try", command=[sys.executable])]}))
        with mock.patch("subprocess.run", side_effect=AssertionError), self.assertRaises(base.EntryError) as raised:
            self.provider.run_tool("try", expected=tool)
        self.assertEqual(raised.exception.code, "conflict")

    def test_adapter_is_never_an_implicit_command(self):
        path = self.root / assets.PROFILE
        def configure(value):
            write(path, json.dumps({"entry": {"items": {"command": [sys.executable], "write": value}}}))
        for value in ("false", "true", 0, 1, None):
            configure(value)
            with self.assertRaises(base.EntryError):
                self.open()
        configure(True)
        provider = self.open()
        with mock.patch("subprocess.run", side_effect=AssertionError):
            self.assertTrue(provider.overview()["items_pending"])
            self.assertEqual(project_write.record_capability(provider)[0], "available")
            provider.capabilities()
            provider.guide()
            provider._check_items([], [])
            configure(1)
            with mock.patch.object(project_write, "_tool_apply") as apply:
                with self.assertRaises(base.EntryError):
                    provider.record_apply({})
                apply.assert_not_called()
            configure(False)
            with self.assertRaises(base.EntryError):
                provider.record_apply({})
            with self.assertRaises(base.EntryError):
                self.open().record_preview(None, {})

    def test_sop_interview_and_quit(self):
        provider = mock.Mock()
        provider.sop.return_value = (0, {}, [])
        with mock.patch("builtins.input", side_effect=["i", "q"]), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(menu.Quit):
            menu.sop_detail_screen(provider, "review")
        self.assertEqual(provider.sop.call_args_list, [mock.call(["show", "review"]), mock.call(["interview", "review"])])

    def test_mcp_preflight_needs_client_evidence(self):
        report = {"mcps": [{"name": "docs", "logical_name": "docs", "client": "claude", "ref": "r-1",
                             "scope": "project", "status": {"approved": {"state": "no", "evidence": "setting"}}}],
                  "checked_at": "now"}
        state, reason = sop.check_requirement({"kind": "mcp", "name": "docs"}, self.root, report)
        self.assertEqual(state, "unknown")
        self.assertIn("approved=no(setting)", reason)
