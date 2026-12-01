"""An unreadable or unrecognised ``agy plugin list --json`` is an unknown install state in every preview (#185).

Only ``[]`` (or an array of objects) is a list of plugins. A failed command, text that is not JSON, and any other JSON shape
(an object, a string, a number, ``null``, an array holding a non-object) say nothing about what is installed: ``check``,
the ``install`` preview and the ``update`` preview all say so, and none of them reads the list more than once per run.
The stub ``agy`` (``fixtures/clients/agy/bin/agy``) logs every call; a real client is never run.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "runtime"))

import agent_pack_probe  # noqa: E402
import test_agy_client as agy  # noqa: E402

UNKNOWN_SHAPES = {"object": "{}", "object with a plugins array": '{"plugins": []}', "string": '"none"', "number": "7",
                  "null": "null", "array of strings": '["agent-pack"]', "array with a non-object": '[{"name": "agent-pack"}, 3]',
                  "nested array": "[[]]"}
UNREADABLE = {"not json": "please log in", "empty output": ""}


class Cases(agy.Fixture):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.dict(os.environ, {"AGENTHELM_LANG": "en"})
        patch.start()
        self.addCleanup(patch.stop)

    def lists(self) -> int:
        return sum(1 for line in self.called() if line.startswith("plugin list"))

    def raw(self, text: str) -> None:
        patch = mock.patch.dict(os.environ, {"AGY_STUB_LIST_RAW": text})
        patch.start()
        self.addCleanup(patch.stop)

    def cases(self):
        for label, text in {**UNKNOWN_SHAPES, **UNREADABLE}.items():
            yield label, text

    def run_counted(self, *args: str, fmt: str = "json") -> tuple[int, str]:
        before = self.lists()
        code, out, err = self.run_cli(*args, fmt=fmt)
        self.assertEqual(self.lists() - before, 1, args)  # one read per run, whatever the answer was
        return code, out + err

    def test_check_says_unknown_once(self) -> None:
        for label, text in self.cases():
            with self.subTest(shape=label):
                patch = mock.patch.dict(os.environ, {"AGY_STUB_LIST_RAW": text})
                patch.start()
                self.addCleanup(patch.stop)
                code, out = self.run_counted("check", "--no-project")
                report = json.loads(out)
                self.assertEqual(code, 0)
                self.assertIn("agy", report["summary"]["install_state_unknown"])
                self.assertIsNone(report["install_state"]["clients"]["agy"]["state"])
                _code, text_out = self.run_counted("check", "--no-project", fmt="text")
                self.assertIn("the state is unknown", text_out)
                self.assertNotIn("install --client agy", text_out)

    def test_install_preview_keeps_the_asked_steps_and_marks_the_state(self) -> None:
        for label, text in self.cases():
            with self.subTest(shape=label):
                patch = mock.patch.dict(os.environ, {"AGY_STUB_LIST_RAW": text})
                patch.start()
                self.addCleanup(patch.stop)
                code, out = self.run_counted("install", "--client", "agy", "--source", str(self.source))
                payload = json.loads(out)
                step = [item for item in payload["steps"] if item["client"] == "agy"][0]
                self.assertEqual((code, step["status"]), (0, "preview"))
                self.assertIn("plugin install", step["command"])  # the step the user asked for stays
                self.assertIn("current install state was not read", step["note"])  # ... and says the current state was not read
                self.assertEqual(list(payload["install_state_unknown"]), ["agy"])
                _code, text_out = self.run_counted("install", "--client", "agy", "--source", str(self.source), fmt="text")
                self.assertIn("current install state was not read", text_out)
                self.assertEqual(self.commands(), [])  # a preview runs nothing but the list

    def test_update_preview_never_says_nothing_to_update(self) -> None:
        for label, text in self.cases():
            with self.subTest(shape=label):
                patch = mock.patch.dict(os.environ, {"AGY_STUB_LIST_RAW": text})
                patch.start()
                self.addCleanup(patch.stop)
                code, out = self.run_counted("update", "--no-project", "--client", "agy", "--source", str(self.source))
                payload = json.loads(out)
                self.assertEqual((code, payload["steps"]), (0, []))
                self.assertNotIn("Nothing to update", payload["message"])
                self.assertIn("the state is unknown", payload["message"])
                self.assertEqual(list(payload["summary"]["install_state_unknown"]), ["agy"])
                _code, text_out = self.run_counted("update", "--no-project", "--client", "agy", "--source", str(self.source), fmt="text")
                self.assertNotIn("Nothing to update", text_out)
                self.assertIn("the state is unknown", text_out)
                self.assertEqual(self.commands(), [])

    def test_a_failing_command_is_unknown_too(self) -> None:
        patch = mock.patch.dict(os.environ, {"AGY_STUB_LIST_FAIL": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        _code, out = self.run_counted("update", "--no-project", "--client", "agy", "--source", str(self.source), fmt="text")
        self.assertNotIn("Nothing to update", out)
        self.assertIn("the state is unknown", out)
        _code, out = self.run_counted("install", "--client", "agy", "--source", str(self.source), fmt="text")
        self.assertIn("current install state was not read", out)

    # the readable lists keep their output
    def test_an_empty_array_is_no_plugins(self) -> None:
        self.raw("[]")
        _code, out = self.run_counted("update", "--no-project", "--client", "agy", "--source", str(self.source))
        payload = json.loads(out)
        self.assertEqual(payload["message"], "Nothing to update.")
        self.assertNotIn("install_state_unknown", payload["summary"])
        _code, out = self.run_counted("install", "--client", "agy", "--source", str(self.source))
        payload = json.loads(out)
        self.assertNotIn("install_state_unknown", payload)
        self.assertTrue(all("note" not in step for step in payload["steps"]))
        _code, out = self.run_counted("check", "--no-project")
        self.assertNotIn("install_state_unknown", json.loads(out)["summary"])

    def test_a_listed_plugin_is_read_as_before(self) -> None:
        self.install_old()
        _code, out = self.run_counted("update", "--no-project", "--client", "agy", "--source", str(self.source))
        payload = json.loads(out)
        self.assertEqual([step["client"] for step in payload["steps"]], ["agy"])
        self.assertNotIn("message", payload)
        self.assertNotIn("install_state_unknown", payload["summary"])

    def test_the_shape_rule(self) -> None:
        ok = lambda data: agent_pack_probe.plugin_list_shape_known({"ok": True, "data": data})  # noqa: E731
        self.assertTrue(ok([]))
        self.assertTrue(ok([{"name": "a"}, {"other": 1}]))
        for data in ({}, {"plugins": []}, "x", 1, None, [1], [[]], [{"name": "a"}, "b"]):
            self.assertFalse(ok(data), data)
        self.assertFalse(agent_pack_probe.plugin_list_shape_known({"ok": False, "reason": "timeout"}))


if __name__ == "__main__":
    unittest.main()
