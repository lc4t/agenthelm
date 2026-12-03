"""The test process runs in a throw-away home with a minimal git configuration (#28).

This file sorts first, so unittest discovery imports ``hermetic_env`` (which does the isolation) before any other
test module. The guard tests start child processes with a deliberately dirty parent environment to prove the
isolation holds for the process under test and for everything it spawns.
"""
from __future__ import annotations

import json
import os
import shutil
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


PATH_PROBE = r"""
import json, shutil, sys
sys.path.insert(0, sys.argv[1])
import hermetic_env
print(json.dumps({"clients": {name: shutil.which(name) for name in hermetic_env.CLIENT_COMMANDS},
                  "tools": {name: bool(shutil.which(name)) for name in ("python3", "git", "sh")}}))
"""
# The test that failed on a machine with ``gemini`` installed (it expects the clients of a bare machine), and the
# stub-client fixtures that must keep working: each runs in a child whose PATH starts with fake client commands.
CLIENT_SENSITIVE = ("test_the_dangling_claude_link_is_reported_before_anything_is_written", "test_agy_client", "test_gemini_client")


def drivers_executables() -> set[str]:
    found: set[str] = set()
    for path in sorted((ROOT / "plugins" / "agent-pack" / "runtime" / "drivers").glob("*.json")):
        found.update(json.loads(path.read_text(encoding="utf-8")).get("detect", {}).get("executables", []))
    return found


def fake_clients(base: Path) -> Path:
    """A directory of commands named like every client; each prints one line and succeeds whatever it is given."""
    directory = base / "fake-clients"
    directory.mkdir()
    for name in sorted(hermetic_env.CLIENT_COMMANDS):
        script = directory / name
        script.write_text("#!/bin/sh\necho fake-client\nexit 0\n", encoding="utf-8")
        script.chmod(0o755)
    return directory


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

    def test_client_commands_cover_every_driver(self) -> None:
        self.assertLessEqual(drivers_executables(), set(hermetic_env.CLIENT_COMMANDS),
                             "a driver detects a command that the isolation does not hide; add it to hermetic_env.CLIENT_COMMANDS")

    def test_this_process_cannot_find_a_client_command(self) -> None:
        for name in hermetic_env.CLIENT_COMMANDS:
            self.assertIsNone(shutil.which(name), name)
            self.assertNotIn(f"AGENTHELM_{name.upper().replace('-', '_')}", os.environ)
        for name in ("python3", "sh"):
            self.assertIsNotNone(shutil.which(name), name)

    def test_without_clients_keeps_the_other_tools_of_the_same_directory(self) -> None:
        mixed, plain = self.base / "mixed", self.base / "plain"
        mixed.mkdir()
        plain.mkdir()
        for name in ("gemini", "claude", "tool", "other-tool"):
            (mixed / name).write_text("#!/bin/sh\necho " + name + "\n", encoding="utf-8")
            (mixed / name).chmod(0o755)
        (mixed / "linked-tool").symlink_to(mixed / "tool")
        (plain / "codex-fan").write_text("#!/bin/sh\n", encoding="utf-8")
        original = os.pathsep.join([str(mixed), str(plain), str(self.base / "missing")])
        cleaned = hermetic_env.without_clients(original, self.base / "shadow")
        entries = cleaned.split(os.pathsep)
        self.assertEqual(entries[1:], [str(plain), str(self.base / "missing")], "directories without a client are untouched")
        self.assertNotEqual(entries[0], str(mixed))
        for name in ("gemini", "claude"):
            self.assertIsNone(shutil.which(name, path=cleaned))
            self.assertIsNotNone(shutil.which(name, path=original))
        for name in ("tool", "other-tool", "linked-tool"):
            self.assertEqual(subprocess.run([name], env={"PATH": cleaned}, capture_output=True, text=True).stdout.strip(),
                             "tool" if name == "linked-tool" else name)
        self.assertEqual(hermetic_env.without_clients("", self.base / "shadow"), "")

    def test_clients_on_the_parent_path_do_not_reach_the_process(self) -> None:
        env = dict(self.env)
        env.update(PATH=os.pathsep.join([str(fake_clients(self.base)), env["PATH"]]), AGENTHELM_GEMINI="/nonexistent/gemini")
        run = subprocess.run([sys.executable, "-c", PATH_PROBE, str(HERE)], env=env, capture_output=True, text=True, check=True)
        seen = json.loads(run.stdout)
        self.assertEqual(seen["clients"], dict.fromkeys(hermetic_env.CLIENT_COMMANDS))
        self.assertEqual(seen["tools"], {"python3": True, "git": True, "sh": True})

    def test_a_client_sensitive_agent_pack_test_passes_with_every_client_on_the_parent_path(self) -> None:
        """Reproduction of the Mac acceptance failure: the suite, started from a PATH whose first directory holds every
        client command, still expects the clients of a bare machine."""
        env = dict(self.env)
        env.update(PATH=os.pathsep.join([str(fake_clients(self.base)), env["PATH"]]))
        command = [sys.executable, "-m", "unittest", "discover", "-s", "plugins/agent-pack/tests"]
        for keyword in CLIENT_SENSITIVE:
            with self.subTest(keyword=keyword):
                run = subprocess.run([*command, "-k", keyword], cwd=ROOT, env=env, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr[-3000:])
                self.assertNotIn("NO TESTS RAN", run.stderr)
                self.assertNotIn("skipped", run.stderr)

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
