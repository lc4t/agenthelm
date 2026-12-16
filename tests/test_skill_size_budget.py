"""#64: measure shipped bytes, not tokens. The design target is a ceiling, independent of the ratchet."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
NAME = "project-orchestrator"
PLUGIN = ROOT / "plugins" / NAME
SKILL = Path("skills") / NAME / "SKILL.md"
PACK = ROOT / "plugins/agent-pack/runtime/agent_pack_config.py"
# Pinned post-split measurement below the 13 KB estimate in progressive-loading.md §4.1.
# A manifest edit alone cannot buy extra space.
SPLIT_BYTES = 12_756
REQUIRED = {
    "case-workspaces.md": ("work-items/", "legacy_ids", "runtime/case.py", "runtime/assets.py", "目标映射"),
    "legacy-work.md": ("Task + Case", "回答或诊断", "外部等待"),
    "project-extensions.md": ("--expect-plan", "scope --effective", "unknown"),
    "memory.md": ("memory.py create", "retire", "startup_bundle", "check_command"),
    "sop.md": ("sop.py preflight", "sop.py step", "sop.py status", "sop_events", "sop.py revise"),
    "sop-interview.md": ("用户确认", "decide", "revise"),
}


class SkillLoadingTests(unittest.TestCase):
    def test_main_budget_and_resident_contract(self):
        budgets = json.loads((ROOT / "tests/skill-size-budget.json").read_text(encoding="utf-8"))
        source = PLUGIN / SKILL
        limit = budgets[source.relative_to(ROOT).as_posix()]
        self.assertLessEqual(limit, SPLIT_BYTES)
        self.assertLessEqual(source.stat().st_size, limit)
        text = source.read_text(encoding="utf-8")
        for term in ("description: Run session discovery", "AGENTS.md", "work.mode", "legacy", "case-workspace",
                     "privacy.forbidden_default_reads", "不列目录", "confirm-read", "sensitivity: private",
                     "sop.py index", "memory.py index", "check_command", "核对", "OPINION.md", "fallback",
                     "dirty worktree", "push", "明确授权", "禁止", "按需"):
            self.assertIn(term, text)

    def check_links(self, source, plugin):
        text = source.read_text(encoding="utf-8")
        links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", text)
        self.assertEqual(text.count("]("), len(links))
        anchors = {
            "case-workspaces.md": {"目录与引用", "默认-case-工具官方样例", "迁移工具", "交付物台账与-wf-查找官方样例", "项目入口不需要-ai-agent"},
            "sop.md": {"执行协议", "版本与修改", "范围与私有目录协议"},
        }
        found = set()
        for link in links:
            name, _, anchor = unquote(link).partition("#")
            self.assertFalse(Path(name).is_absolute())
            path = (source.parent / name).resolve()
            self.assertEqual(path.parent, plugin / "references", link)
            self.assertTrue(path.is_file(), link)
            body = path.read_text(encoding="utf-8")
            if path.name in anchors:
                self.assertIn(anchor, anchors[path.name])
                anchors[path.name].remove(anchor)
            if anchor:
                headings = re.findall(r"^#{1,6} (.+)$", body, re.M)
                self.assertIn(anchor, {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}, link)
            self.assertNotRegex(body, r"\]\([^)]*SKILL\.md")
            for term in REQUIRED[path.name]:
                self.assertIn(term, body, link)
            found.add(path.name)
        self.assertEqual(found, set(REQUIRED))
        self.assertFalse(any(anchors.values()), anchors)
        for topic in ("legacy-work", "memory", "project-extensions"):
            english = plugin / "references" / (topic + ".en.md")
            self.assertIn(f"]({topic}.md)", english.read_text(encoding="utf-8"))

    def test_runtime_distribution(self):
        sys.path.insert(0, str(PACK.parent))
        try:
            import agenthelm_runtime
        finally:
            sys.path.pop(0)
        shipped = set(agenthelm_runtime._shipped_files(ROOT))
        for path in [PLUGIN / SKILL, *(PLUGIN / "references" / name for name in REQUIRED)]:
            self.assertIn(path.relative_to(ROOT), shipped)

    def test_standalone_plugin_projections(self):
        # No sibling plugin or source checkout can accidentally supply a missing topic.
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            plugin = base / "plugins" / NAME
            shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("tests", "__pycache__"))
            for client in ("codex", "claude"):
                with self.subTest(client=client):
                    home = base / client
                    home.mkdir()
                    result = subprocess.run([sys.executable, str(PACK), "--output", "json", "bootstrap",
                                             "--plugin", str(plugin), "--home", str(home), "--client", client, "--apply"],
                                            text=True, capture_output=True)
                    self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                    source = (home / ".agents/plugins/plugins" / NAME / SKILL if client == "codex"
                              else home / ".claude/skills" / NAME / "SKILL.md")
                    self.assertEqual(source.read_bytes(), (PLUGIN / SKILL).read_bytes())
                    self.check_links(source, source.resolve().parents[2])
