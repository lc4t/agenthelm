"""Files that are copied on purpose must stay byte-identical.

The plugins ship separately, so they cannot import each other: each carries its own copy of the language resolver
(``i18n_*.py``) and of the test-isolation fixture (``test_00_hermetic_env.py``). Merging them into one file is not an option;
this test is what keeps the copies from drifting. It compares whole files (the copies have no per-plugin constants).
Same idea as ``test_private_paths_sync.py`` for the private-directory ``.gitignore`` text.

When it fails: edit one copy, then copy that file over the others, for example

    cp plugins/agent-pack/runtime/i18n_agent_pack.py plugins/opinion-manager/runtime/i18n_opinion.py

The first file of each group is the reference in the message; any member may be the one you edited.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INIT_SCRIPTS = "plugins/agents-init/skills/agents-init/scripts"
GROUPS: dict[str, tuple[str, ...]] = {
    "native contract checks": (
        "scripts/native_contracts.py",
        "plugins/agent-pack/runtime/agent_pack_interfaces.py",
    ),
    "i18n runtime": (
        "plugins/agent-pack/runtime/i18n_agent_pack.py",
        "plugins/opinion-manager/runtime/i18n_opinion.py",
        "plugins/project-orchestrator/runtime/i18n_orchestrator.py",
        f"{INIT_SCRIPTS}/i18n_init.py",
    ),
    "test isolation fixture": (
        "plugins/agent-pack/tests/test_00_hermetic_env.py",
        "plugins/opinion-manager/tests/test_00_hermetic_env.py",
        "plugins/project-orchestrator/tests/test_00_hermetic_env.py",
        f"{INIT_SCRIPTS}/test_00_hermetic_env.py",
    ),
}
# Globs that find every copy of a group, so that a new copy cannot be added without being listed above.
DISCOVERY: dict[str, tuple[str, ...]] = {
    "native contract checks": ("scripts/native_contracts.py", "plugins/*/runtime/agent_pack_interfaces.py"),
    "i18n runtime": ("plugins/*/runtime/i18n_*.py", f"{INIT_SCRIPTS}/i18n_*.py"),
    "test isolation fixture": ("plugins/*/tests/test_00_hermetic_env.py", f"{INIT_SCRIPTS}/test_00_hermetic_env.py"),
}


def problems(root: Path, groups: dict[str, tuple[str, ...]] = GROUPS) -> list[str]:
    """One message per copy that is missing or differs from the first file of its group."""
    found: list[str] = []
    for name, members in groups.items():
        reference = root / members[0]
        if not reference.is_file():
            found.append(f"{name}: reference copy {members[0]} is missing")
            continue
        wanted = reference.read_bytes()
        for member in members[1:]:
            path = root / member
            if not path.is_file():
                found.append(f"{name}: copy {member} is missing; restore it with: cp {members[0]} {member}")
            elif path.read_bytes() != wanted:
                found.append(f"{name}: {member} differs from {members[0]}; "
                             f"make them identical (cp <the file you edited> <the other copies>)")
    return found


def undeclared(root: Path) -> list[str]:
    """Copies that exist on disk but are not listed in GROUPS."""
    extra: list[str] = []
    for name, patterns in DISCOVERY.items():
        listed = set(GROUPS[name])
        on_disk = {path.relative_to(root).as_posix() for pattern in patterns for path in root.glob(pattern)}
        extra += [f"{name}: {item} exists but is not listed in GROUPS of tests/test_duplicated_files_sync.py"
                  for item in sorted(on_disk - listed)]
    return extra


class CopiesAreIdentical(unittest.TestCase):
    def test_every_copy_matches_its_group_reference(self) -> None:
        self.assertEqual(problems(ROOT), [])

    def test_no_copy_is_missing_from_the_list(self) -> None:
        self.assertEqual(undeclared(ROOT), [])
        for name, members in GROUPS.items():
            self.assertGreaterEqual(len(members), 2, name)
            self.assertTrue(all((ROOT / member).is_file() for member in members), name)


class TheCheckCatchesDrift(unittest.TestCase):
    """The comparison itself, run on throw-away copies so that a regression in it cannot hide behind a green tree."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for members in GROUPS.values():
            for member in members:
                target = self.root / member
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / member, target)

    def test_untouched_copies_pass(self) -> None:
        self.assertEqual(problems(self.root), [])
        self.assertEqual(undeclared(self.root), [])

    def test_one_changed_byte_in_any_copy_fails_and_names_both_files(self) -> None:
        for name, members in GROUPS.items():
            for member in members:
                path = self.root / member
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                try:
                    messages = problems(self.root)
                finally:
                    path.write_bytes(original)
                self.assertEqual(len(messages), len(members) - 1 if member == members[0] else 1, (name, member, messages))
                self.assertTrue(all(name in text and (member in text) for text in messages), (name, member, messages))
                self.assertTrue(all("cp " in text for text in messages), messages)
        self.assertEqual(problems(self.root), [])

    def test_a_missing_copy_fails(self) -> None:
        victim = GROUPS["i18n runtime"][2]
        (self.root / victim).unlink()
        self.assertEqual(len(problems(self.root)), 1)
        self.assertIn(victim, problems(self.root)[0])
        (self.root / GROUPS["i18n runtime"][0]).unlink()
        self.assertIn("reference copy", problems(self.root)[0])

    def test_an_unlisted_extra_copy_fails(self) -> None:
        extra = self.root / "plugins/opinion-manager/runtime/i18n_extra.py"
        shutil.copyfile(ROOT / GROUPS["i18n runtime"][0], extra)
        self.assertEqual(len(undeclared(self.root)), 1)
        self.assertIn("i18n_extra.py", undeclared(self.root)[0])


if __name__ == "__main__":
    unittest.main()
