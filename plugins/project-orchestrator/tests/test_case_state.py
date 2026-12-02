"""#65 S3：health 的 Case 状态位置检查（work.case.state.authority）。

只读：不写任何项目文件；未声明 authority 的项目 health 输出不变。名称与路径都是虚构的通用示例。
"""
from __future__ import annotations

import os

os.environ["AGENTHELM_LANG"] = "zh"  # these tests assert the Chinese messages; tests/test_i18n*.py cover English

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_project_real import AGENTHELM, RealProjectCase, tree_digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import private_paths  # noqa: E402

HAS_GIT = shutil.which("git") is not None
STATE = "case-state:"


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


class CaseStateCase(RealProjectCase):
    def project(self, authority: object = ..., *, name: str = "sample", **state: object) -> Path:
        root = self.make_project(name, "research")

        def change(profile: dict) -> None:
            work = profile.setdefault("work", {})
            work["mode"] = "case-workspace"
            work.setdefault("case", {"root": "cases"})
            body = dict(state)
            if authority is not ...:
                body["authority"] = authority
            if body:
                work["case"]["state"] = body
        self.edit_profile(root, change)
        return root

    def health(self, root: Path, *args: str) -> dict:
        code, payload = self.run_json(root, "health", "--offline", *args)
        self.assertEqual(code, 0, payload)
        return payload["data"]

    def state_ids(self, data: dict) -> set[str]:
        return {f["id"] for f in data["findings"] if f["id"].startswith(STATE)}

    def init_git(self, root: Path, ignore: str = "") -> None:
        git(root, "init", "-q")
        if ignore:
            (root / ".gitignore").write_text(ignore, encoding="utf-8")


@unittest.skipUnless(HAS_GIT, "git is required")
class AcceptanceTests(CaseStateCase):
    def test_sqlite_authority_in_an_ignored_directory_is_reported(self) -> None:
        root = self.project("state/cases.sqlite")
        (root / "state").mkdir()
        (root / "state/cases.sqlite").write_bytes(b"SQLite format 3\x00" + b"\0" * 64)
        self.init_git(root, "state/\n")
        data = self.health(root)
        self.assertEqual(self.state_ids(data), {"case-state:ignored", "case-state:binary"})
        found = next(f for f in data["findings"] if f["id"] == "case-state:ignored")
        self.assertEqual((found["level"], found["area"]), ("suggest", "Case 状态"))
        self.assertIn("state/cases.sqlite", found["title"])

    def test_text_authority_declared_in_the_profile_is_not_reported(self) -> None:
        root = self.project("ledger/")
        (root / "ledger").mkdir()
        (root / "ledger/machine-a.jsonl").write_text('{"id": "CASE-1"}\n', encoding="utf-8")
        self.init_git(root, "state/\n")
        git(root, "add", "ledger")
        data = self.health(root)
        self.assertEqual(self.state_ids(data), set())
        self.assertTrue(any("Case 状态权威 ledger" in line for line in data["ok"]), data["ok"])

    def test_untracked_new_file_is_not_reported(self) -> None:
        root = self.project("ledger/machine-a.jsonl")
        (root / "ledger").mkdir()
        (root / "ledger/machine-a.jsonl").write_text("{}\n", encoding="utf-8")
        self.init_git(root)
        self.assertEqual(self.state_ids(self.health(root)), set())

    def test_force_added_ignored_authority_is_not_reported(self) -> None:
        root = self.project("state/cases.jsonl")
        (root / "state").mkdir()
        (root / "state/cases.jsonl").write_text("{}\n", encoding="utf-8")
        self.init_git(root, "state/\n")
        git(root, "add", "-f", "state/cases.jsonl")
        self.assertEqual(self.state_ids(self.health(root)), set())

    def test_the_ignored_finding_can_be_skipped(self) -> None:
        root = self.project("state/cases.jsonl")
        (root / "state").mkdir()
        (root / "state/cases.jsonl").write_text("{}\n", encoding="utf-8")
        self.init_git(root, "state/\n")
        found = next(f for f in self.health(root)["findings"] if f["id"] == "case-state:ignored")
        self.assertEqual(found["decision"]["id"], "case-state:ignored")
        code, applied = self.fix_skip(root, "case-state:ignored")
        self.assertEqual((code, applied["data"]["applied"]), (0, True))
        self.assertEqual(self.state_ids(self.health(root)), set())

    def fix_skip(self, root: Path, identifier: str) -> tuple[int, dict]:
        result = subprocess.run([sys.executable, str(AGENTHELM), "fix", "--project", str(root), "--offline",
                                 "--output", "json", "--skip", identifier, "--reason", "同步盘同步", "--apply"],
                                input="", capture_output=True, text=True, check=False, env=self.env, timeout=120)
        return result.returncode, json.loads(result.stdout)

    def test_no_git_repository_is_not_reported(self) -> None:
        root = self.project("state/cases.jsonl")
        (root / "state").mkdir()
        (root / "state/cases.jsonl").write_text("{}\n", encoding="utf-8")
        (root / ".gitignore").write_text("state/\n", encoding="utf-8")
        self.assertEqual(self.state_ids(self.health(root)), set())

    def test_git_timeout_is_not_reported(self) -> None:
        root = self.project("state/cases.jsonl")
        (root / "state").mkdir()
        (root / "state/cases.jsonl").write_text("{}\n", encoding="utf-8")
        self.init_git(root, "state/\n")
        with mock.patch.object(private_paths.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 10)):
            self.assertEqual(private_paths.git_path_state(root, "state/cases.jsonl")["ignored"], None)
        with mock.patch.object(private_paths.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertEqual(private_paths.git_path_state(root, "state/cases.jsonl")["ignored"], None)


class PathTests(CaseStateCase):
    def test_outside_paths_are_reported(self) -> None:
        for authority in ("/srv/shared/cases.jsonl", "../elsewhere/cases.jsonl", "~/cases.jsonl"):
            with self.subTest(authority=authority):
                root = self.project(authority, name="outside")
                self.assertEqual(self.state_ids(self.health(root)), {"case-state:outside"})
                shutil.rmtree(root)

    def test_absolute_path_back_into_the_project_is_not_reported(self) -> None:
        root = self.project("x", name="inside")
        (root / "ledger").mkdir()
        (root / "ledger/a.jsonl").write_text("{}\n", encoding="utf-8")
        self.edit_profile(root, lambda p: p["work"]["case"]["state"].update(authority=str(root / "ledger/a.jsonl")))
        data = self.health(root)
        self.assertEqual(self.state_ids(data), set())
        self.assertTrue(any("改写为相对路径 ledger/a.jsonl" in line for line in data["ok"]), data["ok"])

    def test_symlink_pointing_outside_is_reported_and_inside_is_not(self) -> None:
        root = self.project("link/cases.jsonl")
        outside = self.base / "shared"
        outside.mkdir()
        (outside / "cases.jsonl").write_text("{}\n", encoding="utf-8")
        (root / "link").symlink_to(outside, target_is_directory=True)
        data = self.health(root)
        self.assertEqual(self.state_ids(data), {"case-state:symlink-outside"})
        self.assertIn("link →", next(f for f in data["findings"] if f["id"].endswith("symlink-outside"))["title"])
        (root / "link").unlink()
        (root / "real").mkdir()
        (root / "real/cases.jsonl").write_text("{}\n", encoding="utf-8")
        (root / "link").symlink_to(root / "real", target_is_directory=True)
        self.assertEqual(self.state_ids(self.health(root)), set())

    def test_project_reached_through_a_symlinked_parent_is_not_reported(self) -> None:
        """macOS 的 /var → /private/var：项目根的祖先是符号链接，权威正常时不报。"""
        root = self.project("ledger/cases.jsonl")
        (root / "ledger").mkdir()
        (root / "ledger/cases.jsonl").write_text("{}\n", encoding="utf-8")
        alias = self.base / "alias"
        alias.symlink_to(root.parent, target_is_directory=True)
        via = alias / root.name
        self.assertIsNone(private_paths.symlink_escape(via, "ledger/cases.jsonl"))
        data = self.health(via)
        self.assertEqual(self.state_ids(data), set())

    def test_missing_path_is_info_and_icloud_placeholder_is_named(self) -> None:
        root = self.project("ledger/cases.jsonl")
        data = self.health(root)
        found = next(f for f in data["findings"] if f["id"] == "case-state:missing")
        self.assertEqual(found["level"], "info")
        self.assertIn("尚未同步到本机", found["reason"])
        (root / "ledger").mkdir()
        (root / "ledger/.cases.jsonl.icloud").write_text("", encoding="utf-8")
        found = next(f for f in self.health(root)["findings"] if f["id"] == "case-state:missing")
        self.assertIn("iCloud 占位文件", found["reason"])

    def test_private_sqlite_authority_is_judged_by_name_without_reading(self) -> None:
        root = self.project("private/cases.sqlite")
        (root / "private").mkdir(exist_ok=True)
        (root / "private/cases.sqlite").write_bytes(b"not read")
        (root / "private/cases.sqlite").chmod(0)
        try:
            data = self.health(root)
        finally:
            (root / "private/cases.sqlite").chmod(0o600)
        self.assertIn("case-state:binary", self.state_ids(data))
        with mock.patch.object(Path, "open", side_effect=AssertionError("must not read")):
            self.assertTrue(private_paths.is_sqlite(root, "private/cases.sqlite", read_content=False))
            self.assertFalse(private_paths.is_sqlite(root, "private/other.dat", read_content=False))

    def test_sqlite_header_is_detected_without_the_extension(self) -> None:
        root = self.project("state/cases.dat")
        (root / "state").mkdir()
        (root / "state/cases.dat").write_bytes(b"SQLite format 3\x00" + b"\0" * 16)
        self.assertIn("case-state:binary", self.state_ids(self.health(root)))

    def test_index_overlap_is_reported(self) -> None:
        root = self.project("ledger/", index="ledger/cache.sqlite")
        (root / "ledger").mkdir()
        (root / "ledger/a.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertEqual(self.state_ids(self.health(root)), {"case-state:index-overlap"})
        self.edit_profile(root, lambda p: p["work"]["case"]["state"].update(index="/var/cache/elsewhere/cases.sqlite"))
        self.assertEqual(self.state_ids(self.health(root)), set())

    def test_health_writes_nothing(self) -> None:
        root = self.project("state/cases.sqlite")
        (root / "state").mkdir()
        (root / "state/cases.sqlite").write_bytes(b"SQLite format 3\x00")
        before = tree_digest(root)
        self.health(root)
        self.assertEqual(tree_digest(root), before)


class UndeclaredTests(CaseStateCase):
    def test_projects_without_an_authority_get_no_state_output(self) -> None:
        for authority in (..., "", 5, None):
            with self.subTest(authority=authority):
                root = self.project(authority, name="plain" + str(abs(hash(repr(authority))) % 1000))
                data = self.health(root)
                self.assertEqual(self.state_ids(data), set())
                self.assertFalse(any("Case 状态" in line for line in data["ok"]), data["ok"])

    def test_authority_is_ignored_outside_case_workspace_mode(self) -> None:
        root = self.project("/srv/shared/cases.jsonl", name="legacy")
        self.edit_profile(root, lambda p: p["work"].update(mode="legacy"))
        self.assertEqual(self.state_ids(self.health(root)), set())


class EnglishTests(CaseStateCase):
    def test_messages_have_english_text(self) -> None:
        root = self.project("/srv/shared/cases.jsonl", name="english")
        result = subprocess.run([sys.executable, str(AGENTHELM), "project", "--project", str(root), "health",
                                 "--offline", "--output", "json"], input="", capture_output=True, text=True,
                                check=False, env={**self.env, "AGENTHELM_LANG": "en"}, timeout=120)
        found = next(f for f in json.loads(result.stdout)["data"]["findings"] if f["id"] == "case-state:outside")
        self.assertEqual(found["title"], "Case state authority is outside the project: /srv/shared/cases.jsonl")
        self.assertEqual(found["area"], "Case state")


if __name__ == "__main__":
    unittest.main()
