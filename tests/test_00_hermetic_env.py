"""The test process runs in a throw-away home with a minimal git configuration (#28).

This file sorts first, so unittest discovery imports ``hermetic_env`` (which does the isolation) before any other
test module. The guard tests start child processes with a deliberately dirty parent environment to prove the
isolation holds for the process under test and for everything it spawns.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hermetic_env  # noqa: E402,F401  (the import is the isolation)

ROOT = HERE.parent
SUITES = (  # the root suite is this file itself; running it from here would recurse
    "plugins/agents-init/skills/agents-init/scripts", "plugins/agent-pack/tests",
    "plugins/opinion-manager/tests", "plugins/project-orchestrator/tests",
)
PROBE = r"""
import json, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import hermetic_env
def sh(*args, **kw):
    return subprocess.run(args, capture_output=True, text=True, **kw).stdout.strip()
home = Path(os.environ["HOME"])
child = subprocess.run([sys.executable, "-c", "import os; print(os.environ['HOME'])"], capture_output=True, text=True).stdout.strip()
print(json.dumps({
    "home": str(home), "child_home": child,
    "agenthelm_dirs": [p for p in (".config/agenthelm", ".local/share/agenthelm", ".agents", ".claude", ".codex") if (home / p).exists()],
    "xdg": {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")},
    "git_user": sh("git", "config", "--global", "user.name"),
    "git_branch": sh("git", "config", "--global", "init.defaultBranch"),
    "git_sign": sh("git", "config", "--global", "commit.gpgsign"),
    "tags": sh("git", "-C", sys.argv[2], "tag", "-l").splitlines(),
}))
"""


def dirty_environment(base: Path) -> tuple[dict, Path]:
    """A parent environment that looks like a developer machine: real-looking state and a customised git."""
    home = base / "dirty-home"
    for relative in (".config/agenthelm", ".local/share/agenthelm", ".agents/skills", ".claude", ".codex"):
        (home / relative).mkdir(parents=True)
    (home / ".config/agenthelm/config.json").write_text('{"language": "zh"}', encoding="utf-8")
    (home / ".gitconfig").write_text(
        "[init]\n\tdefaultBranch = main\n[user]\n\tname = Dirty User\n\temail = dirty@example.invalid\n[commit]\n\tgpgsign = false\n",
        encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith(("XDG_", "GIT_CONFIG", "AGENTHELM_TEST"))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "xdg-config"), XDG_DATA_HOME=str(home / "xdg-data"),
               CLAUDE_CONFIG_DIR=str(home / ".claude"), CODEX_HOME=str(home / ".codex"))
    return env, home


class HermeticEnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.env, self.dirty_home = dirty_environment(self.base)

    def test_this_process_is_isolated(self) -> None:
        home = Path(os.environ["HOME"])
        self.assertEqual(home, hermetic_env.HOME)
        for relative in (".config/agenthelm", ".local/share/agenthelm", ".agents", ".claude", ".codex"):
            self.assertFalse((home / relative).exists(), relative)
        for name in hermetic_env.REDIRECTS:
            self.assertNotIn(name, os.environ)
        self.assertEqual(os.environ["GIT_CONFIG_GLOBAL"], str(home.parent / "gitconfig"))
        self.assertEqual(os.environ["GIT_CONFIG_SYSTEM"], str(home.parent / "gitconfig-system"))

    def test_dirty_parent_environment_does_not_reach_the_process_or_its_children(self) -> None:
        run = subprocess.run([sys.executable, "-c", PROBE, str(HERE), str(ROOT)], env=self.env, capture_output=True, text=True, check=True)
        seen = json.loads(run.stdout)
        self.assertNotEqual(seen["home"], str(self.dirty_home))
        self.assertEqual(seen["child_home"], seen["home"])
        self.assertEqual(seen["agenthelm_dirs"], [])
        self.assertEqual(seen["xdg"], dict.fromkeys(seen["xdg"]))
        self.assertEqual(seen["git_user"], "Test User")
        self.assertEqual(seen["git_branch"], "master")
        self.assertEqual(seen["git_sign"], "false")
        self.assertFalse(Path(seen["home"]).exists() and Path(seen["home"]).parent.exists(), "the temporary home is removed at exit")

    def test_repository_tags_stay_readable(self) -> None:
        """AGENTHELM_REQUIRE_TAGS=1 reads the checkout's tags; replacing the global git configuration must not hide them."""
        own = subprocess.run(["git", "-C", str(ROOT), "tag", "-l"], capture_output=True, text=True, check=True).stdout.split()
        run = subprocess.run([sys.executable, "-c", PROBE, str(HERE), str(ROOT)], env=self.env, capture_output=True, text=True, check=True)
        self.assertEqual(sorted(json.loads(run.stdout)["tags"]), sorted(own))

    def test_every_suite_isolates_before_its_other_modules_load(self) -> None:
        for suite in SUITES:
            with self.subTest(suite=suite):
                run = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", suite, "-p", "test_00_hermetic_env.py"],
                                     cwd=ROOT, env=self.env, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("OK", run.stderr)
                self.assertNotIn("skipped", run.stderr)


if __name__ == "__main__":
    unittest.main()
