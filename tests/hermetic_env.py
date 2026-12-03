"""Keep the test process away from the developer's real home directory and git configuration (#28).

Importing this module (or calling :func:`isolate`) moves the whole process, and so every child process the tests
start, into a throw-away home:

* ``HOME`` points at an empty temporary directory; ``~/.config/agenthelm``, ``~/.local/share/agenthelm``,
  ``~/.agents``, ``~/.claude`` and ``~/.codex`` therefore start out absent, whatever the machine has.
* ``XDG_CONFIG_HOME``, ``XDG_DATA_HOME``, ``XDG_CACHE_HOME`` and ``XDG_STATE_HOME`` are removed. Their defaults are
  derived from the temporary ``HOME``, which keeps every test that points ``HOME`` at its own directory working,
  and a machine that exports them cannot leak its real directories in.
* ``CLAUDE_CONFIG_DIR``, ``CODEX_HOME`` and ``AGENTHELM_SOP_HOME`` (other redirections of user-level state) are removed.
* ``GIT_CONFIG_GLOBAL`` names a minimal file (``init.defaultBranch=master``, a placeholder identity, no signing) and
  ``GIT_CONFIG_SYSTEM`` names an empty one, so git ignores ``~/.gitconfig`` and ``/etc/gitconfig``. The repository's
  own ``.git/config`` is untouched, so reading tags and refs of the checkout works as before.
* ``PATH`` loses the client commands (:data:`CLIENT_COMMANDS`): a directory on ``PATH`` that holds one of them is
  replaced by a directory of symbolic links to everything else in it, so ``python3``, ``git``, ``node`` and the other
  tools stay where they were while ``shutil.which("gemini")`` finds nothing. Without this, a test that expects "no
  such client" fails on a machine that has installed one. The ``AGENTHELM_<CLIENT>`` overrides are removed too.
  A test that needs a client command provides its own stub directory in the ``PATH`` it passes to the code under
  test, as the stub-client fixtures already do; a child process started with an explicit ``env`` never saw this ``PATH``.

The directory is removed when the process exits. The five test suites each carry a ``test_00_hermetic_env.py`` that
imports this module first: unittest discovery imports modules in name order, so the isolation is in place before any
other test module is imported. Tests that really need the machine's environment must say so and save the original
values from :data:`ORIGINAL` before the isolation, instead of reading ``os.environ``.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

MARKER = "AGENTHELM_TEST_HOME"
REDIRECTS = (
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "AGENTHELM_SOP_HOME",
)
GIT_CONFIG = (
    "[init]\n\tdefaultBranch = master\n"
    "[user]\n\tname = Test User\n\temail = test@example.invalid\n"
    "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n"
)
# Every client command the drivers detect (``detect.executables`` of plugins/agent-pack/runtime/drivers/*.json), plus
# the Cursor command names the tests treat as clients; tests/test_00_hermetic_env.py checks the drivers are covered.
CLIENT_COMMANDS = ("claude", "codex", "gemini", "agy", "cursor-agent", "cursor")
CLIENT_OVERRIDES = tuple(f"AGENTHELM_{name.upper().replace('-', '_')}" for name in CLIENT_COMMANDS)
ORIGINAL = {name: os.environ.get(name) for name in ("HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "PATH", *REDIRECTS, *CLIENT_OVERRIDES)}


def without_clients(path: str, workdir: Path, commands: tuple[str, ...] = CLIENT_COMMANDS) -> str:
    """``path`` with the ``commands`` hidden: an entry that holds none of them is kept as it is, one that does becomes a
    directory under ``workdir`` of links to its other entries (links, not copies, so the tools still run from where they are)."""
    kept: list[str] = []
    for index, entry in enumerate(path.split(os.pathsep) if path else []):
        directory = Path(entry) if entry else Path(".")
        try:
            names = os.listdir(directory)
        except OSError:
            kept.append(entry)
            continue
        if not any(name in commands for name in names):
            kept.append(entry)
            continue
        shadow = workdir / f"path-{index}"
        shadow.mkdir(parents=True, exist_ok=True)
        for name in names:
            if name not in commands:
                (shadow / name).symlink_to((directory / name).absolute())
        kept.append(str(shadow))
    return os.pathsep.join(kept)


def isolate() -> Path:
    """Isolate ``os.environ`` (idempotent) and return the temporary home."""
    current = os.environ.get(MARKER)
    if current and os.environ.get("HOME") == current and Path(current).is_dir():
        return Path(current)
    root = Path(tempfile.mkdtemp(prefix="agenthelm-test-")).resolve()
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    home = root / "home"
    home.mkdir()
    (root / "gitconfig").write_text(GIT_CONFIG, encoding="utf-8")
    (root / "gitconfig-system").write_text("", encoding="utf-8")
    for name in (*REDIRECTS, *CLIENT_OVERRIDES):
        os.environ.pop(name, None)
    if os.environ.get("PATH"):
        os.environ["PATH"] = without_clients(os.environ["PATH"], root / "path")
    os.environ["HOME"] = str(home)
    os.environ[MARKER] = str(home)
    os.environ["GIT_CONFIG_GLOBAL"] = str(root / "gitconfig")
    os.environ["GIT_CONFIG_SYSTEM"] = str(root / "gitconfig-system")
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    return home


HOME = isolate()
