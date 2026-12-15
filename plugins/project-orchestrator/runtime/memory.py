#!/usr/bin/env python3
"""条目式项目记忆：一条一文件，索引实时生成；只依赖标准库。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import asset_policy
import assets
import private_paths  # noqa: E402
from i18n_orchestrator import _  # noqa: E402


PROJECT_PROFILE = Path(".agents") / "moe.sakanano.agent-pack" / "project.json"
DEFAULT_ROOT = "memory"
DEFAULT_SUMMARY = ".agent-doc/chat-summary.md"
TYPES = ("reference", "project", "assumption", "conflict")
STATUSES = ("active", "retired")
SCALARS = ("schema_version", "id", "type", "status", "description", "created", "verified_at", "review_after", "supersedes", "promoted_to")
REQUIRED = ("schema_version", "id", "type", "status", "description", "created", "verified_at")
SUMMARY_SECTIONS = ("待确认假设", "未解决冲突", "Opinion 演化候选")
SUMMARY_SECTION_PAIRS = dict(zip(SUMMARY_SECTIONS, ("Assumptions to confirm", "Unresolved conflicts", "Opinion evolution candidates")))
POINTER_BYTES = 120  # estimated size of the one-line pointer left behind when a section moves out
CANDIDATE_MIN_BYTES = 1024
SCAN_DIRS = ("docs", ".agent-doc", "cases")
SCAN_FILE_BYTES, SCAN_FILES, SCAN_SECONDS = 256 * 1024, 200, 2.0
RUN_MIN_LINES, RUN_MIN_LINE_BYTES = 3, 20
LAYERING_DOC = "plugins/agents-init/references/layering.md"
# Same pattern as agents-init's regions.REGION_RE; tests/test_memory_startup_detail.py keeps the two equal.
REGION_RE = re.compile(r"<!-- agenthelm:region (?P<id>[a-z0-9][a-z0-9._-]{0,63}) sha=(?P<sha>[0-9a-f]{12}) -->\n(?P<body>.*?)<!-- /agenthelm:region (?P=id) -->\n?", re.DOTALL)
PROTECTED_HEADINGS = re.compile(r"^(Project Profile|Session 入口|Session entry|职责边界|Responsibilities|隐私约定|Privacy convention|人用入口|Project menu|项目专属入口|Project-specific entry points)", re.IGNORECASE)
HEADING = re.compile(r"(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"\s{0,3}(`{3,}|~{3,})")
IDENTITY = re.compile(r"MEM-\d{8}-\d{3}-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


class EntryError(ValueError):
    pass


def fail(message: str) -> None:
    raise EntryError(message)


def confined(root: Path, relative: str | Path) -> Path:
    if Path(relative).is_absolute() or ".." in Path(relative).parts:
        fail(_("路径必须是项目内的相对路径：{0}").format(relative))
    path = root / relative
    if any(item.is_symlink() for item in (path, *path.parents) if root in (item, *item.parents)):
        fail(_("拒绝使用符号链接：{0}").format(relative))
    return path


def parse_date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        fail(_("{0} 必须为 YYYY-MM-DD：{1!r}").format(label, value))


def read_json(path: Path) -> dict[str, Any]:
    return private_paths.read_config(path)


def settings(args: argparse.Namespace) -> tuple[Path, Path, dict[str, Any]]:
    """解析项目根、记忆目录与参数；命令行优先，其次读取 Project Profile 的 memory 段。"""
    project = args.project.resolve()
    if not project.is_dir():
        fail(_("项目目录不存在：{0}").format(project))
    declared: dict[str, Any] = {}
    profile = project / PROJECT_PROFILE
    if profile.is_file():
        declared = read_json(profile).get("memory") or {}
    root = confined(project, args.root or declared.get("root") or DEFAULT_ROOT)
    policy_path = args.policy or declared.get("policy")
    policy = read_json(confined(project, policy_path)) if policy_path else {}
    return project, root, policy


def file_language(project: Path) -> str:
    """Generated file language belongs to the project, independently of UI settings."""
    path = project / PROJECT_PROFILE
    profile = read_json(path) if path.is_file() else {}
    return "en" if profile.get("language") == "en" else "zh"


def parse_entry(text: str) -> tuple[dict[str, Any], str]:
    """解析受限的 frontmatter：标量为 JSON 字符串，sources 为字符串列表。"""
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        fail(_("缺少 frontmatter"))
    header, body = text[4:].split("\n---\n", 1)
    meta: dict[str, Any] = {}
    current: str | None = None
    for line in header.splitlines():
        if line.startswith("  - ") and current == "sources":
            meta["sources"].append(json.loads(line[4:]))
            continue
        key, separator, raw = line.partition(":")
        if not separator or key != key.strip() or not key:
            fail(_("无法解析的 frontmatter 行：{0!r}").format(line))
        current = key
        if key == "sources":
            if raw.strip() not in ("", "[]"):
                fail(_("sources 必须写成列表"))
            meta["sources"] = []
        else:
            value = json.loads(raw.strip())
            if not isinstance(value, str):
                fail(_("{0} 必须是字符串").format(key))
            meta[key] = value
    return meta, body


def render_entry(meta: dict[str, Any], body: str) -> str:
    lines = ["---"]
    for key in SCALARS:
        if key in meta:
            lines.append(f"{key}: {json.dumps(meta[key], ensure_ascii=False)}")
    lines.append("sources:" if meta.get("sources") else "sources: []")
    lines.extend(f"  - {json.dumps(item, ensure_ascii=False)}" for item in meta.get("sources", []))
    lines.append("---")
    return "\n".join(lines) + "\n" + body


def load_entries(root: Path, boundary: CheckBoundary | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    entries: list[dict[str, Any]] = []
    problems: list[dict[str, str]] = []
    for path in sorted(root.glob("MEM-*.md")) if root.is_dir() else []:
        if boundary and not boundary.may_open(path.relative_to(boundary.project).as_posix()):
            continue
        try:
            meta, body = parse_entry(path.read_text(encoding="utf-8"))
        except (EntryError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            problems.append({"code": "unreadable", "entry": path.name, "message": str(exc)})
            continue
        entries.append({"path": path, "meta": meta, "body": body})
    return entries, problems


def due_date(meta: dict[str, Any], policy: dict[str, Any]) -> date | None:
    if meta.get("review_after"):
        return parse_date(meta["review_after"], "review_after")
    interval = policy.get("review_interval_days", {}).get(meta.get("type"))
    if interval and meta.get("verified_at"):
        return parse_date(meta["verified_at"], "verified_at") + timedelta(days=int(interval))
    return None


def is_due(meta: dict[str, Any], policy: dict[str, Any], today: date) -> bool:
    deadline = due_date(meta, policy)
    return deadline is not None and deadline < today


def index_lines(entries: list[dict[str, Any]], policy: dict[str, Any], today: date, language: str = "zh") -> list[str]:
    lines = []
    for entry in entries:
        meta = entry["meta"]
        if meta.get("status") != "active":
            continue
        try:
            mark = (" | Possibly stale" if language == "en" else "｜可能过期") if is_due(meta, policy, today) else ""
        except EntryError:
            mark = ""
        if language == "en":
            lines.append(f"- `{meta.get('id', entry['path'].stem)}` ({meta.get('type', '?')}): {meta.get('description', '')}{mark}")
        else:
            lines.append(f"- `{meta.get('id', entry['path'].stem)}`（{meta.get('type', '?')}）：{meta.get('description', '')}{mark}")
    return lines


def check_entry(project: Path, entry: dict[str, Any], policy: dict[str, Any]) -> list[dict[str, str]]:
    meta, name = entry["meta"], entry["path"].name
    found: list[dict[str, str]] = []

    def problem(code: str, message: str) -> None:
        found.append({"code": code, "entry": name, "message": message})

    for key in REQUIRED:
        if not str(meta.get(key, "")).strip():
            problem("missing-field", _("缺少字段 {0}").format(key))
    unknown = set(meta) - set(SCALARS) - {"sources"}
    if unknown:
        problem("unknown-field", _("未知字段：{0}").format(_('、').join(sorted(unknown))))
    if meta.get("id") and (not IDENTITY.fullmatch(meta["id"]) or meta["id"] != entry["path"].stem):
        problem("id-mismatch", _("编号格式无效或与文件名不一致"))
    types = tuple(policy.get("types", TYPES))
    if meta.get("type") and meta["type"] not in types:
        problem("invalid-type", _("type 必须为：{0}").format(_('、').join(types)))
    if meta.get("status") and meta["status"] not in STATUSES:
        problem("invalid-status", _("status 必须为：{0}").format(_('、').join(STATUSES)))
    for key in ("created", "verified_at", "review_after"):
        if meta.get(key):
            try:
                parse_date(meta[key], key)
            except EntryError as exc:
                problem("invalid-date", str(exc))
    if meta.get("type") == "assumption" and meta.get("status") == "active" and not meta.get("review_after"):
        problem("assumption-without-review", _("未确认的假设必须设置 review_after"))
    if meta.get("status") == "active" and meta.get("promoted_to"):
        problem("promoted-still-active", _("已晋升的条目应当退役"))
    limit = policy.get("index", {}).get("max_description_chars")
    if limit and len(meta.get("description", "")) > int(limit):
        problem("description-too-long", _("description 超过 {0} 字符").format(limit))
    if meta.get("status") == "active":
        for source in meta.get("sources", []):
            try:
                missing = not confined(project, source).exists()
            except EntryError as exc:
                problem("invalid-source", str(exc))
                continue
            if missing:
                problem("missing-source", _("来源路径不存在：{0}").format(source))
    return found


def check_path(name: str) -> str:
    """Validate lexically before touching any component, including ancestors of a link."""
    if (not isinstance(name, str) or not name.isprintable() or "\\" in name or name != name.strip()
            or ".." in Path(name).parts or not private_paths.clean(name)):
        fail(_("记忆检查路径无效"))
    return Path(name).as_posix()


class CheckBoundary(private_paths.IndexBoundary):
    """Use the ledger's deny policy without building an inventory or changing indexing preferences."""

    def __init__(self, project: Path, profile: dict):
        super().__init__(profile)
        self.project = project
        self.metadata_only: set[str] = set()
        work = profile.get("work") or {}
        case = work.get("case") or {}
        self.case_root = private_paths.index_key(check_path(case.get("root") or "cases"))
        state = case.get("state") or {}
        if index := private_paths.clean(state.get("index")):
            self.deny(index)

    def blocked(self, rel: str) -> bool:
        path = Path(rel)
        return (self.blocks(rel) or path.suffix.lower() == ".icloud"
                or assets._unsafe_path(self.project, rel))

    def restricted_document(self, rel: str) -> bool:
        path = Path(rel)
        return (assets.DENY_NAME_RE.search(path.name) is not None or path.suffix.lower() in assets.DENY_EXT
                or self.blocked(rel))

    def may_open(self, rel: str) -> bool:
        return private_paths.index_key(rel) not in self.metadata_only and not self.blocked(rel)


def startup_size(boundary: CheckBoundary, names: list[str], index_bytes: int | None) -> tuple[list[dict], int, bool]:
    """Count only permitted files. A project provider never contributes a generated index."""
    files = []
    skipped = False
    seen = set()
    measured = set()
    for name in names:
        rel = check_path(name)
        if rel in seen:
            continue
        seen.add(rel)
        if boundary.restricted_document(rel):
            skipped = True
            continue
        path = boundary.project / rel
        try:
            info = path.lstat()
            if assets._unsafe_entry(info) or not path.is_file():
                skipped = True
                continue
        except FileNotFoundError:
            files.append({"path": rel, "bytes": 0, "missing": True})
        except OSError:
            skipped = True
        else:
            identity = (info.st_dev, info.st_ino)
            if identity not in measured:
                measured.add(identity)
                files.append({"path": rel, "bytes": info.st_size, "missing": False})
    return files, sum(item["bytes"] for item in files) + (index_bytes or 0), skipped


def split_sections(data: bytes) -> list[dict[str, Any]]:
    """Cut a file into sections at ATX headings of level 1-2 (deeper headings stay in their parent).

    Fenced code and a leading front matter block never start a section. The byte counts of the sections add up to
    len(data) exactly: lines are measured as raw bytes, so CRLF and invalid UTF-8 do not change the sum.
    """
    lines = data.splitlines(keepends=True)
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    fence: str | None = None
    front = bool(lines) and lines[0].rstrip(b"\r\n") == b"---"
    for number, raw in enumerate(lines, 1):
        text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        heading = None
        if front:
            if number > 1 and text == "---":
                front = False
        elif fence:
            if (match := FENCE.match(text)) and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) and not text.strip(match.group(1)[0] + " "):
                fence = None
        elif match := FENCE.match(text):
            fence = match.group(1)
        elif (found := HEADING.fullmatch(text)):
            heading = (len(found.group(1)), text.strip())
        if heading and heading[0] <= 2:
            current = {"heading": heading[1], "level": heading[0], "line": number, "bytes": 0, "lines": 0, "children": []}
            sections.append(current)
        elif heading and current is not None:
            current["children"].append({"heading": heading[1], "level": heading[0], "line": number, "bytes": 0})
        if current is None:
            current = {"heading": "", "level": 0, "line": 1, "bytes": 0, "lines": 0, "children": []}
            sections.append(current)
        current["bytes"] += len(raw)
        current["lines"] += 1
        if current["children"]:
            current["children"][-1]["bytes"] += len(raw)
    if sections and sections[0]["level"] == 0 and len(sections) == 1:
        sections[0]["untitled"] = True
    return sections


def normalized_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def longest_shared_run(own: list[str], other: list[str]) -> int:
    """Longest run of consecutive identical lines (each at least RUN_MIN_LINE_BYTES bytes) shared by the two lists."""
    positions: dict[str, list[int]] = {}
    for index, line in enumerate(other):
        if len(line.encode("utf-8")) >= RUN_MIN_LINE_BYTES:
            positions.setdefault(line, []).append(index)
    best = 0
    for index, line in enumerate(own):
        for start in positions.get(line, ()):
            length = 0
            while index + length < len(own) and start + length < len(other) and own[index + length] == other[start + length] \
                    and len(own[index + length].encode("utf-8")) >= RUN_MIN_LINE_BYTES:
                length += 1
            best = max(best, length)
    return best


def scan_corpus(project: Path, skip: set[str], boundary: CheckBoundary) -> tuple[list[tuple[str, list[str]]], str | None]:
    """Prune before listing. Indexing choices do not authorize reading restricted bodies."""
    deadline = time.monotonic() + SCAN_SECONDS
    corpus: list[tuple[str, list[str]]] = []
    skipped_large = False
    inspected = 0
    stack = list(reversed(SCAN_DIRS))
    while stack:
        rel = stack.pop()
        if time.monotonic() > deadline:
            return corpus, "time"
        key = private_paths.index_key(rel)
        if key in skip or key in boundary.metadata_only or boundary.restricted_document(rel):
            continue
        path = project / rel
        try:
            if path.is_dir():
                if path.name in assets.SKIP_DIRS or assets.CACHE_DIR_RE.match(path.name):
                    continue
                if private_paths.index_key(rel.rpartition("/")[0]) == boundary.case_root:
                    record = rel + "/CASE.md"
                    if (private_paths.index_key(record) in skip or not boundary.may_open(record)
                            or asset_policy.classify(project / record, "unknown")[0] != "shared"):
                        continue
                children = sorted(child.name for child in path.iterdir())
                if not any(name in assets.EXTERNAL_MARKERS for name in children):
                    stack.extend(rel + "/" + name for name in reversed(children))
                continue
            if not rel.endswith(".md") or not path.is_file():
                continue
            if inspected >= SCAN_FILES:
                return corpus, "files"
            if path.stat().st_size > SCAN_FILE_BYTES:
                skipped_large = True
                continue
            inspected += 1
            if asset_policy.classify(path, "shared")[0] == "shared":
                corpus.append((rel, normalized_lines(path.read_text(encoding="utf-8"))))
        except (OSError, UnicodeDecodeError):
            continue
    return corpus, "file-bytes" if skipped_large else None


def scan_truncation_note(detail: dict[str, Any]) -> str:
    """One sentence for a detail whose candidate scan was cut short; empty when the scan was complete."""
    if not detail.get("scan_truncated"):
        return ""
    reasons = {"files": _("已达 {0} 个文件的上限").format(SCAN_FILES),
               "file-bytes": _("有文件超过 {0} KiB 而被跳过").format(SCAN_FILE_BYTES // 1024),
               "time": _("已达 {0} 秒的时间上限").format(SCAN_SECONDS)}
    reason = reasons.get(str(detail.get("scan_stopped_by")), "")
    return _("候选扫描因体积或时间上限被截断，可迁出候选可能不全") + (_("（{0}）").format(reason) if reason else "")


def startup_detail(project: Path, files: list[dict[str, Any]], index_bytes: int | None, total: int, limit: int,
                   boundary: CheckBoundary | None = None) -> dict[str, Any]:
    """Where an over-budget startup layer spends its bytes. Read-only; a failure here never hides the problem itself."""
    try:
        return build_detail(project, files, index_bytes, total, limit, boundary)
    except (OSError, ValueError, UnicodeError):
        return {"error": _("无法生成体积分解")}


def percent(part: int, whole: int) -> float:
    return round(part * 100 / whole, 1) if whole else 0.0


def build_detail(project: Path, files: list[dict[str, Any]], index_bytes: int | None, total: int, limit: int,
                 boundary: CheckBoundary | None = None) -> dict[str, Any]:
    boundary = boundary or CheckBoundary(project, read_profile(project))
    listed = [{"path": item["path"], "bytes": item["bytes"], "percent": percent(item["bytes"], total), **({"missing": True} if item["missing"] else {})}
              for item in files]
    if index_bytes is not None:
        listed.append({"path": "", "kind": "index", "bytes": index_bytes, "percent": percent(index_bytes, total), "splittable": False})
    listed.sort(key=lambda item: -item["bytes"])
    startup = {private_paths.index_key(item["path"]) for item in files}
    corpus: list[tuple[str, list[str]]] | None = None
    stopped_by: str | None = None
    sections: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for item in listed:
        if item.get("missing") or item.get("kind") == "index":
            continue
        try:
            if not boundary.may_open(item["path"]):
                item["content"] = "metadata-only"
                continue
            data = (project / item["path"]).read_bytes()
        except OSError:
            item["content"] = "unreadable"
            continue
        text = data.decode("utf-8", errors="replace")
        spans = [(text.count("\n", 0, match.start()) + 1, text.count("\n", 0, match.end()) + 1) for match in REGION_RE.finditer(text)]
        raw_lines = data.splitlines(keepends=True)
        for number, section in enumerate(split_sections(data)):
            if section["heading"] and boundary.sensitive_text(section["heading"]):
                continue
            row = {"file": item["path"], "heading": section["heading"], "level": section["level"], "line": section["line"],
                   "bytes": section["bytes"], "percent": percent(section["bytes"], total)}
            if section.get("untitled"):
                row["untitled"] = True
            elif not section["heading"]:
                row["preamble"] = True
            sections.append(row)
            if section["bytes"] * 2 > len(data) and section["children"]:
                sections.extend({"file": item["path"], "heading": child["heading"], "level": child["level"], "line": child["line"],
                                 "bytes": child["bytes"], "percent": percent(child["bytes"], total)}
                                for child in section["children"] if not boundary.sensitive_text(child["heading"]))
            if not (item["path"].endswith(".md") and section["heading"] and section["bytes"] >= CANDIDATE_MIN_BYTES):
                continue
            if PROTECTED_HEADINGS.match(section["heading"].lstrip("#").strip()) or any(a <= section["line"] <= b for a, b in spans):
                continue
            own_text = b"".join(raw_lines[section["line"]:section["line"] - 1 + section["lines"]]).decode("utf-8", errors="replace")
            if boundary.sensitive_text(own_text):
                continue
            if corpus is None:
                corpus, stopped_by = scan_corpus(project, startup, boundary)
            own = normalized_lines(own_text)
            best = max(((longest_shared_run(own, lines), name) for name, lines in corpus), default=(0, ""))
            if best[0] >= RUN_MIN_LINES:
                candidates.append({"file": item["path"], "heading": section["heading"], "line": section["line"], "bytes": section["bytes"],
                                   "rule": "duplicated-elsewhere", "evidence": _("{0} 含相同的 {1} 行连续文本").format(best[1], best[0]),
                                   "reclaim_bytes": max(0, section["bytes"] - POINTER_BYTES), "source": best[1]})
    sections.sort(key=lambda row: -row["bytes"])
    candidates.sort(key=lambda row: -row["reclaim_bytes"])
    over = total - limit
    detail: dict[str, Any] = {"total_bytes": total, "max_bytes": limit, "over_bytes": over, "over_percent": percent(over, limit),
                              "files": listed, "sections": sections[:5], "candidates": candidates[:5],
                              "reclaim_covers_over": bool(candidates) and sum(row["reclaim_bytes"] for row in candidates[:5]) >= over,
                              "layering_doc": LAYERING_DOC}
    if stopped_by:
        detail["scan_truncated"] = True
        detail["scan_stopped_by"] = stopped_by
    return detail


def check_startup(boundary: CheckBoundary, policy: dict, index_bytes: int | None = None) -> dict:
    bundle = policy.get("startup_bundle", {})
    if not isinstance(bundle, dict):
        fail(_("启动层预算或文件列表无效"))
    limit, names = bundle.get("max_bytes"), bundle.get("files")
    if limit is None or (type(limit) is int and limit == 0) or names is None or names == []:
        return {"ok": True, "scope": "startup", "status": "not-configured", "problems": []}
    if not isinstance(names, list) or not re.fullmatch(r"[0-9]+", str(limit)) or int(limit) <= 0:
        fail(_("启动层预算或文件列表无效"))
    limit = int(limit)
    files, total, skipped = startup_size(boundary, names, index_bytes)
    problems = []
    if total > limit:
        detail = startup_detail(boundary.project, files, index_bytes, total, limit, boundary)
        problems.append({"code": "startup-too-large", "entry": "", "message": _("启动层合计 {0} 字节，超过 {1} 字节").format(total, limit),
                         "detail": detail})
    if skipped:
        problems.append({"code": "startup-incomplete", "entry": "",
                         "message": _("部分启动文件受限或不可用，合计仅含可计量文件")})
    return {"ok": not problems, "scope": "startup", "status": "partial" if skipped else "checked",
            "total_bytes": total, "max_bytes": limit, "problems": problems}


def check_budgets(project: Path, lines: list[str], policy: dict[str, Any], boundary: CheckBoundary) -> list[dict]:
    found: list[dict] = []
    index = policy.get("index", {})
    size = len("\n".join(lines).encode("utf-8"))
    if index.get("max_lines") and len(lines) > int(index["max_lines"]):
        found.append({"code": "index-too-long", "entry": "", "message": _("索引 {0} 行，超过 {1} 行").format(len(lines), index['max_lines'])})
    if index.get("max_bytes") and size > int(index["max_bytes"]):
        found.append({"code": "index-too-large", "entry": "", "message": _("索引 {0} 字节，超过 {1} 字节").format(size, index['max_bytes'])})
    found.extend(check_startup(boundary, policy, size)["problems"])
    summary = policy.get("chat_summary", {})
    rel = check_path(summary.get("path", DEFAULT_SUMMARY))
    path = project / rel
    if boundary.may_open(rel) and path.is_file():
        text = path.read_text(encoding="utf-8")
        headings = [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]
        default_sections = tuple(SUMMARY_SECTION_PAIRS.values()) if file_language(project) == "en" else SUMMARY_SECTIONS
        for section in summary.get("required_sections", default_sections):
            # 按前缀匹配，项目可以在固定小节名之后补充说明。
            # Default section names accept either file language, including files kept after a language switch.
            variants = next(((zh, en) for zh, en in SUMMARY_SECTION_PAIRS.items() if section in (zh, en)), (section,))
            if not any(heading.startswith(variant) for heading in headings for variant in variants):
                found.append({"code": "summary-section-missing", "entry": path.name, "message": _("缺少小节：{0}").format(section)})
        if summary.get("max_bytes") and len(text.encode("utf-8")) > int(summary["max_bytes"]):
            found.append({"code": "summary-too-large", "entry": path.name, "message": _("超过 {0} 字节").format(summary['max_bytes'])})
    return found


def command_check(project: Path, root: Path, policy: dict[str, Any], today: date, boundary: CheckBoundary) -> dict[str, Any]:
    entries, problems = load_entries(root, boundary)
    seen: dict[str, str] = {}
    for entry in entries:
        problems.extend(check_entry(project, entry, policy))
        identity = entry["meta"].get("id")
        if identity in seen:
            problems.append({"code": "duplicate-id", "entry": entry["path"].name, "message": _("与 {0} 编号重复").format(seen[identity])})
        seen.setdefault(identity, entry["path"].name)
    lines = index_lines(entries, policy, today, file_language(project))
    problems.extend(check_budgets(project, lines, policy, boundary))
    active = [entry["meta"] for entry in entries if entry["meta"].get("status") == "active"]
    due = []
    for meta in active:
        try:
            if is_due(meta, policy, today):
                due.append(meta.get("id"))
        except EntryError:
            continue
    return {"ok": not problems, "entries": len(entries), "active": len(active), "index_lines": len(lines),
            "index_bytes": len("\n".join(lines).encode("utf-8")), "due": due, "problems": problems}


def render_detail(detail: dict[str, Any]) -> list[str]:
    """Human-readable breakdown of a startup-too-large problem (the JSON detail rendered as text)."""
    if "error" in detail:
        return ["  " + detail["error"]]
    lines = [_("  超出 {0} 字节（{1}%）；启动层合计 {2}，预算 {3}").format(f"{detail['over_bytes']:,}", detail["over_percent"],
                                                                 f"{detail['total_bytes']:,}", f"{detail['max_bytes']:,}"),
             "  " + _("文件体积")]
    for item in detail["files"]:
        name = _("（记忆索引，生成）") if item.get("kind") == "index" else item["path"] + (_("（不存在）") if item.get("missing") else "")
        if item.get("content") == "metadata-only":
            name += _("（只计体积）")
        elif item.get("content") == "unreadable":
            name += _("（正文读取失败）")
        lines.append(f"    {name}  {item['bytes']:,}  {item['percent']}%")
    if detail["sections"]:
        lines.append("  " + _("最大章节"))
        for row in detail["sections"]:
            name = row["heading"] or (_("（无标题）") if row.get("untitled") else _("（文件开头）"))
            lines.append("    " + _("{0} 第 {1} 行  {2}  {3}  {4}%").format(row["file"], row["line"], name, f"{row['bytes']:,}", row["percent"]))
    if detail["candidates"]:
        covers = _("，足以压回预算") if detail["reclaim_covers_over"] else _("，仍不足以压回预算")
        lines.append("  " + _("可迁出候选（按可回收体积排序，已迁完可回收 {0}{1}）").format(
            f"{sum(row['reclaim_bytes'] for row in detail['candidates']):,}", covers))
        for number, row in enumerate(detail["candidates"], 1):
            lines.append("    " + _("{0}. {1}「{2}」：{3}").format(number, row["file"], row["heading"], row["evidence"]))
            lines.append("       " + _("建议：迁到该文档，原处保留一行指针（约 {0} 字节）").format(POINTER_BYTES))
    if detail.get("scan_truncated"):
        lines.append("  " + scan_truncation_note(detail))
    lines.append("  " + _("分层约定：{0}").format(detail["layering_doc"]))
    lines.append("  " + _("本命令不会修改任何文件。"))
    return lines


def render_check(result: dict[str, Any]) -> str:
    if result.get("scope") == "startup":
        head = _("项目未设定启动层预算或文件列表") if result["status"] == "not-configured" else _("仅检查启动层体积")
    else:
        head = _("记忆检查通过（记忆条目：{0}，有效：{1}）").format(result["entries"], result["active"]) if result["ok"] \
            else _("记忆检查发现问题（问题数：{0}，记忆条目：{1}）").format(len(result["problems"]), result["entries"])
    lines = [head]
    for problem in result["problems"]:
        lines.append("- " + (_("{0}：{1}").format(problem["entry"], problem["message"]) if problem["entry"] else problem["message"]))
        if problem.get("detail"):
            lines.extend(render_detail(problem["detail"]))
    if result.get("due"):
        lines.append(_("到期待核实：{0}").format(_("、").join(str(item) for item in result["due"])))
    return "\n".join(lines) + "\n"


def command_create(args: argparse.Namespace, project: Path, root: Path, policy: dict[str, Any], today: date) -> dict[str, Any]:
    types = tuple(policy.get("types", TYPES))
    if args.type not in types:
        fail(_("--type 必须为：{0}").format(_('、').join(types)))
    if not args.slug or not SLUG.fullmatch(args.slug):
        fail(_("--slug 只能包含小写字母、数字和连字符"))
    if not args.description or not args.description.strip():
        fail(_("--description 说明何时应当想起这条记忆，不能为空"))
    body = confined(project, args.body_file).read_text(encoding="utf-8") if args.body_file else ""
    if not body.strip():
        fail(_("--body-file 必须提供非空正文"))
    created = parse_date(args.date, "--date") if args.date else today
    if args.review_after:
        parse_date(args.review_after, "--review-after")
    stamp = created.strftime("%Y%m%d")
    taken = {int(path.name[13:16]) for path in root.glob(f"MEM-{stamp}-*.md")} if root.is_dir() else set()
    identity = f"MEM-{stamp}-{max(taken, default=0) + 1:03d}-{args.slug}"
    meta = {"schema_version": "1.0", "id": identity, "type": args.type, "status": "active", "description": args.description.strip(),
            "created": created.isoformat(), "verified_at": created.isoformat(), "review_after": args.review_after or "",
            "supersedes": args.supersedes or "", "promoted_to": "", "sources": list(args.source)}
    path = root / f"{identity}.md"
    problems = check_entry(project, {"path": path, "meta": meta, "body": body}, policy)
    if problems:
        fail(_("；").join(item["message"] for item in problems))
    content = render_entry(meta, "\n" + body.strip() + "\n")
    if args.apply:
        root.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(content)
    return {"ok": True, "status": "written" if args.apply else "preview", "path": path.relative_to(project).as_posix(), "content": content}


def command_update(args: argparse.Namespace, project: Path, root: Path, today: date) -> dict[str, Any]:
    if not args.id:
        fail(_("{0} 需要 --id").format(args.action))
    path = root / f"{args.id}.md"
    if not IDENTITY.fullmatch(args.id) or not path.is_file():
        fail(_("找不到记忆条目：{0}").format(args.id))
    meta, body = parse_entry(path.read_text(encoding="utf-8"))
    if args.action == "retire":
        if not args.reason and not args.promoted_to:
            fail(_("retire 需要 --reason 或 --promoted-to"))
        meta["status"] = "retired"
        meta["promoted_to"] = args.promoted_to or meta.get("promoted_to", "")
        if file_language(project) == "en":
            body = body.rstrip() + f"\n\n**Retired**: {today.isoformat()}, {args.reason or 'Promoted to ' + args.promoted_to}\n"
        else:
            body = body.rstrip() + f"\n\n**退役**：{today.isoformat()}，{args.reason or '已晋升到 ' + args.promoted_to}\n"
    else:
        meta["verified_at"] = today.isoformat()
        if args.review_after:
            parse_date(args.review_after, "--review-after")
            meta["review_after"] = args.review_after
    content = render_entry(meta, body)
    if args.apply:
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, path)
    return {"ok": True, "status": "written" if args.apply else "preview", "path": path.relative_to(project).as_posix(), "content": content}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=_("条目式项目记忆：生成索引、检查、创建、核实与退役"))
    parser.add_argument("action", choices=("index", "list", "check", "create", "verify", "retire"))
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--root", help=_("记忆目录，默认取 Project Profile 的 memory.root，再默认 memory"))
    parser.add_argument("--policy", help=_("项目自己的参数文件；未提供时不做体积与间隔检查"))
    parser.add_argument("--startup-only", action="store_true", help=_("check 仅检查启动层体积，不生成记忆索引"))
    parser.add_argument("--today", help=_("用于测试与回放的日期，YYYY-MM-DD"))
    parser.add_argument("--output", choices=("json", "markdown", "text"), default="markdown",
                        help=_("index 的输出格式；check 只有 text 输出文字，其余为 JSON"))
    parser.add_argument("--apply", action="store_true", help=_("create、verify、retire 默认只预览"))
    parser.add_argument("--id")
    parser.add_argument("--type")
    parser.add_argument("--slug")
    parser.add_argument("--description", help=_("一句话说明何时应当想起这条记忆"))
    parser.add_argument("--body-file", help=_("项目内的正文文件"))
    parser.add_argument("--source", action="append", default=[], help=_("项目内的来源路径，可重复"))
    parser.add_argument("--review-after", help=_("复核日期，YYYY-MM-DD"))
    parser.add_argument("--supersedes")
    parser.add_argument("--date", help=_("create 的创建日期，默认今天"))
    parser.add_argument("--reason")
    parser.add_argument("--promoted-to")
    return parser


def read_profile(project: Path) -> dict:
    if assets._unsafe_path(project, PROJECT_PROFILE.as_posix()):
        fail(_("项目配置路径不可读取"))
    path = project / PROJECT_PROFILE
    if path.exists() and not path.is_file():
        fail(_("项目配置路径不可读取"))
    return read_json(path) if path.is_file() else {}


def run_check(args: argparse.Namespace, today: date) -> dict:
    project = args.project.resolve()
    if not project.is_dir():
        fail(_("项目目录不存在：{0}").format(project))
    try:
        profile = read_profile(project)
        declared = profile.get("memory") or {}
        boundary = CheckBoundary(project, profile)
        startup_only = args.startup_only or declared.get("provider", "project-orchestrator") != "project-orchestrator"
        configured_root = declared.get("root") or DEFAULT_ROOT
        root = check_path(configured_root if startup_only else args.root or configured_root)
        policy_path = args.policy or declared.get("policy")
        policy = {}
        if policy_path:
            rel = check_path(policy_path)
            # A declared policy can live inside the store. Do not let an override turn an
            # entry, a summary or an arbitrary file in the store into a policy input.
            if startup_only:
                key = private_paths.index_key(rel)
                if (key == DEFAULT_SUMMARY or Path(key).match("mem-*.md")
                        or (key.startswith(private_paths.index_key(root) + "/") and policy_path != declared.get("policy"))):
                    fail(_("记忆参数文件缺失或不可读取"))
            if boundary.blocked(rel) or not (project / rel).is_file():
                fail(_("记忆参数文件缺失或不可读取"))
            policy = read_json(project / rel)
        if startup_only:
            boundary.deny(root)
            summary = policy.get("chat_summary") or {}
            for name in (DEFAULT_SUMMARY, summary.get("path")):
                if name:
                    boundary.metadata_only.add(private_paths.index_key(check_path(name)))
        elif boundary.blocked(root):
            fail(_("记忆目录受限或不可用"))
    except EntryError:
        raise
    except (AttributeError, TypeError, ValueError, OSError):
        fail(_("项目配置或记忆参数无效，无法完成检查"))

    if startup_only:
        return check_startup(boundary, policy)
    return command_check(project, project / root, policy, today, boundary)


def run(args: argparse.Namespace) -> tuple[int, str]:
    today = parse_date(args.today, "--today") if args.today else date.today()
    if args.action == "check":
        result = run_check(args, today)
        return (0 if result["ok"] else 1), render_check(result) if args.output == "text" else json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.startup_only:
        fail(_("--startup-only 仅用于 check"))
    project, root, policy = settings(args)
    if args.action == "index":
        entries, _problems = load_entries(root)
        lines = index_lines(entries, policy, today, file_language(project))
        if args.output == "json":
            return 0, json.dumps({"ok": True, "lines": lines}, ensure_ascii=False, indent=2) + "\n"
        return 0, "\n".join(lines) + ("\n" if lines else "")
    if args.action == "list":
        entries, problems = load_entries(root)
        value = [{**entry["meta"], "path": entry["path"].relative_to(project).as_posix()} for entry in entries]
        return 0, json.dumps({"ok": True, "entries": value, "problems": problems}, ensure_ascii=False, indent=2) + "\n"
    if args.action == "create":
        result = command_create(args, project, root, policy, today)
    else:
        result = command_update(args, project, root, today)
    return 0, json.dumps(result, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code, output = run(args)
    except (ValueError, OSError) as exc:
        code, output = 2, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2) + "\n"
    sys.stdout.write(output)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
