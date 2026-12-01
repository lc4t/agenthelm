"""Guard for the resident layer (#64): a freshly rendered AGENTS.md stays small and pointer-style.

The limits follow plugins/agents-init/references/layering.md. They leave room above today's output
(zh 2,810 bytes / en 3,117 bytes, longest section 9 lines) and fail when a template edit starts
putting long procedures into the entry file instead of a pointer.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("init_project.py")
MAX_BYTES = 4096
MAX_SECTION_LINES = 12


def sections(text: str) -> dict[str, int]:
    """Number of lines under each `## ` heading (headings inside fenced code are ignored)."""
    found: dict[str, int] = {}
    heading, fence = None, None
    for line in text.splitlines():
        marker = re.match(r"\s*(`{3,}|~{3,})", line)
        if marker:
            fence = None if fence and marker.group(1)[0] == fence else (fence or marker.group(1)[0])
        if not fence and line.startswith("## "):
            heading = line
            found[heading] = 0
        elif heading:
            found[heading] += 1
    return found


class ResidentLayerBudgetTests(unittest.TestCase):
    def render(self, language: str) -> str:
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as project:
            env = {**os.environ, "HOME": home, "AGENTHELM_LANG": language}
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--project", project, "--name", "Demo", "--project-type", "software",
                 "--vcs", "git", "--stack", "python", "--runtime", "python3", "--agent-cli", "claude",
                 "--language", language, "--apply", "--output", "json"],
                capture_output=True, text=True, env=env, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            return (Path(project) / "AGENTS.md").read_bytes().decode("utf-8")

    def test_rendered_agents_md_is_small_and_pointer_style(self) -> None:
        for language in ("zh", "en"):
            text = self.render(language)
            with self.subTest(language=language):
                self.assertLessEqual(len(text.encode("utf-8")), MAX_BYTES)
                found = sections(text)
                self.assertTrue(found, "AGENTS.md has no ## sections")
                for heading, lines in found.items():
                    self.assertLessEqual(lines, MAX_SECTION_LINES, f"{heading}: {lines} lines")

    def test_section_counter_ignores_headings_in_fences(self) -> None:
        text = "# T\n## A\none\n```\n## not a heading\nx\n```\n## B\ntwo\n"
        self.assertEqual(sections(text), {"## A": 5, "## B": 1})


if __name__ == "__main__":
    unittest.main()
