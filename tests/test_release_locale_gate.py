"""The release metadata gate requires the four English runtime catalogs (#24, item 8)."""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("release_meta", ROOT / "scripts/release_meta.py")
release_meta = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release_meta)


class LocaleGateTests(unittest.TestCase):
    def copy_catalogs(self, root: Path) -> None:
        for relative in release_meta.LOCALE_CATALOGS:
            (root / relative).parent.mkdir(parents=True)
            shutil.copy(ROOT / relative, root / relative)
            plugin = Path("plugins") / relative.split("/")[1] / "plugin.json"
            (root / plugin).write_text("{}", encoding="utf-8")

    def problems(self, root: Path) -> list[str]:
        with mock.patch.object(release_meta, "ROOT", root):
            return release_meta.locale_problems()

    def test_the_real_tree_passes_and_the_gate_runs_in_the_consistency_check(self) -> None:
        self.assertEqual(release_meta.locale_problems(), [])
        self.assertEqual(len(release_meta.LOCALE_CATALOGS), 4)
        with mock.patch.object(release_meta, "locale_problems", return_value=["locale probe"]):
            self.assertIn("locale probe", release_meta.consistency_problems(release_meta.load_plugins(), check_latest=False))

    def test_a_missing_catalog_fails_the_gate(self) -> None:
        for relative in release_meta.LOCALE_CATALOGS:
            with self.subTest(relative), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                self.copy_catalogs(root)
                self.assertEqual(self.problems(root), [])
                (root / relative).unlink()
                self.assertEqual(self.problems(root), [f"{relative}: missing or not valid JSON"])

    def test_a_tree_without_the_plugins_has_nothing_to_ship(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(self.problems(Path(temporary)), [])

    def test_an_empty_or_malformed_catalog_fails_the_gate(self) -> None:
        relative = release_meta.LOCALE_CATALOGS[0]
        for text, expected in (("{}", "must be a non-empty JSON object"), ("[]", "must be a non-empty JSON object"),
                               ("{not json", "missing or not valid JSON")):
            with self.subTest(text), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                self.copy_catalogs(root)
                (root / relative).write_text(text, encoding="utf-8")
                self.assertEqual(self.problems(root), [f"{relative}: {expected}"])


if __name__ == "__main__":
    unittest.main()
