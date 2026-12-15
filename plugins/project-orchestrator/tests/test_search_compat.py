"""Exercise WF and Project in separate processes, without any installed commands."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
HOST = RUNTIME.parents[1] / "agent-pack/runtime/agenthelm.py"
sys.path.insert(0, str(RUNTIME))
import assets
import project_real
import search_state
import terminal_render
import wf


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "project"
        self.home, self.bin = self.base / "home", self.base / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        self.env = {"HOME": str(self.home), "PATH": str(self.bin), "XDG_CACHE_HOME": str(self.home / "cache"),
                    "AGENTHELM_LANG": "zh", "NO_COLOR": "1", "PYTHONDONTWRITEBYTECODE": "1",
                    "TMPDIR": str(self.base), "GIT_CONFIG_NOSYSTEM": "1"}
        self.profile = self.root / assets.PROFILE
        self.profile.parent.mkdir(parents=True)
        self.profile.write_text('{"work":{"mode":"legacy"},"entry":{"items":{"command":["never-run"]}}}')
        self.docs = self.root / "cases/a/docs"
        self.docs.mkdir(parents=True)
        self.head = self.docs / "report_v2.md"
        self.head.write_text("# Report\n")
        (self.docs / "report_v1.md").write_text("# Report\n")
        os.utime(self.head, (1000000000, 1000000000))
        self.marker = self.base / "external"
        for name in ("open", "pbcopy", "wl-copy", "xdg-open", "never-run"):
            stub = self.bin / name
            stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.marker}"\n')
            stub.chmod(0o700)

    def call(self, *args, tool="project_cli", root=None, runtime=RUNTIME, code=0, stdin=""):
        entry = [HOST, "project"] if tool == "host" else [runtime / (tool + ".py")]
        result = subprocess.run([sys.executable, *entry, "--project", root or self.root, *args], cwd=self.base,
                                input=stdin, text=True, capture_output=True, env=self.env, timeout=20)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        return result

    def data(self, *args, **kw):
        result = self.call(*args, "--output", "json", **kw)
        return json.loads(result.stdout)

    def cache(self):
        return next(self.home.rglob(assets.LAST_NAME))

    def test_removed_wf_in_a_copy_does_not_break_imports_or_real_commands(self):
        runtime = self.base / "standalone"
        shutil.copytree(RUNTIME, runtime, ignore=shutil.ignore_patterns("wf.py", "__pycache__"))
        for name in ("project_cli", "project_menu", "project_extensions", "project_ext_actions"):
            result = subprocess.run([sys.executable, "-c", f"import {name}, sys; assert 'wf' not in sys.modules"],
                                    cwd=runtime, env=self.env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.data("find", "report", runtime=runtime)["ok"])
        self.assertEqual(self.call("p", "1", runtime=runtime).stdout, str(self.head) + "\n")
        for name in ("S", "Style", "clip", "term_width", "display_width"):
            self.assertIs(getattr(wf, name), getattr(terminal_render, name))

    def test_real_host_and_wf_share_numbers_versions_and_recent_without_writing_project(self):
        def tree():
            return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        before = tree()
        result = self.data("find", "report", "--kind", "deliverable", "--ext", "md", "--in", "a", tool="host")
        self.assertEqual(result["data"]["results"][0]["name"], self.head.name)
        self.assertEqual(self.call("p", "1", tool="wf").stdout, str(self.head) + "\n")
        self.assertIn("report_v1.md", self.call("v", "1").stdout)
        self.assertEqual(self.cache().stat().st_mode & 0o777, 0o600)
        self.call("missing", tool="wf", code=1)
        self.assertEqual(self.data("recent", tool="wf")["returned"], 1)
        self.assertEqual(self.call("p", "1", tool="host").stdout, str(self.head) + "\n")
        self.assertEqual(self.data("recent")["data"]["returned"], 1)
        self.assertIn("report_v1.md", self.call("v", "1", tool="wf").stdout)
        self.assertEqual(tree(), before)
        self.assertFalse(self.marker.exists())

    def test_empty_and_failed_search_never_reuse_numbers_or_mix_json_with_text(self):
        for tool, query in (("wf", ["absent"]), ("project_cli", ["find", "absent", "--output=json"])):
            self.call("find", "report")
            self.call(*query, tool=tool, code=1)
            self.assertEqual(list(self.home.rglob(assets.LAST_NAME)), [])
            self.assertEqual(self.data("refs", "1", tool="wf", code=1)["code"], "not-found")
            self.call("o", "1", code=1)
        self.call("report", tool="wf")
        self.call("find", "-o", code=2)
        self.call("p", "1", code=1)
        self.call("find", "report")
        (self.root / assets.SYNONYMS).write_text("{")
        self.call("find", "report", code=4)
        (self.root / assets.SYNONYMS).unlink()
        self.call("o", "1", tool="wf", code=1)
        self.assertFalse(self.data("p", "x", code=2)["ok"])
        self.assertFalse(self.data("refs", "absent", "--depth", "0", code=2)["ok"])
        self.assertFalse(self.data("--project", tool="wf", code=2)["ok"])
        self.assertFalse(self.marker.exists())

    def test_project_isolation_policy_change_corruption_expiry_and_symlink_fail_closed(self):
        other = self.base / "other"
        shutil.copytree(self.root, other)
        self.call("find", "report")
        cache = self.cache()
        self.call("p", "1", root=other, code=1)
        self.call("find", "report", root=other)
        other_cache = next(p for p in self.home.rglob(assets.LAST_NAME) if p != cache)
        shutil.copyfile(cache, other_cache)
        self.call("o", "1", root=other, code=1)
        self.profile.write_text('{"work":{"mode":"legacy","assets":{"policy":"changed"}}}')
        for key in "ofcpvr":
            result = self.call(key, "1", code=1)
            self.assertNotIn("report", result.stdout + result.stderr)
        self.call("find", "report")
        original = cache.read_text()
        for bad in ("{", "null", '[{"path":"../outside"}]', original.replace("v1.md", "v3.md")):
            cache.write_text(bad)
            self.call("v", "1", tool="wf", code=1)
        cache.write_text(original)
        old = time.time() - search_state.MAX_AGE - 60
        os.utime(cache, (old, old))
        self.call("o", "1", code=1)
        self.call("find", "report")
        for number in ("0", "99"):
            self.assertFalse(self.data("p", number, code=1)["ok"])
        self.head.unlink()
        self.head.symlink_to(other / self.head.relative_to(self.root))
        self.call("o", "1", tool="wf", code=1)
        self.call("p", "1", code=1)
        self.assertFalse(self.marker.exists())

    def test_current_policy_must_still_allow_every_version_and_same_name_replacement_is_stale(self):
        self.call("find", "report")
        with mock.patch.dict(os.environ, self.env, clear=True):
            project = assets.Project(self.root)
            self.assertTrue(search_state.load_last(project))
            # Model a policy change outside the Profile with an unchanged index.
            with mock.patch.object(assets, "find", return_value={"results": [
                    {"path": "cases/a/docs/report_v2.md", "versions": []}]}):
                self.assertEqual(search_state.load_last(project), [])
        replacement = self.base / "replacement"
        replacement.write_text("# Hidden\n")
        os.utime(replacement, (1000000000, 1000000000))
        replacement.replace(self.head)
        self.call("o", "1", code=1)
        self.assertFalse(self.marker.exists())

    def test_hints_and_json_never_mix_and_demo_has_no_cache(self):
        self.assertIn("agenthelm project find", self.call("report", tool="wf").stderr)
        self.assertEqual(self.call("report", "--output=json", tool="wf").stderr, "")
        self.assertTrue(self.data("--help", tool="wf")["help"])
        self.assertTrue(self.data("find", "--help")["data"]["help"])
        self.assertTrue(self.data("recent", "--demo", "study")["demo"])
        self.assertEqual(self.data("p", "1", "--demo", "study", code=4)["error"]["code"], "unavailable")
        self.assertEqual(self.call("p", "1").stdout.strip(), str(self.head))
        for tool, query in (("wf", [""]), ("project_cli", ["find", "  "])):
            self.call("find", "report")
            self.call(*query, tool=tool, code=2)
            self.call("p", "1", code=1)

    def test_no_profile_stays_on_wf_and_assets_and_interactive_miss_clears_numbers(self):
        self.profile.unlink()
        self.assertEqual(self.call("report", "ext:md", "kind:deliverable", tool="wf").stderr, "")
        self.assertEqual(self.call("p", "1", tool="wf").stdout.strip(), str(self.head))
        self.assertEqual(self.data("find", "report", code=4)["error"]["code"], "not-a-project")
        result = self.call(tool="wf", stdin="p1\nabsent\no1\nq\n")
        self.assertIn(str(self.head), result.stdout)
        self.assertIn("没有第 1 项", result.stdout)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.data("check", tool="wf"), self.data("check", tool="assets"))
        self.assertEqual(self.data("cases", tool="wf"), self.data("cases", tool="assets"))
        self.assertEqual(self.data("rebuild", tool="wf")["action"], "rebuilt")

    def test_shortcuts_are_query_only_in_json_and_numeric_open_remains_literal(self):
        for key in "ofc":
            self.assertEqual(self.data("-" + key, "report", tool="wf")["returned"], 1)
            self.assertNotIn("action", self.data("find", "-" + key, "report")["data"])
            self.assertFalse(self.data(key, "1")["data"]["executed"])
        self.assertFalse(self.marker.exists())
        (self.root / "1").write_text("one")
        self.env["AGENTHELM_OPEN"] = "print"
        self.assertEqual(self.data("open", "1")["data"]["absolute"], str(self.root / "1"))
        for key, action in zip("ofc", ("open", "reveal", "copy")):
            self.assertIn(str(self.head), self.call("find", "-" + key, "report").stdout)
            self.assertIn(str(self.head), self.call(key, "1").stdout)
            self.assertEqual(self.data("find", "report", "--" + action, "1")["data"]["action"]["action"], action)
        self.assertFalse(self.marker.exists())

    def test_wf_text_flags_select_first_and_interactive_numbers_do_not_drift(self):
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("sys.stdout", io.StringIO()):
            project = assets.Project(self.root)
            for flag, action in (("-o", "open"), ("-f", "reveal"), ("-c", "copy")):
                with mock.patch.object(wf, "do_action") as execute:
                    self.assertEqual(wf.command(project, [flag, "report"], "text")[0], 0)
                    execute.assert_called_once_with(action, "cases/a/docs/report_v2.md", project)
            provider = project_real.RealProvider(self.root, True)
            shown = provider.find(["report"])["results"]
            self.assertTrue(provider.last(expected=shown))
            self.call("report_v1", tool="wf")
            self.assertEqual(provider.last(expected=shown), [])
            self.assertEqual(self.call("p", "1").stdout.strip(), str(self.docs / "report_v1.md"))

    def test_macos_and_linux_commands_are_simulated(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            provider = project_real.RealProvider(self.root, True)
            path = self.head.relative_to(self.root).as_posix()
            for platform in ("darwin", "linux"):
                for action in ("open", "reveal", "copy"):
                    with mock.patch.object(sys, "platform", platform), mock.patch("sys.stdout", io.StringIO()), \
                            mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
                        wf.do_action(action, path, assets.Project(self.root))
                        self.assertEqual(run.call_count, int(platform == "darwin"))
                        run.reset_mock()
                        self.assertTrue(provider.act(action, path)["executed"])
                        if action == "copy":
                            self.assertEqual(run.call_args.kwargs["input"], str(self.head).encode())
                        elif platform == "darwin" and action == "reveal":
                            self.assertEqual(run.call_args.args[0], ["open", "-R", str(self.head)])
                        else:
                            self.assertIn(str(self.head.parent), run.call_args.args[0][-1])

    def test_directory_and_second_layer_refs_match_assets_and_keep_flat_fields(self):
        for owner, dst in (("b", "cases/a/docs/"), ("c", "cases/b/index.md")):
            folder = self.root / "cases" / owner
            folder.mkdir()
            (folder / "index.md").write_text(f"[资料]({dst})\n")
        path = self.head.relative_to(self.root).as_posix()
        plain = self.data("refs", path)["data"]
        self.assertEqual(plain["inbound"], ["cases/b/index.md"])
        self.call("find", "report")
        data = self.data("r", "1", "--depth", "2")["data"]
        expected = self.data("refs", path, "--depth", "2", tool="assets")
        self.assertEqual(data["inbound_details"], expected["inbound"])
        self.assertEqual([item["depth"] for item in data["inbound_details"]], [1, 2])
        self.assertEqual(data["affected"], ["b", "c"])
        self.assertEqual(self.data("refs", "1", "2", tool="wf"), expected)
        output = self.call("refs", path, "--depth", "2").stdout
        for fragment in ("经目录 cases/a/docs/", "第 2 层", "改动会波及"):
            self.assertIn(fragment, output)
        self.assertEqual(self.data("refs", "absent", code=1)["error"]["code"], "not-found")
