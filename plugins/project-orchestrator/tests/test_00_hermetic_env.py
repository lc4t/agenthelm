"""Run this suite in a throw-away home with a minimal git configuration (#28); see tests/hermetic_env.py."""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

HELPER = next((parent / "tests" / "hermetic_env.py" for parent in Path(__file__).resolve().parents if (parent / "tests" / "hermetic_env.py").is_file()), None)
if HELPER is not None and "hermetic_env" not in sys.modules:  # a copy outside the repository has no helper and keeps the caller's environment
    spec = importlib.util.spec_from_file_location("hermetic_env", HELPER)
    module = importlib.util.module_from_spec(spec)
    sys.modules["hermetic_env"] = module
    spec.loader.exec_module(module)


@unittest.skipIf(HELPER is None, "tests/hermetic_env.py is not next to this suite")
class HermeticEnvironmentTests(unittest.TestCase):
    def test_home_and_git_configuration_are_not_the_machines(self) -> None:
        # A module may swap HOME for a directory of its own (some do); it must never be the machine's real one.
        home = Path(os.environ["HOME"])
        self.assertNotEqual(str(home), sys.modules["hermetic_env"].ORIGINAL["HOME"])
        self.assertFalse((home / ".config" / "agenthelm").exists())
        self.assertFalse((home / ".local" / "share" / "agenthelm").exists())
        for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            self.assertNotIn(name, os.environ)
        configuration = Path(os.environ["GIT_CONFIG_GLOBAL"])
        self.assertIn("defaultBranch = master", configuration.read_text(encoding="utf-8"))
        self.assertEqual(os.environ["GIT_CONFIG_SYSTEM"], str(configuration.with_name("gitconfig-system")))


if __name__ == "__main__":
    unittest.main()
