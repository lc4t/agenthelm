"""Exercise internal scratch paths under both spellings of the same temporary root."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


# Reuse the end-to-end assertions, including the released installer and the real stdio fixture.
CASES = (
    "test_native_package.SyncTests.test_preview_then_apply_builds_a_claude_package",
    "test_native_package.SyncTests.test_project_changes_add_and_remove_only_owned_entries",
    "test_native_package.DoctorDriftTests.test_reports_missing_override_native_and_stale",
    "test_native_upgrade.Upgrade.test_anchored_install_and_identical_personal_server",
    "test_native_upgrade.Upgrade.test_released_external_bootstrap_migrates_without_editing_its_source",
    "test_native_upgrade.Upgrade.test_twin_and_modified_external_link_cannot_migrate",
    "test_native_package.LegacyInstallTests.test_unproven_external_link_requires_manual_review",
    "test_native_review.ChangeReview.test_late_new_mcp_conflict_and_content_change",
    "test_native_review.ChangeReview.test_skill_conflict_replaced_or_created_after_reconcile_preview",
    "test_project_store_write.ProjectFileTests.test_symlinked_project_file_is_skipped",
    "test_capability_probe.ProbeTests.test_offline_and_two_pages",
    "test_capability_probe.ProbeTests.test_project_local_binary_duplicate_json_and_symlink_never_launch",
)


def run_cases():
    import test_00_hermetic_env  # noqa: F401  isolate this process before importing any fixture

    if tempfile.gettempdir() != os.environ["TMPDIR"]:
        raise RuntimeError("tempfile fell back to another directory")
    suite = unittest.defaultTestLoader.loadTestsFromNames(CASES)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.skipped or result.testsRun != len(CASES):
        raise SystemExit(1)


class ScratchPaths(unittest.TestCase):
    def test_physical_and_aliased_temp_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve(strict=True)
            physical = root / "scratch"
            physical.mkdir(mode=0o700)
            alias = root / "alias"
            alias.symlink_to(physical, target_is_directory=True)
            self.assertTrue(alias.samefile(physical))
            for path in (physical, alias):
                with self.subTest(spelling=path.name):
                    # tempfile caches its choice. Start a fresh interpreter for each spelling.
                    env = dict(os.environ, TMPDIR=str(path), HOME=str(root))
                    env.pop("TMP", None)
                    env.pop("TEMP", None)
                    proc = subprocess.run(
                        [sys.executable, "-c", "from test_scratch_paths import run_cases; run_cases()"],
                        cwd=Path(__file__).resolve().parent, env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
