"""memory.py check: the size breakdown attached to startup-too-large (#64)."""
from __future__ import annotations

import os

os.environ["AGENTHELM_LANG"] = "zh"  # these tests assert the Chinese messages; tests/test_i18n*.py cover English

import contextlib
import io
import json
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_project_real

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "plugins/project-orchestrator/runtime/memory.py"
sys.path.insert(0, str(SCRIPT.parent))
import memory  # noqa: E402

SHARED = "\n".join(f"这是一行足够长的共享文本内容，编号{index}，用于判定重复" for index in range(5))


class DetailCase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.project = Path(self.directory.name).resolve() / "project"
        (self.project / "docs").mkdir(parents=True)

    def write(self, name: str, content: str | bytes) -> bytes:
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        return data

    def check(self, files: list[str], limit: int, *extra: str, code: int | None = None) -> dict:
        (self.project / "policy.json").write_text(json.dumps({"startup_bundle": {"max_bytes": limit, "files": files}}), encoding="utf-8")
        result = subprocess.run([sys.executable, str(SCRIPT), "check", "--project", str(self.project), "--policy", "policy.json",
                                 "--today", "2026-03-01", *extra], capture_output=True, text=True, check=False)
        if code is not None:
            self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        return json.loads(result.stdout) if "--output" not in extra or "json" in extra else {"text": result.stdout}

    def detail(self, files: list[str], limit: int) -> dict:
        problems = self.check(files, limit, code=1)["problems"]
        self.assertEqual([item["code"] for item in problems], ["startup-too-large"])
        return problems[0]["detail"]


class SectionSplitTests(unittest.TestCase):
    def test_section_bytes_add_up_to_the_file_size(self) -> None:
        samples = {
            "chinese": "# 标题\n\n简介" + "汉" * 100 + "\n\n## 第二节\n\n内容😀é\n",
            "crlf": "# T\r\n\r\n## A\r\nx\r\n## B\r\ny\r\n",
            "invalid-utf8": b"# T\n\xff\xfe\n## B\n\xff\n",
            "no-trailing-newline": "# T\n## A\nlast",
            "front-matter": "---\ntitle: x\n# not a heading\n---\n## A\nbody\n",
            "empty": "",
        }
        for name, sample in samples.items():
            data = sample.encode("utf-8") if isinstance(sample, str) else sample
            with self.subTest(name):
                self.assertEqual(sum(item["bytes"] for item in memory.split_sections(data)), len(data))

    def test_bytes_are_utf8_bytes_not_characters(self) -> None:
        text = "## 汉字\n" + "汉" * 100 + "\n"
        (section,) = memory.split_sections(text.encode("utf-8"))
        self.assertEqual(section["bytes"], len(text.encode("utf-8")))
        self.assertGreater(section["bytes"], len(text))

    def test_headings_inside_fences_and_front_matter_do_not_split(self) -> None:
        text = "## A\n```sh\n# comment\n## fake\n```\n~~~\n## also fake\n~~~\n````\n```\n## inner\n````\n### sub\n## B\nx\n"
        sections = memory.split_sections(text.encode("utf-8"))
        self.assertEqual([item["heading"] for item in sections], ["## A", "## B"])
        self.assertEqual([child["heading"] for child in sections[0]["children"]], ["### sub"])
        unclosed = memory.split_sections(b"## A\n```\n## B\nx\n")
        self.assertEqual([item["heading"] for item in unclosed], ["## A"])
        front = memory.split_sections(b"---\n# nope\n---\n## A\n")
        self.assertEqual([item["heading"] for item in front], ["", "## A"])

    def test_a_file_without_headings_is_one_untitled_section(self) -> None:
        (section,) = memory.split_sections(b"plain text\nmore\n")
        self.assertTrue(section.get("untitled"))
        (section,) = memory.split_sections(b"```\n# only in a fence\n```\n")
        self.assertTrue(section.get("untitled"))

    def test_region_pattern_matches_agents_init(self) -> None:
        sys.path.insert(0, str(ROOT / "plugins/agents-init/skills/agents-init/scripts"))
        import regions  # noqa: E402
        self.assertEqual(memory.REGION_RE.pattern, regions.REGION_RE.pattern)
        self.assertEqual(memory.REGION_RE.flags, regions.REGION_RE.flags)


class BreakdownTests(DetailCase):
    def test_under_budget_output_is_unchanged_and_has_no_detail(self) -> None:
        self.write("AGENTS.md", "# T\n## A\nx\n")
        for limit in (11, 10_000):
            result = self.check(["AGENTS.md"], limit, code=0)
            self.assertEqual(result["problems"], [])
        self.assertNotIn("detail", json.dumps(result))

    def test_budget_boundary_counts_bytes(self) -> None:
        data = self.write("AGENTS.md", "## 汉字\n" + "汉" * 10 + "\n")
        self.assertTrue(self.check(["AGENTS.md"], len(data), code=0)["ok"])
        self.assertEqual(self.detail(["AGENTS.md"], len(data) - 1)["over_bytes"], 1)

    def test_files_sections_and_numbers(self) -> None:
        big = self.write("AGENTS.md", "# T\n\n## 大节\n" + "字" * 400 + "\n\n## 小节\n短\n")
        small = self.write("RULES.md", "## R\n规则\n")
        detail = self.detail(["AGENTS.md", "RULES.md", "gone.md"], 100)
        total = len(big) + len(small)
        self.assertEqual(detail["total_bytes"], total)
        self.assertEqual(detail["over_bytes"], total - 100)
        self.assertEqual(detail["over_percent"], round((total - 100) * 100 / 100, 1))
        self.assertEqual(sum(item["bytes"] for item in detail["files"]), total)
        self.assertEqual([item["path"] for item in detail["files"]][:2], ["AGENTS.md", "RULES.md"])
        self.assertTrue(any(item.get("missing") and item["bytes"] == 0 for item in detail["files"]))
        self.assertTrue(any(item.get("kind") == "index" and item["splittable"] is False for item in detail["files"]))
        self.assertEqual(detail["sections"][0]["heading"], "## 大节")
        self.assertEqual(detail["sections"][0]["line"], 3)
        self.assertEqual(detail["sections"][0]["percent"], round(detail["sections"][0]["bytes"] * 100 / total, 1))
        self.assertLessEqual(len(detail["sections"]), 5)
        self.assertEqual(detail["candidates"], [])
        self.assertFalse(detail["reclaim_covers_over"])

    def test_crlf_and_invalid_utf8_files_do_not_crash(self) -> None:
        self.write("AGENTS.md", "# T\r\n## A\r\n" + "x" * 50 + "\r\n")
        self.write("RULES.md", b"## R\n\xff\xfe\n")
        detail = self.detail(["AGENTS.md", "RULES.md"], 10)
        self.assertEqual(sum(item["bytes"] for item in detail["files"]), detail["total_bytes"])

    def test_untitled_file_has_no_candidate(self) -> None:
        self.write("AGENTS.md", SHARED * 5)
        self.write("docs/x.md", "# X\n" + SHARED + "\n")
        detail = self.detail(["AGENTS.md"], 10)
        self.assertTrue(detail["sections"][0].get("untitled"))
        self.assertEqual(detail["candidates"], [])


class CandidateTests(DetailCase):
    def agents(self, heading: str = "## 子系统 A 细则", extra: str = "") -> None:
        self.write("AGENTS.md", f"# T\n\n{heading}\n\n{SHARED}\n{'填充' * 300}\n{extra}\n## 短节\n短\n")

    def test_text_duplicated_elsewhere_is_a_candidate(self) -> None:
        self.agents()
        self.write("docs/a.md", "# A\n\n" + SHARED + "\n")
        detail = self.detail(["AGENTS.md"], 100)
        (candidate,) = detail["candidates"]
        self.assertEqual((candidate["file"], candidate["heading"], candidate["rule"]), ("AGENTS.md", "## 子系统 A 细则", "duplicated-elsewhere"))
        self.assertEqual(candidate["source"], "docs/a.md")
        self.assertIn("5 行", candidate["evidence"])
        self.assertEqual(candidate["reclaim_bytes"], candidate["bytes"] - memory.POINTER_BYTES)
        self.assertEqual(detail["reclaim_covers_over"], candidate["reclaim_bytes"] >= detail["over_bytes"])
        self.assertEqual(detail["layering_doc"], "plugins/agents-init/references/layering.md")

    def test_two_shared_lines_are_not_enough(self) -> None:
        self.agents()
        self.write("docs/a.md", "\n".join(SHARED.splitlines()[:2]) + "\n")
        self.assertEqual(self.detail(["AGENTS.md"], 100)["candidates"], [])

    def test_private_paths_are_never_read_nor_quoted(self) -> None:
        self.agents()
        profile = self.project / ".agents/moe.sakanano.agent-pack/project.json"
        profile.parent.mkdir(parents=True)
        profile.write_text(json.dumps({"privacy": {"forbidden_default_reads": ["docs/secret"]}}), encoding="utf-8")
        self.write("docs/secret/a.md", "# A\n" + SHARED + "\n")
        output = json.dumps(self.detail(["AGENTS.md"], 100), ensure_ascii=False)
        self.assertEqual(self.detail(["AGENTS.md"], 100)["candidates"], [])
        self.assertNotIn("secret", output)

    def test_a_section_that_mentions_a_private_path_is_not_a_candidate(self) -> None:
        self.agents(extra="凭据说明见 docs/secret/notes.md\n")
        self.write(".agents/moe.sakanano.agent-pack/project.json", json.dumps({"privacy": {"forbidden_default_reads": ["docs/secret"]}}))
        self.write("docs/a.md", SHARED + "\n")
        detail = self.detail(["AGENTS.md"], 100)
        self.assertEqual(detail["candidates"], [])

    def test_protected_headings_managed_regions_and_small_sections_are_skipped(self) -> None:
        for heading in ("## 隐私约定", "## Session entry", "## Project Profile"):
            with self.subTest(heading):
                self.agents(heading)
                self.write("docs/a.md", SHARED + "\n")
                self.assertEqual(self.detail(["AGENTS.md"], 100)["candidates"], [])
        region = f"<!-- agenthelm:region demo sha=0123456789ab -->\n## 区块内\n{SHARED}\n{'填充' * 300}\n<!-- /agenthelm:region demo -->\n"
        self.write("AGENTS.md", "# T\n\n" + region)
        self.assertEqual(self.detail(["AGENTS.md"], 100)["candidates"], [])
        self.write("AGENTS.md", f"# T\n\n## 小\n\n{SHARED}\n")
        self.assertEqual(self.detail(["AGENTS.md"], 100)["candidates"], [])

    def test_the_scan_stops_at_its_limit_and_says_so(self) -> None:
        self.agents()
        for index in range(4):
            self.write(f"docs/n{index}.md", f"# N\n{index}\n")
        original = memory.SCAN_FILES
        memory.SCAN_FILES = 2
        try:
            detail = memory.build_detail(self.project, [{"path": "AGENTS.md", "bytes": (self.project / "AGENTS.md").stat().st_size, "missing": False}],
                                         0, 5000, 100)
        finally:
            memory.SCAN_FILES = original
        self.assertTrue(detail["scan_truncated"])
        self.assertEqual(detail["scan_stopped_by"], "files")


class ScanTruncationTests(DetailCase):
    """Each limit of the candidate scan, alone: the detail names it and both the text output and the JSON say the scan was cut short."""

    NOTE = "候选扫描因体积或时间上限被截断，可迁出候选可能不全"

    def setUp(self) -> None:
        super().setUp()
        self.write("AGENTS.md", f"# T\n\n## 子系统 A 细则\n\n{SHARED}\n{'填充' * 300}\n")
        (self.project / "policy.json").write_text(json.dumps({"startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]}}), encoding="utf-8")

    def run_check(self, *extra: str, **limits: float) -> str:
        saved = {name: getattr(memory, name) for name in limits}
        for name, value in limits.items():
            setattr(memory, name, value)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = memory.main(["check", "--project", str(self.project), "--policy", "policy.json", "--today", "2026-03-01", *extra])
        finally:
            for name, value in saved.items():
                setattr(memory, name, value)
        self.assertEqual(code, 1)
        return out.getvalue()

    def assert_truncated(self, stopped_by: str, reason: str, **limits: float) -> None:
        detail = json.loads(self.run_check(**limits))["problems"][0]["detail"]
        self.assertEqual((detail["scan_truncated"], detail["scan_stopped_by"]), (True, stopped_by))
        text = self.run_check("--output", "text", **limits)
        self.assertIn(f"{self.NOTE}（{reason}）", text)
        self.assertEqual(text.count(self.NOTE), 1)

    def test_too_many_files(self) -> None:
        for index in range(4):
            self.write(f"docs/n{index}.md", f"# N\n{index}\n")
        self.assert_truncated("files", "已达 3 个文件的上限", SCAN_FILES=3)

    def test_a_file_over_the_size_limit(self) -> None:
        self.write("docs/small.md", "# S\n1\n")
        self.write("docs/large.md", "# L\n" + "x" * 300 + "\n")
        self.assert_truncated("file-bytes", "有文件超过 0 KiB 而被跳过", SCAN_FILE_BYTES=200)

    def test_a_file_over_the_default_size_limit_in_a_real_run(self) -> None:
        self.write("docs/large.md", "# L\n" + ("x" * 99 + "\n") * 2700)
        self.assertGreater((self.project / "docs/large.md").stat().st_size, 256 * 1024)
        text = self.check(["AGENTS.md"], 100, "--output", "text", code=1)["text"]
        self.assertIn(f"{self.NOTE}（有文件超过 256 KiB 而被跳过）", text)

    def test_time_limit(self) -> None:
        self.write("docs/a.md", "# A\n1\n")
        self.assert_truncated("time", "已达 -1.0 秒的时间上限", SCAN_SECONDS=-1.0)

    def test_a_complete_scan_says_nothing_about_truncation(self) -> None:
        self.write("docs/a.md", "# A\n" + SHARED + "\n")
        detail = json.loads(self.run_check())["problems"][0]["detail"]
        self.assertNotIn("scan_truncated", detail)
        self.assertNotIn("scan_stopped_by", detail)
        self.assertNotIn("候选扫描", self.run_check("--output", "text"))

    def test_a_scan_ended_early_wins_over_a_skipped_large_file(self) -> None:
        self.write("docs/a.md", "# A\n1\n")
        self.write("docs/b.md", "# B\n2\n")
        self.write("docs/c.md", "# C\n" + "x" * 300 + "\n")
        self.assert_truncated("files", "已达 1 个文件的上限", SCAN_FILES=1, SCAN_FILE_BYTES=200)

    def test_english_text_output(self) -> None:
        self.write("docs/large.md", "# L\n" + ("x" * 99 + "\n") * 2700)
        result = subprocess.run([sys.executable, str(SCRIPT), "check", "--project", str(self.project), "--policy", "policy.json",
                                 "--today", "2026-03-01", "--output", "text"], capture_output=True, text=True, check=False,
                                env={**os.environ, "AGENTHELM_LANG": "en"})
        self.assertIn("The candidate scan was cut short by its size or time limits, so the candidates to move out may be incomplete "
                      "(a file larger than 256 KiB was skipped)", result.stdout)


class TextOutputTests(DetailCase):
    def test_text_output_lists_files_sections_and_candidates(self) -> None:
        self.write("AGENTS.md", f"# T\n\n## 子系统 A 细则\n\n{SHARED}\n{'填充' * 300}\n")
        self.write("docs/a.md", SHARED + "\n")
        text = self.check(["AGENTS.md"], 100, "--output", "text", code=1)["text"]
        for expected in ("文件体积", "最大章节", "可迁出候选", "子系统 A 细则", "docs/a.md", "本命令不会修改任何文件"):
            self.assertIn(expected, text)
        self.assertFalse(text.lstrip().startswith("{"))

    def test_json_stays_the_default_and_text_passes_on_a_clean_project(self) -> None:
        self.write("AGENTS.md", "# T\n")
        self.assertTrue(self.check(["AGENTS.md"], 1000, code=0)["ok"])
        text = self.check(["AGENTS.md"], 1000, "--output", "text", code=0)["text"]
        self.assertIn("记忆检查通过", text)

    def test_detail_failure_keeps_the_problem(self) -> None:
        original = memory.build_detail
        memory.build_detail = lambda *args: (_ for _ in ()).throw(OSError("boom"))
        try:
            self.assertEqual(memory.startup_detail(self.project, [], 0, 10, 5), {"error": "无法生成体积分解"})
        finally:
            memory.build_detail = original


class HealthTests(test_project_real.RealProjectCase):
    def test_health_names_the_largest_section(self) -> None:
        root = self.make_project("memhealth", "software")
        self.edit_profile(root, lambda profile: profile.update({"memory": {"provider": "project-orchestrator", "root": "memory", "policy": "policy.json"}}))
        (root / "memory").mkdir(exist_ok=True)
        (root / "policy.json").write_text(json.dumps({"startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]}}), encoding="utf-8")
        (root / "AGENTS.md").write_text("# T\n\n## 最大的章节\n" + "字" * 300 + "\n", encoding="utf-8")
        code, payload = self.run_json(root, "health")
        finding = next(item for item in payload["data"]["findings"] if item["id"] == "memory")
        self.assertIn("最大的章节是 AGENTS.md「## 最大的章节」", finding["reason"])
        label = finding["next"][0]["label"]
        words = shlex.split(label.removeprefix("运行 ").removesuffix(" 查看每个文件与候选"))
        self.assertEqual(words[0], "python3")
        self.assertTrue(Path(words[1]).is_absolute() and Path(words[1]).name == "memory.py" and Path(words[1]).is_file(), label)
        self.assertEqual(words[2:], ["check", "--project", str(root), "--output", "text"])
        (root / "AGENTS.md").write_text("# T\n", encoding="utf-8")
        code, payload = self.run_json(root, "health")
        self.assertNotIn("memory", {item["id"] for item in payload["data"]["findings"]})

    def test_orchestrator_output_is_unchanged(self) -> None:
        root = self.make_project("memorch", "software")
        self.edit_profile(root, lambda profile: profile.update({"memory": {"provider": "project-orchestrator", "root": "memory", "policy": "policy.json"}}))
        (root / "memory").mkdir(exist_ok=True)
        (root / "policy.json").write_text(json.dumps({"startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]}}), encoding="utf-8")
        (root / "AGENTS.md").write_text("# T\n\n## 最大的章节\n" + "字" * 300 + "\n", encoding="utf-8")
        code, payload = self.run_json(root, "health")
        finding = next(item for item in payload["data"]["findings"] if item["id"] == "memory")
        self.assertEqual(finding["title"], "记忆条目有 1 个问题")
        self.assertRegex(finding["reason"], r"^启动层超出预算 \d+ 字节（[\d.]+%），最大的章节是 AGENTS\.md「## 最大的章节」\d+ 字节$")
        self.assertEqual(finding["impact"], "只影响 AI Agent 召回记忆")


class ProjectProviderHealthTests(test_project_real.RealProjectCase):
    """memory.provider is "project": only the startup-layer size is checked, and only when a memory.policy is declared (#64)."""

    def prepare(self, name: str, memory: dict, policy: dict | None) -> Path:
        root = self.make_project(name, "software")
        self.edit_profile(root, lambda profile: profile.update({"memory": memory}))
        if policy is not None:
            (root / "policy.json").write_text(json.dumps(policy), encoding="utf-8")
        (root / "AGENTS.md").write_text("# T\n\n## 最大的章节\n" + "字" * 300 + "\n", encoding="utf-8")
        return root

    def memory_findings(self, root: Path) -> list[dict]:
        code, payload = self.run_json(root, "health")
        return [item for item in payload["data"]["findings"] if item["id"] == "memory"]

    def test_an_over_budget_startup_layer_is_reported(self) -> None:
        root = self.prepare("provproj", {"provider": "project", "policy": "policy.json"},
                            {"startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]}})
        (finding,) = self.memory_findings(root)
        self.assertEqual(finding["title"], "记忆启动层超出预算")
        self.assertRegex(finding["reason"], r"^启动层超出预算 \d+ 字节（[\d.]+%），最大的章节是 AGENTS\.md「## 最大的章节」\d+ 字节$")
        words = shlex.split(finding["next"][0]["label"].removeprefix("运行 ").removesuffix(" 查看每个文件与候选"))
        self.assertEqual(words[0], "python3")
        self.assertTrue(Path(words[1]).is_absolute() and Path(words[1]).name == "memory.py" and Path(words[1]).is_file())
        self.assertEqual(words[2:], ["check", "--project", str(root), "--output", "text"])

    def test_within_budget_there_is_no_memory_item(self) -> None:
        root = self.prepare("provfit", {"provider": "project", "policy": "policy.json"},
                            {"startup_bundle": {"max_bytes": 100000, "files": ["AGENTS.md"]}})
        self.assertEqual(self.memory_findings(root), [])

    def test_without_a_declared_policy_nothing_is_checked(self) -> None:
        root = self.prepare("provnopolicy", {"provider": "project"}, None)
        (root / "policy.json").write_text(json.dumps({"startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]}}), encoding="utf-8")
        self.assertEqual(self.memory_findings(root), [])
        self.edit_profile(root, lambda profile: profile.update({"memory": {"provider": "project", "policy": ""}}))
        self.assertEqual(self.memory_findings(root), [])

    def test_index_and_entry_format_problems_are_not_reported(self) -> None:
        root = self.prepare("provformat", {"provider": "project", "root": "memory", "policy": "policy.json"},
                            {"index": {"max_lines": 1}, "startup_bundle": {"max_bytes": 100000, "files": ["AGENTS.md"]},
                             "chat_summary": {"path": "summary.md", "required_sections": ["缺失的小节"], "max_bytes": 1}})
        (root / "memory").mkdir(exist_ok=True)
        (root / "memory" / "MEM-20260101-001-broken.md").write_text("no front matter\n", encoding="utf-8")
        (root / "summary.md").write_text("## 别的小节\n内容\n", encoding="utf-8")
        script = Path(test_project_real.ROOT) / "plugins/project-orchestrator/runtime/memory.py"
        raw = subprocess.run([sys.executable, str(script), "check", "--project", str(root), "--today", "2026-03-01"],
                             capture_output=True, text=True, check=False)
        self.assertEqual(raw.returncode, 0, raw.stdout)
        self.assertEqual(json.loads(raw.stdout)["scope"], "startup")
        self.assertEqual(json.loads(raw.stdout)["problems"], [])
        self.assertEqual(self.memory_findings(root), [])
        (root / "policy.json").write_text(json.dumps({"index": {"max_lines": 1}, "startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]},
                                                      "chat_summary": {"path": "summary.md", "required_sections": ["缺失的小节"], "max_bytes": 1}}),
                                          encoding="utf-8")
        (finding,) = self.memory_findings(root)
        self.assertEqual(finding["title"], "记忆启动层超出预算")
        self.assertNotIn("unreadable", json.dumps(finding, ensure_ascii=False))
        self.assertNotIn("缺失的小节", json.dumps(finding, ensure_ascii=False))

    def test_a_missing_or_broken_policy_file_does_not_fail_health(self) -> None:
        root = self.prepare("provbroken", {"provider": "project", "policy": "policy.json"}, None)
        self.assertEqual(self.memory_findings(root), [])
        (root / "policy.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.memory_findings(root), [])

    def test_a_truncated_candidate_scan_is_stated_in_health(self) -> None:
        root = self.prepare("provscan", {"provider": "project", "policy": "policy.json"},
                            {"startup_bundle": {"max_bytes": 100, "files": ["AGENTS.md"]}})
        (root / "AGENTS.md").write_text(f"# T\n\n## 子系统 A 细则\n\n{SHARED}\n{'填充' * 300}\n", encoding="utf-8")
        (root / "docs").mkdir(exist_ok=True)
        (root / "docs" / "large.md").write_text("# L\n" + ("x" * 99 + "\n") * 2700, encoding="utf-8")
        (finding,) = self.memory_findings(root)
        self.assertIn("。候选扫描因体积或时间上限被截断，可迁出候选可能不全（有文件超过 256 KiB 而被跳过）", finding["reason"])
        (root / "docs" / "large.md").unlink()
        (finding,) = self.memory_findings(root)
        self.assertNotIn("候选扫描", finding["reason"])


if __name__ == "__main__":
    unittest.main()
