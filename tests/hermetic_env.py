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
ORIGINAL = {name: os.environ.get(name) for name in ("HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", *REDIRECTS)}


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
    for name in REDIRECTS:
        os.environ.pop(name, None)
    os.environ["HOME"] = str(home)
    os.environ[MARKER] = str(home)
    os.environ["GIT_CONFIG_GLOBAL"] = str(root / "gitconfig")
    os.environ["GIT_CONFIG_SYSTEM"] = str(root / "gitconfig-system")
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    return home


HOME = isolate()
