"""Offline cross-version check. Run directly in a checkout with the local v6.17.0 tag."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_assets import case_record, write

CURRENT = Path(__file__).resolve().parents[1] / "runtime"


class Downgrade(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(tmp).resolve()
        self.root = self.base / "project"
        self.old = self.base / "old"
        self.profile = write(self.root / ".agents/moe.sakanano.agent-pack/project.json", "{}")
        case_record(self.root, "Public", "Visible", files={"docs/visible.md": "# Visible"})
        case_record(self.root, "Hidden", "Hidden", sensitivity="private",
                    files={"docs/Canary_v1.md": "# Canary", "docs/Canary_v2.md": "# Canary"})
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = {"PATH": "", "HOME": str(self.home), "AGENTHELM_LANG": "zh", "NO_COLOR": "1",
                    "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(self.base)}
        for name in ("assets.py", "wf.py", "i18n_orchestrator.py", "locale/en.json"):
            path = "v6.17.0:plugins/project-orchestrator/runtime/" + name
            content = subprocess.check_output(["git", "show", path], cwd=CURRENT, env={**self.env,
                "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_NO_LAZY_FETCH": "1"})
            write(self.old / name, content)
        self.legacy = self.home / ".cache/agenthelm/assets" / hashlib.sha256(str(self.root).encode()).hexdigest()[:16]

    def call(self, runtime, script, *args, code=0):
        proc = subprocess.run([sys.executable, runtime / (script + ".py"), "--project", self.root, *args],
                              cwd=self.base, env=self.env, text=True, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, code, (script, args, proc.stdout, proc.stderr))
        return json.loads(proc.stdout) if "--output=json" in args else proc.stdout

    def tree(self, folder):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in folder.rglob("*")}

    def test_current_results_not_consumed_by_old_wf_before_or_after_tightening(self):
        self.call(CURRENT, "assets", "rebuild", "--index-private")
        self.call(CURRENT, "wf", "Canary")
        self.assertIn("Canary", self.call(CURRENT, "project_cli", "p", "1"))
        self.call(CURRENT, "project_cli", "graph", "view")
        before = self.tree(self.home)
        for action in ("p", "v"):
            self.assertNotIn("Canary", self.call(self.old, "wf", action, "1", code=1))
        self.assertEqual(self.call(self.old, "assets", "find", "Canary", "--no-refresh", "--output=json",
                                   code=2)["code"], "index-missing")
        self.assertEqual(before, self.tree(self.home))
        write(self.profile, '{"privacy":{"forbidden_default_reads":["cases/Hidden"]}}')
        before = self.tree(self.home)
        self.assertEqual(self.call(CURRENT, "project_cli", "--output=json")["data"]["index"]["status"], "stale")
        self.assertEqual(before, self.tree(self.home))
        for action in ("p", "v"):
            self.assertNotIn("Canary", self.call(self.old, "wf", action, "1", code=1))
            self.assertNotIn("Canary", self.call(CURRENT, "wf", action, "1", code=1))
        self.assertFalse(self.legacy.exists())
        self.assertEqual(self.call(self.old, "assets", "find", "Canary", "--no-refresh", "--output=json",
                                   code=2)["code"], "index-missing")
        self.assertEqual(before, self.tree(self.home))

    def test_unprefixed_v3_residue_exposes_numbers_and_hashes_until_retired(self):
        def old_hash_count():
            # The old rebuild reads its hash cache separately from the normal schema check.
            probe = ("import assets, pathlib, sys\n"
                     "rows = assets._previous_hashes(pathlib.Path(sys.argv[1]))\n"
                     "print(sum('Canary' in name for name in rows))")
            return int(subprocess.check_output([sys.executable, "-c", probe, self.legacy / "assets.sqlite3"],
                                               env=self.env, cwd=self.old, timeout=20))

        built = self.call(CURRENT, "assets", "rebuild", "--index-private", "--output=json")
        self.call(CURRENT, "wf", "Canary")
        self.call(CURRENT, "project_cli", "graph", "view")
        self.assertEqual(old_hash_count(), 0)
        self.assertFalse(self.legacy.exists())
        # Recreate a development snapshot's unprefixed directory in this temporary HOME.
        Path(built["state_dir"]).rename(self.legacy)
        write(self.profile, '{"privacy":{"forbidden_default_reads":["cases/Hidden"]}}')
        before = self.tree(self.home)
        self.assertEqual(self.call(self.old, "assets", "find", "Canary", "--no-refresh", "--output=json",
                                   code=2)["code"], "index-incompatible")
        self.assertEqual(old_hash_count(), 2)
        for action in ("p", "v"):
            self.assertIn("Canary", self.call(self.old, "wf", action, "1"))
        self.assertNotIn("Canary", self.call(CURRENT, "wf", "p", "1", code=1))
        self.assertEqual(before, self.tree(self.home))
        result = self.call(CURRENT, "assets", "rebuild", "--exclude-private", "--output=json")
        self.assertEqual(result["legacy_cache"], "retired")
        self.assertEqual(old_hash_count(), 0)
        self.assertFalse((self.legacy / "graph.html").exists())
        for action in ("p", "v", "r"):
            self.assertNotIn("Canary", self.call(self.old, "wf", action, "1", code=1))

    def test_missing_preference_on_restart_never_expands_legacy_v3_scope(self):
        built = self.call(CURRENT, "assets", "rebuild", "--exclude-private", "--output=json")
        Path(built["state_dir"]).rename(self.legacy)
        (self.home / ".local/state/agenthelm/assets" / (self.legacy.name + ".json")).unlink()
        before = self.tree(self.home)
        self.assertEqual(self.call(CURRENT, "assets", "status", "--output=json")["status"], "choice-missing")
        self.assertEqual(self.call(CURRENT, "assets", "find", "Canary", "--output=json",
                                   code=2)["code"], "choice-missing")
        self.assertEqual(before, self.tree(self.home))
        self.call(CURRENT, "assets", "rebuild", "--exclude-private")
        self.assertEqual(self.call(CURRENT, "assets", "find", "Canary", "--output=json")["total"], 0)

    def test_old_first_coexistence_downgrade_rescan_and_return(self):
        project = self.tree(self.root)
        self.call(self.old, "wf", "Canary")
        self.assertIn("Canary", self.call(self.old, "wf", "p", "1"))
        legacy = self.tree(self.legacy)
        self.assertNotIn("Canary", self.call(CURRENT, "wf", "p", "1", code=1))
        self.call(CURRENT, "project_cli", "graph", "build", "--exclude-private")
        self.call(CURRENT, "project_cli", "--output=json")
        self.call(CURRENT, "project_cli", "find", "visible")
        self.assertEqual(self.tree(self.legacy), legacy)
        self.assertIn("visible", self.call(CURRENT, "wf", "p", "1"))
        self.assertIn("Canary", self.call(self.old, "wf", "p", "1"))
        applied = self.call(CURRENT, "project_cli", "graph", "build", "--exclude-private", "--apply", "--output=json")
        self.assertEqual(applied["data"]["legacy_cache"], "retired")
        self.assertNotIn("Canary", self.call(self.old, "wf", "p", "1", code=1))
        self.assertEqual(self.call(self.old, "assets", "find", "Canary", "--no-refresh", "--output=json",
                                   code=2)["code"], "index-missing")
        self.call(CURRENT, "wf", "visible")
        # An old executable with independent filesystem access can rebuild from source.
        self.assertEqual(self.call(self.old, "assets", "find", "Canary", "--output=json")["total"], 1)
        self.call(self.old, "wf", "Canary")
        self.assertIn("Canary", self.call(self.old, "wf", "p", "1"))
        self.assertIn("visible", self.call(CURRENT, "project_cli", "p", "1"))
        self.assertEqual(self.call(CURRENT, "assets", "status", "--output=json")["private_mode"], "exclude")
        self.assertEqual(self.call(CURRENT, "assets", "find", "Canary", "--no-refresh", "--output=json")["total"], 0)
        self.assertEqual(self.call(CURRENT, "assets", "find", "Canary", "--output=json")["total"], 0)
        self.call(CURRENT, "assets", "rebuild", "--exclude-private")
        self.assertNotIn("Canary", self.call(self.old, "wf", "p", "1", code=1))
        self.assertEqual(project, self.tree(self.root))


if __name__ == "__main__":
    unittest.main()
