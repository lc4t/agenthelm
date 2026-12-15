"""Verify public home labels through the host, with no client or process access."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import skipIf

from test_assets import AssetTestCase, assets, write
from test_project_cli import drive
from test_project_dashboard import GUARD, HOST
import asset_policy

# The existing home audit hook blocks writes, sockets and program launches. Also
# fail on attempts to obtain missing classification evidence from protected roots.
READ_GUARD = """
def check_access(event, args):
    if event in ('open', 'os.listdir', 'os.scandir') and args and isinstance(args[0], (str, bytes)):
        name = os.path.abspath(os.fsdecode(args[0]))
        for item in os.environ['DENIED'].split(os.pathsep):
            if name == item or name.startswith(item + os.sep):
                os._exit(91)
sys.addaudithook(check_access)
"""


class HomeLabels(AssetTestCase):
    def prepare(self, state, *, fallback=False):
        base = Path(self.tmp) / state
        self.root = base / "参见MEM-0001更新"
        self.home = base / "home"
        self.home.mkdir(parents=True)
        self.env = dict(PATH="", HOME=str(self.home), TMPDIR=str(base), PYTHONDONTWRITEBYTECODE="1",
                        NO_COLOR="1", COLUMNS="110", AGENTHELM_LANG="zh")
        self.config = self.root / assets.PROFILE
        self.profile_data = {"work": {"assets": {"roots": ["docs"]}},
                             "memory": {"root": "docs/store"}, "sop": {"root": "docs/flows"},
                             "privacy": {"forbidden_default_reads": ["docs/blocked"]},
                             "profile": {"project_type": ["中文FlowToken77结束", "SOP-045"]},
                             "entry": {"launcher": "MEM-0001"}}
        if not fallback:
            self.profile_data["name"] = "参见MEM-0001更新"
        write(self.config, json.dumps(self.profile_data))
        docs = self.root / "docs"
        write(docs / "store/MEM-0001.md", "---\nid: MEM-0001\nsensitivity: private\n---\n")
        write(docs / "flows/SOP-045/SOP.md", "---\nid: FlowToken77\nsensitivity: private\n---\n")
        write(docs / "blocked/secret.md", "never read")
        denied = [docs / "blocked"]
        if state != "missing":
            result = self.call(["graph", "build", "--index-private", "--apply", "--output=json"])
            self.assertTrue(json.loads(result)["data"]["applied"])
        if state == "git-required":
            (self.root / ".git").mkdir()
        elif state == "broken":
            next(self.home.rglob(assets.DB_NAME)).write_bytes(b"broken database")
        elif state == "stale":
            write(docs / "added.md", "# Changed")
        elif state == "scope":
            next(self.home.rglob(asset_policy.key(self.root) + ".json")).write_text('{"private_mode":"exclude"}')
        if state not in ("fresh", "stale"):
            denied.extend([docs / "store", docs / "flows"])
        write(base / "sitecustomize.py", GUARD + READ_GUARD)
        self.env.update(PYTHONPATH=str(base), DENIED=os.pathsep.join(map(str, denied)))

    def setUp(self):
        super().setUp()
        self.tmp = self.root.resolve().parent

    def call(self, args, terminal=False):
        command = [sys.executable, str(HOST), "project", "--project", str(self.root), "--offline", *args]
        if terminal:
            code, text = drive(command, ["1", "", "5", "", "q"], self.env, str(self.root))
            self.assertEqual(code, 0)
            self.assertIn("选择", text)
            self.assertIn("只预览重建索引", text)
            return text
        result = subprocess.run(command, cwd=self.root, env=self.env, input="", capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def tree(self):
        return {p: (p.stat().st_mode, p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.parent.rglob("*")}

    def test_unavailable_boundary_hides_every_label(self):
        for state, expected in (("git-required", "unknown"), ("missing", "missing"),
                                ("broken", "broken"), ("scope", "stale"), ("stale", "stale"), ("fresh", "fresh")):
            self.prepare(state, fallback=state == "broken")
            before = self.tree()
            for args in ([], ["--no-input"], ["--output=json"]):
                with self.subTest(state=state, args=args):
                    text = self.call(args)
                    self.assertEqual(before, self.tree())
                    if "--output=json" in args:
                        data = json.loads(text)["data"]
                        self.assertEqual(data["index"]["status"], expected)
                        if state == "git-required":
                            self.assertEqual(data["graph"]["reason"], state)
                        self.assertTrue({"name", "kind", "kind_label", "launcher"} <= data.keys())
                    self.assertFalse(any(key in text for key in ("MEM-0001", "FlowToken77", "SOP-045", str(self.root))))

    @skipIf(sys.platform == "win32", "POSIX pseudo-terminal")
    def test_interactive_home_does_not_expose_fallback_or_labels(self):
        for state in ("git-required", "missing", "scope", "broken", "fresh"):
            with self.subTest(state=state):
                self.prepare(state, fallback=state == "missing")
                before = self.tree()
                text = self.call([], terminal=True)
                self.assertEqual(before, self.tree())
                self.assertFalse(any(key in text for key in ("MEM-0001", "FlowToken77", "SOP-045", str(self.root))))

    def test_normal_labels_and_nearby_identifiers_remain_visible_with_a_checked_boundary(self):
        self.prepare("fresh")
        self.profile_data.update(name="参见MEM-00012更新", profile={"project_type": ["SOP-045-free", "study"]},
                                 entry={"launcher": "menu"})
        write(self.config, json.dumps(self.profile_data))
        data = json.loads(self.call(["--output=json"]))["data"]
        self.assertEqual(data["name"], self.profile_data["name"])
        self.assertEqual(data["launcher"], "menu")
        self.assertIn("SOP-045-free", data["kind_label"])
