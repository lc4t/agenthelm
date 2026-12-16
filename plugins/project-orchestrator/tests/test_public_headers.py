"""Exercise the real project entry with synthetic labels, files and a private HOME."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock, skipIf

from test_assets import AssetTestCase, assets, write
from test_graph_view import embedded
from test_home_labels import READ_GUARD
from test_project_cli import CLI, drive
from test_project_dashboard import GUARD, HOST
import project_base
import project_cli
import project_real


TITLE = "参见MEM-0001更新"
# Queries and explicit builds may write their user cache, never spawn a program.
QUERY_GUARD = """
import os, sys
def guard(event, args):
    if event in ('os.system', 'os.posix_spawn', 'subprocess.Popen', 'socket.connect',
                 'socket.getaddrinfo', 'webbrowser.open'):
        os._exit(90)
sys.addaudithook(guard)
"""


class PublicHeaders(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.base = self.root.resolve()
        self.root = self.base / "sample"
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = dict(PATH="", HOME=str(self.home), TMPDIR=str(self.base), NO_COLOR="1",
                        PYTHONPATH=str(self.base), PYTHONDONTWRITEBYTECODE="1", AGENTHELM_LANG="zh")
        self.profile_data = {"name": TITLE, "memory": {"root": "docs/store"},
                             "work": {"assets": {"roots": ["docs"]}}}
        self.save()
        write(self.root / "docs/store/MEM-0001.md", "---\nid: MEM-0001\nsensitivity: private\n---\n")
        write(self.root / "docs/safe.md", "# Public\n")

    def save(self):
        write(self.root / assets.PROFILE, json.dumps(self.profile_data))

    def audit(self, *, write_cache=False, deny_docs=False):
        write(self.base / "sitecustomize.py", (QUERY_GUARD if write_cache else GUARD) + READ_GUARD)
        self.env["DENIED"] = str(self.root / "docs" if deny_docs else self.root / "blocked")

    def call(self, *args, lang="zh", machine=False, code=0, direct=False):
        # Direct CLI has no host inventory probe, even for the full guide.
        entry = [str(CLI)] if direct else [str(HOST), "project"]
        command = [sys.executable, *entry, *args, "--output", "json" if machine else "text"]
        p = subprocess.run(command, input="", capture_output=True, text=True, cwd=self.root,
                           env=dict(self.env, AGENTHELM_LANG=lang), timeout=25)
        self.assertEqual(p.returncode, code, p.stderr)
        if machine:
            payload = json.loads(p.stdout)
            self.assertEqual(payload["exit_code"], code)
            self.assertEqual(p.stderr, "")
            return payload.get("data", payload.get("error"))
        return p.stdout + p.stderr

    def build(self, mode="--exclude-private"):
        self.audit(write_cache=True)
        self.assertTrue(self.call("graph", "build", mode, "--apply", machine=True)["applied"])

    def test_public_command_matrix(self):
        for state in ("missing", "fresh"):
            commands = [("fix", "rebuild-index"), ("tools",)]
            if state == "fresh":
                self.build()
                commands += [("find", "safe"), ("recent",)]
            for lang in ("zh", "en"):
                for args in commands:
                    query = args[0] in ("find", "recent")
                    self.audit(write_cache=query, deny_docs=not query)
                    with self.subTest(state=state, lang=lang, args=args):
                        text = self.call(*args, lang=lang)
                        data = self.call(*args, lang=lang, machine=True)
                        self.assertNotIn("MEM-0001", str(data))
                        self.assertNotIn("MEM-0001", text)
                        self.assertTrue(text.startswith(("项目" if lang == "zh" else "project") + " · "))
                        if query:
                            self.assertEqual([row["path"] for row in data["results"]],
                                             ["docs/safe.md"] if args[0] == "find" else [])
                            self.assertEqual(data["index"]["status"], "fresh")

    def test_directory_fallback_and_other_entries(self):
        self.root = self.root.rename(self.base / TITLE)
        self.profile_data.pop("name")
        self.profile_data["work"]["mode"] = "case-workspace"
        self.profile_data["entry"] = {"launcher": "work"}
        self.save()
        self.audit(deny_docs=True)
        for args in ((), ("--no-input",), ("--help",), ("progress",), ("capabilities",),
                     ("extensions", "static"), ("guide",)):
            for machine in (True, False):
                with self.subTest(args=args, machine=machine):
                    data = self.call(*args, direct=args[0:1] in (("guide",), ("capabilities",)), machine=machine)
                    if machine and args == ("guide",):
                        self.assertEqual((data["launcher"], data["command"]), ("work", "./work"))
                    self.assertNotIn("MEM-0001", str(data))
        (self.root / assets.PROFILE).unlink()
        for args in ((), ("--project", str(self.root))):
            for machine in (True, False):
                with self.subTest(missing=args, machine=machine):
                    data = self.call(*args, machine=machine, code=4)
                    if machine:
                        self.assertEqual(data["code"], "not-a-project")
                    self.assertNotIn("MEM-0001", str(data))

    def test_no_label_probe_and_no_stale_name(self):
        self.build()
        self.profile_data["name"] = "参见MEM-00012更新"
        self.save()
        self.audit()
        self.assertIn(self.profile_data["name"], self.call("guide", direct=True))
        write(self.root / "docs/changed.md", "# new")
        self.assertEqual(self.call(machine=True)["index"]["status"], "stale")
        for state in ("stale", "git-required"):
            if state == "git-required":
                (self.root / ".git").mkdir()
                self.assertEqual(self.call(machine=True)["graph"]["reason"], state)
            self.audit(deny_docs=True)
            for args in (("fix", "rebuild-index"), ("tools",)):
                with self.subTest(state=state, args=args):
                    self.assertTrue(self.call(*args).startswith("项目 · "))

    def test_local_query_authorization_is_separate_from_public_title(self):
        self.build("--index-private")
        for value in (TITLE, "Studio", "参见MEM-00012更新"):
            self.profile_data["name"] = value
            self.save()
            with self.subTest(value=value):
                text = self.call("find", "MEM-0001")
                self.assertIn("MEM-0001.md", text)
                self.assertEqual(text.split(" · ")[0], "项目" if value == TITLE else value)
                self.assertEqual(self.call("recent").split(" · ")[0], "项目" if value == TITLE else value)

    def test_verified_labels_use_existing_classification_and_expire_on_stale_status(self):
        write(self.root / "docs/store/MEM-0001.md", "---\nid: ArcKey89\nsensitivity: private\n---\n")
        self.profile_data["name"] = "参见ArcKey89更新"
        self.save()
        self.build("--index-private")
        page = self.call("graph", "view", machine=True)
        self.assertEqual(embedded(Path(page["path"]).read_text())["project"], "项目")
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(assets, "Inventory", wraps=assets.Inventory) as scans, \
                mock.patch("subprocess.Popen", side_effect=AssertionError):
            provider = project_real.RealProvider(self.root, True)
            self.assertEqual(provider.index_state()["status"], "fresh")
            self.assertNotIn("ArcKey89", project_cli.header(provider, "Test")[0])
            self.profile_data["name"] = "Studio"
            self.save()
            self.assertEqual(provider.index_state()["status"], "fresh")
            self.assertIn("Studio", project_cli.header(provider, "Test")[0])
            write(self.root / "docs/new.md", "# added")
            self.assertEqual(provider.index_state()["status"], "stale")
            self.assertNotIn("Studio", project_cli.header(provider, "Test")[0])
            self.assertEqual(scans.call_count, 3)

    def test_ambiguous_record_headers_never_authorize_public_titles(self):
        self.profile_data["name"] = "参见ArcKey89更新"
        self.save()
        for mode in ("--exclude-private", "--index-private"):
            for fields in ("id: ArcKey89\nsensitivity: shared", "id: ArcKey89\nid: Alternate",
                           "id: 'ArcKey89'"):
                with self.subTest(mode=mode, fields=fields):
                    write(self.root / "docs/store/MEM-0001.md", f"---\n{fields}\nsensitivity: private\n---\n")
                    self.build(mode)
                    self.assertEqual(self.call(machine=True)["name"], "项目")
                    self.assertTrue(self.call("find", "safe").startswith("项目 · "))
                    page = self.call("graph", "view", machine=True)
                    self.assertEqual(embedded(Path(page["path"]).read_text())["project"], "项目")

    def test_profile_io_error_does_not_redisplay_project_directory(self):
        self.root = self.root.rename(self.base / TITLE)
        error = PermissionError(13, "Denied", str(self.root / assets.PROFILE))
        with mock.patch("private_paths.read_config", side_effect=error), self.assertRaises(project_base.EntryError) as ctx:
            project_base.read_profile(self.root)
        self.assertNotIn(TITLE, str(ctx.exception))
        self.assertEqual(ctx.exception.code, "profile-invalid")

    def test_formatter_never_probes_project(self):
        provider = project_real.RealProvider(self.root, True)
        with mock.patch.object(provider, "overview", side_effect=AssertionError), \
                mock.patch.object(provider, "index_state", side_effect=AssertionError), \
                mock.patch.object(assets, "Inventory", side_effect=AssertionError), \
                mock.patch("subprocess.Popen", side_effect=AssertionError):
            self.assertNotIn("MEM-0001", project_cli.header(provider, "Test")[0])

    @skipIf(sys.platform == "win32", "POSIX pseudo-terminal")
    def test_verified_home_name_is_reused_for_submenus(self):
        self.build()
        self.audit()
        for value in (TITLE, "Studio"):
            self.profile_data["name"] = value
            self.save()
            code, text = drive([sys.executable, str(HOST), "project"], ["?", "7", "5", "", "q"],
                               self.env, str(self.root))
            self.assertEqual(code, 0)
            self.assertNotIn("MEM-0001", text)
            self.assertIn(("项目" if value == TITLE else value) + " · 项目工具", text)
