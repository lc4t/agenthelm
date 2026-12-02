"""Content refresh has three entries (update --only content, fix update-content, init_project.py --mode refresh) that are not
interchangeable: ``update --only content`` handles only projects with a content lock, and after a language switch it has nothing
to update. The hints must point at the entry that really does the job, and ``agenthelm --help`` lists ``nudge``."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
REPO = Path(__file__).resolve().parents[3]
INIT = REPO / "plugins/agents-init/skills/agents-init/scripts/init_project.py"
CLI = RUNTIME / "agenthelm.py"
LATEST = REPO / "latest.json"
LOCK = ".agents/moe.sakanano.agent-pack/content.lock.json"
CJK = re.compile(r"[一-鿿]")


class ContentEntryHintTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        (self.base / "home").mkdir()
        self.root = self.base / "proj"
        self.root.mkdir()
        self.env = {"HOME": str(self.base / "home"), "PATH": os.environ.get("PATH", "")}

    def init(self) -> None:
        done = subprocess.run([sys.executable, str(INIT), "--project", str(self.root), "--name", "T", "--project-type", "notes",
                               "--vcs", "none", "--stack", "markdown", "--runtime", "local", "--agent-cli", "claude",
                               "--output", "json", "--apply"], capture_output=True, text=True, check=False,
                              env={**self.env, "AGENTHELM_LANG": "zh"})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def cli(self, *args: str, lang: str = "zh", project: bool = True) -> subprocess.CompletedProcess[str]:
        extra = ["--project", str(self.root), "--latest", str(LATEST)] if project else []
        return subprocess.run([sys.executable, str(CLI), *args, *extra], capture_output=True, text=True, check=False,
                              env={**self.env, "AGENTHELM_LANG": lang}, timeout=120)

    def drop_baseline_of_agents_md(self) -> None:
        lock = json.loads((self.root / LOCK).read_text(encoding="utf-8"))
        entry = next(iter(lock["packs"].values()))
        entry["files"].pop("AGENTS.md")
        entry.pop("file_versions", None)
        (self.root / LOCK).write_text(json.dumps(lock), encoding="utf-8")
        with (self.root / "AGENTS.md").open("a", encoding="utf-8") as handle:
            handle.write("\nmine\n")

    def test_a_file_without_a_baseline_in_a_locked_project_points_at_update_only_content(self) -> None:
        self.init()
        self.drop_baseline_of_agents_md()
        for lang in ("zh", "en"):
            done = self.cli("update", "--only", "content", lang=lang)
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertIn("update --only content --keep AGENTS.md", done.stdout)
            self.assertNotIn("fix update-content", done.stdout)
            if lang == "en":
                self.assertFalse(CJK.search(done.stdout), done.stdout)
        # what the hint says to run really handles the file (a preview here: nothing is written without --apply)
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        preview = self.cli("update", "--only", "content", "--keep", "AGENTS.md")
        self.assertEqual(preview.returncode, 0, preview.stdout)
        self.assertIn("AGENTS.md", preview.stdout)
        self.assertNotIn("没有内容锁", preview.stdout)
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)

    def test_a_project_without_a_lock_is_told_that_only_fix_update_content_handles_it(self) -> None:
        self.init()
        self.drop_baseline_of_agents_md()
        (self.root / LOCK).unlink()
        for lang in ("zh", "en"):
            done = self.cli("update", "--only", "content", lang=lang)
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertIn("fix update-content", done.stdout)
            self.assertNotIn("--keep AGENTS.md", done.stdout, "update --only content does not handle a project without a lock")
            if lang == "en":
                self.assertFalse(CJK.search(done.stdout), done.stdout)
        ignored = self.cli("update", "--only", "content", "--keep", "AGENTS.md")
        self.assertIn("没有内容锁", ignored.stdout)  # the entry the hint no longer recommends here really does nothing

    def test_help_lists_nudge_with_a_sentence_in_both_languages(self) -> None:
        for lang in ("zh", "en"):
            done = self.cli("--help", lang=lang, project=False)
            self.assertEqual(done.returncode, 0, done.stderr)
            line = next((item for item in done.stdout.splitlines() if re.match(r"\s+nudge\b", item)), None)
            self.assertIsNotNone(line, done.stdout)
            self.assertIn("hook", done.stdout)
            if lang == "en":
                self.assertFalse(CJK.search(done.stdout), done.stdout)

    def test_nudge_still_runs_through_the_early_dispatch(self) -> None:
        done = self.cli("nudge", "--help", lang="en", project=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("install-hooks", done.stdout)

    def test_the_other_entries_name_the_recommended_one(self) -> None:
        init_help = subprocess.run([sys.executable, str(INIT), "--help"], capture_output=True, text=True, check=False,
                                   env={**self.env, "AGENTHELM_LANG": "en"})
        self.assertIn("agenthelm update --only content", " ".join(init_help.stdout.split()))
        fix_help = self.cli("fix", "--help", lang="en", project=False)
        self.assertIn("agenthelm update --only content", " ".join(fix_help.stdout.split()))


if __name__ == "__main__":
    unittest.main()
