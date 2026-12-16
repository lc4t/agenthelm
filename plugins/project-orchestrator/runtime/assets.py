#!/usr/bin/env python3
"""交付物台账：登记 Case 与额外扫描根下的文件，按标题、日期、同义词查找，追踪版本与引用。

这是 agenthelm 的官方样例实现，只读：台账是一份可随时重建的 SQLite 投影，放在用户
缓存目录（``$XDG_CACHE_HOME/agenthelm/assets/``，缺省 ``~/.cache``），项目里的文件与
各 CASE.md 仍是权威，本工具不写回任何项目文件。

扫描范围来自 Project Profile：Case 根取 ``work.case.root``（缺省 ``cases``），额外扫描根取
``work.assets.roots``（缺省无）。同义词来自项目可选文件
``.agents/moe.sakanano.agent-pack/asset-synonyms.json``（缺省为空）。凭据、密钥与证书
无论是否入库都不登记；嵌套的 SVN/Git 外部检出与纯缓存目录不展开。未选择时保留既有人用台账范围；禁读路径始终排除。
"""
from __future__ import annotations

import argparse
import bisect
import collections
from contextlib import closing, contextmanager, suppress
import hashlib
import json
import os
import re
import sqlite3
import stat as stat_mode
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import asset_cache as cache
from asset_cache import DB_NAME, DERIVED_FILES, GRAPH_EXPORT_NAME, LAST_NAME, LOCK_NAME
import asset_graph
import asset_policy
import private_paths
from asset_policy import AssetError
from i18n_orchestrator import _  # noqa: E402

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

PROFILE = Path(".agents/moe.sakanano.agent-pack/project.json")
SYNONYMS = Path(".agents/moe.sakanano.agent-pack/asset-synonyms.json")
ASSET_SCHEMA_VERSION = 3  # v2 registries are disposable. Never migrate old rows into a new policy.
# 生成的派生视图（Dashboard 等）在开头带此标记，不作为引用来源。
DERIVED_MARKER = "<!-- derived:"

SKIP_NAMES = {".DS_Store", ".gitkeep", ".localized", "Thumbs.db", "desktop.ini"}
SKIP_DIRS = {"__pycache__", "node_modules", ".git", ".svn", ".hg", ".venv", ".obsidian", ".idea", ".vscode"}
# 目录里出现这些标记时视为嵌套的外部检出，整体不登记。
EXTERNAL_MARKERS = (".svn", ".git")
CACHE_DIR_RE = re.compile(r"^(\.cache|cache|.*[-_]cache(?:[-_].*)?)$", re.IGNORECASE)
# 被 .gitignore 排除的文件只在属于业务文档、表格或压缩包时登记（仅元数据）。
BUSINESS_EXT = {".xlsx", ".xls", ".csv", ".zip", ".7z", ".rar", ".tar", ".gz", ".tgz",
                ".docx", ".doc", ".pptx", ".ppt", ".pdf", ".numbers", ".pages"}
# 凭据、密钥、证书：无论是否入库都不登记。
DENY_NAME_RE = re.compile(r"(?i)(credential|password|passwd|secret|token|cookie|\.env|id_rsa|id_ed25519|"
                          r"private[-_]?key)")
DENY_EXT = {".pem", ".key", ".p12", ".pfx", ".cer", ".crt", ".mobileprovision", ".keystore", ".jks"}
# macOS iCloud 未下载文件（st_flags 的 SF_DATALESS）：不读内容、不算哈希，避免触发下载。
SF_DATALESS = 0x40000000
HASH_LIMIT = 200 * 1024 * 1024
TEXT_EXT = {".md", ".csv", ".txt", ".json", ".jsonl", ".html", ".htm", ".py", ".yaml", ".yml", ".sql"}
CONTENT_LIMIT = 1024 * 1024
DECLARED_KEYS = ("deliverables", "evidence")
STATUS_ORDER = {"active": 0, "waiting": 1, "captured": 2, "suspended": 3, "done": 4, "abandoned": 5}
ROLE_SCORE = {"deliverable": 2, "draft": 1, "source": -1, "process": -1, "image": -2, "case-record": -1}

MD_LINK = re.compile(r"\]\((<[^>]+>|[^)\n]+)\)")
WIKI = re.compile(r"\[\[([^\]\n|#]+)(?:#[^\]\n|]*)?(?:\|[^\]\n]*)?\]\]")
TICK = re.compile(r"`([^`\n]{3,300})`")
# 只匹配正文里的 Case 编号；路径片段（前后带 /）由路径解析处理。
CASE_ID = re.compile(r"(?<![/\w-])CASE-\d{8}-\d{3}(?:-[a-z0-9]+)*(?![/\w])")
LEGACY_TASK = re.compile(r"\btasks/(\d{8}-[\w.\-]+)")

CREATE_SQL = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE containers (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
    sensitivity TEXT NOT NULL, goal TEXT NOT NULL, tags TEXT NOT NULL, aliases TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE files (
    path TEXT PRIMARY KEY, name TEXT NOT NULL, ext TEXT NOT NULL, container TEXT NOT NULL,
    container_kind TEXT NOT NULL, role TEXT NOT NULL, size INTEGER NOT NULL,
    sensitivity TEXT NOT NULL, mtime_ns INTEGER NOT NULL, sha256 TEXT, git_state TEXT NOT NULL, git_dirty INTEGER NOT NULL,
    last_commit TEXT, dataless INTEGER NOT NULL, title TEXT NOT NULL, family TEXT NOT NULL, dates TEXT NOT NULL
);
CREATE TABLE edges (src TEXT NOT NULL, dst TEXT NOT NULL, type TEXT NOT NULL, raw TEXT NOT NULL,
                    PRIMARY KEY (src, dst));
CREATE TABLE broken (src TEXT NOT NULL, raw TEXT NOT NULL, type TEXT NOT NULL, class TEXT NOT NULL,
                     PRIMARY KEY (src, raw));
CREATE INDEX files_family ON files(family);
CREATE INDEX files_container ON files(container);
CREATE INDEX edges_dst ON edges(dst);
"""


def _iso(seconds: float | None) -> str | None:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(seconds)) if seconds else None


def _now() -> str:
    return _iso(time.time()) or ""


# ---------------------------------------------------------------- project

def project_root(start: Path | None, explicit: bool) -> Path:
    """Locate the nearest Profile without needing to parse it."""
    base = (start or Path.cwd()).expanduser().resolve()
    if not explicit:
        for candidate in (base, *base.parents):
            if (candidate / PROFILE).is_file():
                return candidate
    return base


def cache_location(root: Path, *, legacy: bool = False) -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    # Older WF readers accept any list with a path, without checking the ledger.
    # Keep the entire cache generation separate, including the lock and export.
    key = asset_policy.key(root)
    directory = base / "agenthelm/assets" / (key if legacy else f"v{ASSET_SCHEMA_VERSION}-{key}")
    if not base.is_absolute() or ".." in base.parts or directory.is_relative_to(root):
        raise AssetError(_("缓存目录不能位于项目内（检查 XDG_CACHE_HOME）"), "state-inside-project")
    for parent in (*reversed(directory.parents), directory):
        # macOS exposes temporary homes below these system aliases.
        if sys.platform == "darwin" and str(parent) in ("/tmp", "/var"):
            continue
        if parent.is_symlink():
            raise AssetError(_("缓存路径不能是符号链接：{0}").format(parent.name), "symlink")
    if directory.resolve().is_relative_to(root):
        raise AssetError(_("缓存目录不能位于项目内（检查 XDG_CACHE_HOME）"), "state-inside-project")
    return directory


class Project:
    """Scan layout from the Project Profile; every field is optional."""

    def __init__(self, root: Path, *, static_check: bool = False) -> None:
        self.static_check = static_check  # Dashboard graph reads may neither run Git nor discard derived files.
        self.checked_index: dict | None = None
        self.root = root.expanduser().resolve()
        if not self.root.is_dir():
            raise AssetError(_("项目目录不存在：{0}").format(root), "project-missing")
        profile_path = self.root / PROFILE
        if _unsafe_path(self.root, PROFILE.as_posix()):
            raise AssetError(_("项目配置路径不可读取"), "profile-invalid")
        self.profile_found = profile_path.is_file()
        if not self.profile_found and profile_path.exists():
            raise AssetError(_("项目配置路径不可读取"), "profile-invalid")
        profile: dict = {}
        if self.profile_found:
            try:
                profile = private_paths.read_config(profile_path)
            except (OSError, ValueError) as exc:
                raise AssetError(_("Project Profile 无法解析：{0}").format(exc), "profile-invalid") from exc
        try:
            self.boundary = private_paths.IndexBoundary(profile)
            for section in ("memory", "sop"):
                config = profile.get(section, {})
                if not isinstance(config, dict):
                    raise ValueError
                if "root" in config:
                    value = config["root"]
                    if (not private_paths.clean(value) or value != value.strip() or not value.isprintable()
                            or ".." in Path(value).parts or "\\" in value):
                        raise ValueError
        except (ValueError, AttributeError) as exc:
            raise AssetError(_("禁读路径声明无效，已停止扫描"), "profile-invalid") from exc
        self.public_boundary = None  # Only a verified inventory can authorize project labels.
        self.profile = profile
        work = profile.get("work")
        work = work if isinstance(work, dict) else {}
        case = work.get("case") if isinstance(work.get("case"), dict) else {}
        assets = work.get("assets") if isinstance(work.get("assets"), dict) else {}
        # A project-owned memory store must not be reintroduced through an enclosing asset root.
        memory = profile.get("memory")
        if isinstance(memory, dict) and memory.get("provider", "project-orchestrator") != "project-orchestrator":
            owned = private_paths.clean(memory.get("root") or "memory")
            if not owned:
                raise AssetError(_("禁读路径声明无效，已停止扫描"), "profile-invalid")
            self.boundary.deny(owned)
        state = case.get("state")
        if isinstance(state, dict) and (index := private_paths.clean(state.get("index"))):
            self.boundary.deny(index)
        self.case_root = self._relative(case.get("root") or "cases", "work.case.root")
        self.id_pattern = None
        if "id_pattern" in case:
            pattern = case["id_pattern"]
            try:
                if not isinstance(pattern, str) or not 0 < len(pattern) <= 256:
                    raise ValueError
                self.id_pattern = re.compile(pattern)
                if self.id_pattern.fullmatch(""):
                    raise ValueError
            except (ValueError, re.error, OverflowError) as exc:
                raise AssetError(_("work.case.id_pattern 必须是匹配非空编号的有效正则"), "profile-invalid") from exc
        extra = assets.get("roots") or []
        if not isinstance(extra, list) or not all(isinstance(item, str) for item in extra):
            raise AssetError(_("work.assets.roots 必须是字符串列表"), "profile-invalid")
        roots = [self.case_root]
        for value in extra:
            relative = self._relative(value, "work.assets.roots")
            if relative not in roots:
                roots.append(relative)
        for first in roots:
            for second in roots:
                if first != second and second.startswith(first + "/"):
                    raise AssetError(_("扫描根互相嵌套：{0} 与 {1}").format(first, second), "profile-invalid")
        self.roots = roots

    @classmethod
    def discover(cls, start: Path | None, explicit: bool) -> "Project":
        return cls(project_root(start, explicit))

    def _relative(self, value: Any, label: str) -> str:
        if not isinstance(value, str):
            raise AssetError(_("{0} 必须是项目内相对路径").format(label), "profile-invalid")
        relative = Path(value)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts or "\x00" in value:
            raise AssetError(_("{0} 必须是项目内相对路径").format(label), "profile-invalid")
        if self.boundary.blocks(relative.as_posix()):
            return relative.as_posix()
        current = self.root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise AssetError(_("{0} 不能经过符号链接").format(label), "symlink")
        return relative.as_posix()

    def state_dir(self, create: bool = False) -> Path:
        """Return the location only. Consumers must validate before using any cached data."""
        return self._cache_dir(create)

    def _cache_dir(self, create: bool = False) -> Path:
        directory = cache_location(self.root)
        if create and self.static_check:
            raise AssetError(_("图查询参数无效，请查看 --help"), "invalid-request")
        if create:
            with cache_write(self.root, directory, create=True):
                pass
        for name in (DB_NAME, LOCK_NAME, *DERIVED_FILES):
            path = directory / name
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not cache.owned(info):
                raise AssetError(_("缓存路径不能是符号链接：{0}").format(path.name), "symlink")
        return directory

    def synonyms(self) -> list[list[str]]:
        path = self.root / SYNONYMS
        if self.boundary.blocks(SYNONYMS.as_posix()) or _unsafe_path(self.root, SYNONYMS.as_posix()) or not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AssetError(_("同义词文件无法解析：{0}").format(exc), "synonyms-invalid") from exc
        groups = data.get("groups") if isinstance(data, dict) else None
        if not isinstance(groups, list):
            raise AssetError(_("同义词文件需要 groups 列表"), "synonyms-invalid")
        return [[str(word).lower() for word in group if str(word).strip()]
                for group in groups if isinstance(group, list) and len(group) > 1]

    def container_of(self, rel: str) -> tuple[str, str, str]:
        """(container id, kind, role) for a project-relative path."""
        for root in self.roots:
            if not rel.startswith(root + "/"):
                continue
            inner = rel[len(root) + 1:].split("/")
            if len(inner) < 2:
                return root, "other", "other"
            if root == self.case_root:
                return inner[0], "case", _role_of(inner[1:])
            return f"{root}/{inner[0]}", "project", "project-file"
        return rel.split("/", 1)[0], "other", "other"


def _role_of(parts: list[str]) -> str:
    """Role inside a Case, following the case-workspace layout."""
    if parts == ["CASE.md"]:
        return "case-record"
    top = parts[0]
    if top == "docs":
        sub = parts[1] if len(parts) > 2 else ""
        return {"drafts": "draft", "refs": "source", "images": "image"}.get(sub, "deliverable")
    return {"refs": "source", "data": "data", "images": "image", "scripts": "script",
            ".agent-doc": "process", "work-items": "work-item"}.get(top, "other")


def parse_frontmatter(text: str) -> dict:
    """Tolerant top-level reader (scalars and one-level lists); project Schemas vary."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    data: dict[str, Any] = {}
    key = None
    for line in text[3:end].splitlines():
        match = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2).strip()
            if value.startswith("[") and value.endswith("]"):
                try:
                    items = json.loads(value)
                except ValueError:
                    items = [item.strip().strip("'\"") for item in value[1:-1].split(",")]
                data[key] = [item for item in items if isinstance(item, str) and item]
            else:
                data[key] = value.strip('"') if value else []
            continue
        match = re.match(r"^\s+-\s+(.*)$", line)
        if match and key is not None:
            if not isinstance(data.get(key), list):
                data[key] = []
            data[key].append(match.group(1).strip().strip('"'))
    return data


# ---------------------------------------------------------------- titles, dates, versions

_TITLE_H1 = re.compile(r"(?m)^#\s+(.+?)\s*$")
_TITLE_HTML = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
_DATE_FULL = (
    re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})[-_./](\d{1,2})[-_./](\d{1,2})(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?"),
)
_DATE_MD = (
    re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?"),
    re.compile(r"(?<![\d.])(\d{1,2})[./](\d{1,2})(?![\d.])"),
    re.compile(r"(?<!\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"),
)
_VERSION_TOKEN = re.compile(
    r"(?i)[-_ ]?(v\d+(?:\.\d+)*|final|draft|web|test\d*|copy|终稿|定稿|草稿|评审稿|讨论稿|副本|\(\d+\))"
)
_TRAILING_DATE = re.compile(r"[-_ ]*\d{8,10}$")


def read_title(path: Path, ext: str) -> str:
    """Best-effort document title; cheap, bounded read, never raises."""
    if ext not in (".md", ".html", ".htm"):
        return ""
    try:
        with open(path, "rb") as handle:
            head = handle.read(16384).decode("utf-8", "replace")
    except OSError:
        return ""
    if ext == ".md":
        front = parse_frontmatter(head)
        if isinstance(front.get("title"), str) and front["title"]:
            return front["title"][:200]
        body = head
        if head.startswith("---"):
            end = head.find("\n---", 3)
            body = head[end + 4:] if end > 0 else head
        match = _TITLE_H1.search(body)
        return match.group(1)[:200] if match else ""
    match = _TITLE_HTML.search(head)
    return re.sub(r"\s+", " ", match.group(1)).strip()[:200] if match else ""


def extract_dates(*texts: str) -> str:
    """Normalized date tokens: ``yyyymmdd`` when the year is known, plus ``mmdd``."""
    found = set()
    for text in texts:
        if not text:
            continue
        for pattern in _DATE_FULL:
            for match in pattern.finditer(text):
                month, day = int(match.group(2)), int(match.group(3))
                if 1 <= month <= 12 and 1 <= day <= 31:
                    found.add(f"{match.group(1)}{month:02d}{day:02d}")
                    found.add(f"{month:02d}{day:02d}")
        for pattern in _DATE_MD:
            for match in pattern.finditer(text):
                month, day = int(match.group(1)), int(match.group(2))
                if 1 <= month <= 12 and 1 <= day <= 31:
                    found.add(f"{month:02d}{day:02d}")
    return " ".join(sorted(found))


def family_key(container: str, name: str) -> str:
    """Files that differ only by version, draft marker or trailing date share a family."""
    stem, ext = os.path.splitext(name)
    stem = _VERSION_TOKEN.sub("", stem)
    stem = _TRAILING_DATE.sub("", stem).strip(" -_") or stem
    return f"{container}|{stem.lower()}{ext.lower()}"


def version_rank(name: str) -> tuple:
    """Explicit vN and a trailing date outrank mtime, which sync clients rewrite."""
    stem = os.path.splitext(name)[0]
    match = re.search(r"(?i)v(\d+(?:\.\d+)*)", stem)
    numbers = tuple(int(part) for part in match.group(1).split(".")) if match else ()
    date = re.search(r"(\d{8,10})$", stem)
    return numbers, int(date.group(1)) if date else 0


def parse_query(terms: list[str]) -> tuple[list[str], list[tuple[str | None, str]]]:
    """Split free text into (text terms, [(year or None, 'mmdd')])."""
    text = " ".join(terms)
    dates: list[tuple[str | None, str]] = []
    for pattern in _DATE_FULL:
        for match in pattern.finditer(text):
            month, day = int(match.group(2)), int(match.group(3))
            if 1 <= month <= 12 and 1 <= day <= 31:
                dates.append((match.group(1), f"{month:02d}{day:02d}"))
        text = pattern.sub(" ", text)
    for pattern in _DATE_MD:
        for match in pattern.finditer(text):
            month, day = int(match.group(1)), int(match.group(2))
            if 1 <= month <= 12 and 1 <= day <= 31:
                dates.append((None, f"{month:02d}{day:02d}"))
        text = pattern.sub(" ", text)
    return [term for term in text.split() if term], dates


def expand_terms(terms: list[str], groups: list[list[str]]) -> list[list[str]]:
    """Each term splits into known synonym words plus leftovers; each part gains its alternatives."""
    keys = sorted({word for group in groups for word in group}, key=len, reverse=True)
    out = []
    for term in terms:
        lowered = term.lower()
        parts: list[str] = []
        rest = lowered
        while rest:
            for key in keys:
                if rest.startswith(key):
                    parts.append(key)
                    rest = rest[len(key):]
                    break
            else:
                # Unknown characters glue together into one sub-term.
                if parts and parts[-1] not in keys:
                    parts[-1] += rest[0]
                else:
                    parts.append(rest[0])
                rest = rest[1:]
        if not any(part in keys for part in parts):
            parts = [lowered]
        for part in parts:
            alternatives = {part}
            for group in groups:
                if part in group:
                    alternatives.update(group)
            out.append(sorted(alternatives))
    return out


# ---------------------------------------------------------------- scanning

def _unsafe_path(root: Path, rel: str) -> bool:
    current = root
    for part in Path(rel).parts:
        if part.casefold().endswith(".icloud"):
            return True
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if _unsafe_entry(info):
            return True
    return False


def _unsafe_entry(info: os.stat_result) -> bool:
    if stat_mode.S_ISDIR(info.st_mode):
        return _is_dataless(info)
    return not stat_mode.S_ISREG(info.st_mode) or info.st_nlink != 1 or _is_dataless(info)


class Inventory:
    """One bounded pass shared by freshness checks, the ledger and its projections."""

    def __init__(self, project: Project, mode: str):
        self.project = project
        self.mode = mode
        self.boundary = project.boundary
        self.levels = {}
        self.fronts = {}
        self.skipped = []
        self.denied = 0
        self.files = {}
        self.checkouts = []
        self.counts = collections.Counter()
        self.case_levels = {}
        self.evidence = []
        self.records = {}
        self.labels_verified = True
        self.builtins = {}
        for kind, default in (("memory", "memory"), ("sop", "sops")):
            config = project.profile.get(kind, {})
            if not isinstance(config, dict):
                continue
            base = config.get("root") or default
            if (not isinstance(base, str) or "\x00" in base or not Path(base).parts
                    or Path(base).is_absolute() or ".." in Path(base).parts):
                continue
            base = Path(base).as_posix()
            if not self.boundary.blocks(base):
                self.builtins[kind] = base
        policy = [ASSET_SCHEMA_VERSION, asset_policy.RULES, asset_graph.RELATIONS, mode, str(project.root),
                  project.roots, sorted(self.boundary.denied),
                  project.profile.get("work"), project.profile.get("privacy"),
                  project.profile.get("memory"), project.profile.get("sop")]
        self.policy = hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()
        for rel in project.roots:
            self.walk(rel)
        # Recognize records in every mode, but only an explicit choice adds roots.
        if mode != "legacy":
            roots = tuple(private_paths.index_key(rel) + "/" for rel in project.roots)
            for kind, base in self.builtins.items():
                if not (private_paths.index_key(base) + "/").startswith(roots):
                    self.walk(base, kind)
        self.classify_documents()
        if mode == "exclude":
            # An otherwise shared filename can itself quote an excluded ID.
            for rel in list(self.files):
                if self.boundary.sensitive_source(rel):
                    self.files.pop(rel)
                    self.records.pop(rel, None)
                    self.levels.pop(rel)
                    self.block(rel)
        # Changes to a blocked destination also invalidate old broken links.
        self.policy = hashlib.sha256((self.policy + self.boundary.signature()).encode()).hexdigest()
        self.fingerprint = self.signature(self.files)

    def signature(self, paths) -> str:
        digest = hashlib.sha256(self.policy.encode())
        for rel in sorted(paths):
            info = self.files[rel]
            digest.update(f"{rel}\0{info.st_size}\0{info.st_mtime_ns}\0{info.st_ctime_ns}\0{self.levels[rel]}\n".encode())
        return digest.hexdigest()

    def block(self, rel: str) -> None:
        self.boundary.deny(rel)

    def accept(self, rel: str, level: str) -> bool:
        if level != "shared":
            self.counts[level] += 1
            if self.mode == "exclude":
                self.block(rel)
                return False
        return True

    def case(self, rel: str) -> bool:
        record = rel + "/CASE.md"
        path = self.project.root / record
        if self.boundary.blocks(record) or _unsafe_path(self.project.root, record):
            self.boundary.mask(Path(rel).name)
            self.block(rel)
            return False
        level, header = asset_policy.classify(path, "unknown") if path.is_file() else ("unknown", "")
        if not self.accept(rel, level):
            self.boundary.mask(Path(rel).name)
            return False
        self.case_levels[rel] = level
        self.fronts[record] = parse_frontmatter(header)
        return True

    def record_kind(self, directory: str, name: str) -> str:
        parent = private_paths.index_key(directory)
        filename = name.casefold()
        if (filename.startswith("mem-") and filename.endswith(".md")
                and parent == private_paths.index_key(self.builtins.get("memory", ""))):
            return "memory"
        if (filename == "sop.md" and "sop" in self.builtins
                and parent.rpartition("/")[0] == private_paths.index_key(self.builtins["sop"])):
            return "sop"
        return ""

    def walk(self, base: str, provider: str = "") -> None:
        root = self.project.root
        if self.boundary.blocks(base) or _unsafe_path(root, base):
            self.block(base)
            return
        stack = [base]
        while stack:
            rel = stack.pop()
            try:
                with os.scandir(root / rel) as stream:
                    entries = sorted(stream, key=lambda entry: entry.name)
            except OSError:
                continue
            if any(entry.name in EXTERNAL_MARKERS for entry in entries):
                self.checkouts.append(rel)
                self.block(rel)
                continue
            owner = self.project.container_of(rel + "/_")[0]
            inherited = self.case_levels.get(self.project.case_root + "/" + owner, "shared")
            for entry in entries:
                name = entry.name
                child = rel + "/" + name
                if name.casefold().endswith(".icloud"):
                    self.block(child)
                    original = name[:-len(".icloud")].removeprefix(".")
                    self.boundary.mask(original)
                    self.boundary.mask(Path(original).stem)
                    continue
                if provider == "memory" and not (name.startswith("MEM-") and name.endswith(".md")):
                    continue
                if provider == "sop" and rel != base and name != "SOP.md":
                    continue
                if self.boundary.blocks(child):
                    if rel == self.project.case_root:
                        self.boundary.mask(name)
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    self.block(child)
                    continue
                if _unsafe_entry(info):
                    if _is_dataless(info):
                        self.boundary.mask(Path(name).stem)
                    self.block(child)
                    continue
                if stat_mode.S_ISDIR(info.st_mode):
                    if provider == "memory" or (provider == "sop" and rel != base):
                        continue
                    if name in SKIP_DIRS:
                        continue
                    if rel == self.project.case_root and not self.case(child):
                        continue
                    if CACHE_DIR_RE.match(name):
                        self.skipped.append({"reason": "cache", "path": child})
                        continue
                    stack.append(child)
                    continue
                if name in SKIP_NAMES or name.endswith(".pyc"):
                    continue
                ext = Path(name).suffix.lower()
                if DENY_NAME_RE.search(name) or ext in DENY_EXT:
                    self.denied += 1
                    self.block(child)
                    continue
                record = self.record_kind(rel, name)
                if provider and (record != provider or child in self.files):
                    continue
                if record:
                    self.records[child] = record
                self.levels[child] = inherited
                self.files[child] = info

    def classify_documents(self) -> None:
        # Never open an ignored Markdown file just to classify its header.
        docs = [p for p in self.files if p.lower().endswith(".md") and p not in self.fronts]
        ignored = _ignored_paths(self.project, docs)
        for rel in docs:
            if rel in ignored:
                self.block(rel)
            else:
                inherited = self.levels[rel]
                default = "unknown" if rel in self.records else inherited
                level, header = asset_policy.classify(self.project.root / rel, default)
                if inherited != "shared" and level == "shared":
                    level = "conflict"
                front = None
                if level != "shared" and rel in self.records:
                    front = parse_frontmatter(header)
                    # Classification can discard a bad header. The tolerant reader
                    # can also overwrite a duplicate ID or leave quoting intact.
                    # Check before exclusion removes the record from the inventory.
                    ids = re.findall(r"""(?im)^[ \t]*['"]?id['"]?[ \t]*:""", header)
                    identity = front.get("id")
                    if (level in ("malformed", "conflict") or len(ids) > 1 or
                            (ids and (not isinstance(identity, str) or not re.fullmatch(r"[\w.-]+", identity)))):
                        self.labels_verified = False
                    if self.mode == "exclude":
                        asset_graph.mask_record(self.boundary, rel, self.records[rel], front)
                if self.accept(rel, level):
                    self.fronts[rel] = front if front is not None else parse_frontmatter(header)
                    self.levels[rel] = level
                    continue
            self.files.pop(rel)
            self.records.pop(rel, None)
            self.levels.pop(rel)

    def label_boundary(self):
        return asset_graph.public_boundary(self) if self.labels_verified else None

    def sensitive_text(self, text: str) -> bool:
        return self.boundary.sensitive_text(text)

    def shared_target(self, raw, candidates, registered):
        """A masked name can still have one literal, already registered shared target.
        Never stat a candidate, consult aliases, guess a suffix or store a broken link here.
        """
        if (not raw or len(raw) > 260 or raw.startswith(("/", "~")) or ".." in raw.split("/")
                or any(c in raw for c in "#%:\\") or any(self.boundary.blocks(p) for p in candidates)):
            return None
        matches = {p for p in candidates if p in registered}
        if len(matches) == 1:
            path, = matches
            if self.levels.get(path) == "shared" and not self.boundary.sensitive_source(path):
                return path
        return None


def listing_fingerprint(project: Project) -> tuple[str, int]:
    inventory = Inventory(Project(project.root, static_check=project.static_check), collection_mode(project.root))
    return inventory.fingerprint, len(inventory.files)


def _git(root: Path, *args: str, input_bytes: bytes | None = None) -> bytes | None:
    """git output, or None when git is missing or the project is not a work tree."""
    try:
        result = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false",
                                 "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.allow=never", *args],
                                cwd=root, input=input_bytes, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0",
                                                                "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
                                capture_output=True, check=False, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode in (0, 1) else None


def _git_allowed(project: Project) -> bool:
    if any(".git" in Path(item).parts or Path(item).name in (".gitignore", ".gitattributes")
           for item in project.boundary.denied):
        return False
    return any((base / ".git").exists() for base in (project.root, *project.root.parents))


def _ignored_paths(project: Project, paths: list[str]) -> set[str]:
    if not paths or not _git_allowed(project):
        return set()
    if project.static_check:
        raise AssetError(_("无法离线核对 Git 忽略规则"), "git-required")
    output = _git(project.root, "check-ignore", "--stdin", "-z", input_bytes="\0".join(paths).encode("utf-8"))
    return {item for item in (output or b"").decode("utf-8", "replace").split("\0") if item}


def _git_state(project: Project, paths: list[str]) -> tuple[bool, dict, dict, set, set]:
    root = project.root
    if not paths or not _git_allowed(project):
        return False, {}, {}, set(), set()
    inside = _git(root, "rev-parse", "--is-inside-work-tree")
    if not inside or inside.strip() != b"true":
        return False, {}, {}, set(), set()
    # Literal candidates only. git status refreshes unrelated index entries and may run clean filters.
    roots = [":(literal)" + path for path in paths]
    # log and diff print paths from the repository top; the project may be a subdirectory.
    prefix = (_git(root, "rev-parse", "--show-prefix") or b"").decode("utf-8", "replace").strip()
    tracked = {}
    for entry in (_git(root, "ls-files", "--stage", "-z", "--", *roots) or b"").split(b"\0"):
        head, sep, name = entry.partition(b"\t")
        if sep:
            tracked[name.decode("utf-8", "replace")] = head.split()[1].decode("ascii")
    last: dict[str, int] = {}
    stamp = None
    log = _git(root, "log", "--no-ext-diff", "--no-textconv", "--no-show-signature",
               "--format=@%ct", "--name-only", "--", *roots)
    for line in (log or b"").decode("utf-8", "replace").splitlines():
        if line.startswith("@") and line[1:].isdigit():
            stamp = int(line[1:])
        elif line.startswith(prefix) and line[len(prefix):] not in last and stamp is not None:
            last[line[len(prefix):]] = stamp
    dirty = set()
    for record in (_git(root, "diff", "--cached", "--no-ext-diff", "--name-only", "-z", "--", *roots)
                   or b"").split(b"\0"):
        path = record.decode("utf-8", "replace")
        if path.startswith(prefix):
            dirty.add(path[len(prefix):])
    candidates = [path for path in paths if path not in tracked]
    ignored = _ignored_paths(project, candidates)
    return True, tracked, last, dirty, ignored


def _ignored_dir(root: Path, relative: str) -> bool:
    return bool(_git(root, "check-ignore", "--", relative + "/"))


def _checkout_roots(project: Project, checkouts: list[str]) -> set[str]:
    """Top-most git-ignored ancestor of each nested checkout, never above its scan root."""
    found = set()
    if not _git_allowed(project):
        return set(checkouts)
    for directory in checkouts:
        current = directory
        while True:
            parent = os.path.dirname(current)
            if not parent or parent in project.roots or not _ignored_dir(project.root, parent):
                break
            current = parent
        found.add(current)
    return found


def _is_dataless(stat: os.stat_result) -> bool:
    return sys.platform == "darwin" and bool(getattr(stat, "st_flags", 0) & SF_DATALESS)


def _hashes(path: Path, size: int, blob: str | None) -> tuple[str, bool]:
    digest = hashlib.sha256()
    git = hashlib.new("sha256" if len(blob or "") == 64 else "sha1", usedforsecurity=False) if blob else None
    if git:
        git.update(f"blob {size}\0".encode())
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
            if git:
                git.update(chunk)
    return digest.hexdigest(), bool(git and git.hexdigest() != blob)


def _load_containers(inventory: Inventory, files: dict) -> dict[str, dict]:
    containers = {}
    for rel, level in sorted(inventory.case_levels.items()):
        record = rel + "/CASE.md"
        if record not in files:
            continue
        cid = rel.rsplit("/", 1)[1]
        front = inventory.fronts[record]

        def text(key: str, default: str = "") -> str:
            value = front.get(key)
            return value if isinstance(value, str) and value and not inventory.sensitive_text(value) else default

        def as_list(key: str) -> list:
            value = front.get(key)
            return [v for v in value if not inventory.sensitive_text(v)] if isinstance(value, list) else []

        containers[cid] = {
            "graph_id": text("id") if inventory.project.id_pattern and inventory.project.id_pattern.fullmatch(text("id")) else cid,
            "id": cid, "kind": "case", "title": text("title"), "status": text("status"),
            "sensitivity": level, "goal": text("goal"), "tags": as_list("tags"),
            "aliases": as_list("aliases"), "legacy_ids": as_list("legacy_ids"), "updated_at": text("updated_at"),
        }
    return containers


def scan(project: Project, previous: dict | None = None, *, inventory: Inventory | None = None) -> dict:
    """Build in memory. The legacy previous parameter is accepted but old hashes are not trusted across policies."""
    inventory = inventory or Inventory(Project(project.root), collection_mode(project.root))
    project = inventory.project
    root = project.root
    skipped = inventory.skipped
    checkouts = inventory.checkouts
    raw = sorted(inventory.files.items())
    external = _checkout_roots(project, checkouts)
    for directory in sorted(external):
        inventory.block(directory)
        skipped.append({"reason": "external-checkout", "path": directory})
    if external:
        raw = [(rel, stat) for rel, stat in raw if not any(rel.startswith(item + "/") for item in external)]
    has_git, tracked, last_commit, dirty, ignored = _git_state(project, [rel for rel, _stat in raw])

    files = {}
    denied = inventory.denied
    for rel, stat in raw:
        name = rel.rsplit("/", 1)[-1]
        ext = Path(name).suffix.lower()
        if not has_git:
            git_state = "none"
        elif rel in ignored:
            git_state = "ignored"
            if ext not in BUSINESS_EXT:
                continue
        elif rel in tracked:
            git_state = "tracked"
        else:
            git_state = "untracked"
        if rel in inventory.records and not any(rel.startswith(base + "/") for base in project.roots):
            continue  # graph-only inputs must not expand wf/find
        container, kind, role = project.container_of(rel)
        dataless = _is_dataless(stat)
        digest = None
        if not dataless and git_state != "ignored" and stat.st_size <= HASH_LIMIT:
            try:
                digest, changed = _hashes(root / rel, stat.st_size, tracked.get(rel) if has_git else None)
                if changed:
                    dirty.add(rel)
            except OSError:
                digest = None
        title = "" if dataless else read_title(root / rel, ext)
        if inventory.sensitive_text(title):
            title = ""
        files[rel] = {
            "sensitivity": inventory.levels[rel], "path": rel, "name": name, "ext": ext,
            "container": container, "container_kind": kind, "role": role,
            "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest, "git_state": git_state,
            "git_dirty": 1 if rel in dirty else 0, "last_commit": _iso(last_commit.get(rel)),
            "dataless": 1 if dataless else 0, "title": title, "family": family_key(container, name),
            "dates": extract_dates(name, title),
        }
    for rel in ignored:
        inventory.records.pop(rel, None)
    containers = _load_containers(inventory, files)
    for item in files.values():
        if item["container_kind"] == "project" and item["container"] not in containers:
            containers[item["container"]] = {
                "id": item["container"], "kind": "project", "title": item["container"].split("/")[-1],
                "status": "", "sensitivity": "shared", "goal": "", "tags": [], "aliases": [],
                "legacy_ids": [], "updated_at": "",
            }
    edges, broken = _extract_edges(inventory, files, containers)
    return {"inventory": inventory, "files": files, "containers": containers, "edges": edges, "broken": broken,
            "skipped": skipped, "denied": denied, "git": has_git}


def _prefixes(project: Project) -> tuple[str, ...]:
    """Bare path mentions are recognised when they start at a top-level project directory."""
    names = set(project.roots)
    try:
        names.update(entry.name for entry in os.scandir(project.root)
                     if not project.boundary.blocks(entry.name) and entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."))
    except OSError:
        pass
    return tuple(sorted(name + "/" for name in names))


def _extract_edges(inventory: Inventory, files: dict, containers: dict) -> tuple[dict, dict]:
    project = inventory.project
    root, case_root = project.root, project.case_root
    prefixes = _prefixes(project)
    bare = re.compile(r"(?<![\w/.])((?:" + "|".join(re.escape(prefix) for prefix in prefixes)
                      + r")[^\s`\"'<>)\]|，。；、]+)") if prefixes else None
    directories = set()
    for rel in files:
        parent = os.path.dirname(rel)
        while parent:
            directories.add(parent)
            parent = os.path.dirname(parent)
    by_base: dict[str, list[str]] = collections.defaultdict(list)
    for rel in files:
        by_base[os.path.basename(rel)].append(rel)
        if rel.endswith(".md"):
            by_base[os.path.basename(rel)[:-3]].append(rel)
    sorted_paths = sorted(files)
    legacy = {str(legacy_id): f"{case_root}/{cid}/CASE.md"
              for cid, item in containers.items() for legacy_id in item.get("legacy_ids", [])}
    case_ids = sorted(cid for cid, item in containers.items() if item["kind"] == "case")

    declared_ids = {item["graph_id"]: cid for cid, item in containers.items() if item["kind"] == "case"}
    matcher = CASE_ID
    if project.id_pattern:
        # Evaluate project patterns only against IDs, never arbitrary document bodies.
        valid = sorted((name for name in declared_ids if project.id_pattern.fullmatch(name)), key=lambda k: (-len(k), k))
        matcher = re.compile(r"(?<![/\w-])(?:" + "|".join(map(re.escape, valid)) + r")(?![/\w-])") if valid else None

    def exists_any(rel: str) -> str | None:
        if rel in files:
            return rel
        if rel in directories:
            # A bare top-level directory carries no locating value.
            return rel + "/" if "/" in rel else None
        if (rel != "." and not rel.startswith("../") and not any(rel.startswith(r + "/") for r in project.roots)
                and (root / rel).exists()):
            return rel
        return None

    def prefix_unique(candidate: str) -> str | None:
        if len(candidate) < 12:
            return None
        index = bisect.bisect_left(sorted_paths, candidate)
        hits = []
        while index < len(sorted_paths) and sorted_paths[index].startswith(candidate):
            hits.append(sorted_paths[index])
            if len(hits) > 1:
                return None
            index += 1
        return hits[0] if hits else None

    inferred = set()

    def resolve(raw: str, src: str, mode: str) -> tuple[str | None, bool | None]:
        masked = inventory.sensitive_text(raw)
        original = raw
        raw = unquote(raw.strip().strip("<>")).strip().split("#", 1)[0].rstrip(".,:;)")
        if not raw or "\x00" in raw or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw) or raw.startswith(("/", "~")) or len(raw) > 260:
            return None, None if masked else False
        candidates = [os.path.normpath(os.path.join(os.path.dirname(src), raw))]
        if "/" in raw:
            candidates.append(os.path.normpath(raw))
        parts = src.split("/")
        depth = len(case_root.split("/"))
        if src.startswith(case_root + "/") and len(parts) > depth + 1:
            candidates.append(os.path.normpath("/".join(parts[:depth + 1]) + "/" + raw))
        if masked:
            hit = inventory.shared_target(original, candidates, files) if raw == original else None
            return (hit, True) if hit else (None, None)
        if mode == "wiki":
            candidates += [candidate + ".md" for candidate in candidates if not candidate.endswith(".md")]
        candidates = [candidate for candidate in candidates if not candidate.startswith("..")]
        if any(project.boundary.blocks(c) or ("\x00" in c) or (c not in files and _unsafe_path(root, c))
               for c in candidates):
            return None, None
        for candidate in candidates:
            hit = exists_any(candidate)
            if hit:
                return hit, True
        if mode != "wiki":
            for candidate in candidates:
                hit = prefix_unique(candidate)
                if hit:
                    inferred.add((src, hit, raw))
                    return hit, True
        if mode == "wiki":
            base = os.path.basename(raw)
            options = by_base.get(base) or by_base.get(base + ".md") or []
            if len(options) == 1:
                inferred.add((src, options[0], raw))
                return options[0], True
        looks = "/" in raw and (raw.startswith(prefixes) or "." in os.path.basename(raw))
        return None, looks

    edges: dict[tuple[str, str], tuple[str, str]] = {}
    broken: dict[tuple[str, str], str] = {}

    def add_edge(src: str, dst: str, kind: str, raw: str) -> None:
        if dst.rstrip("/") != src:
            inventory.evidence.append((src, dst, kind, raw, (src, dst, raw) in inferred))
            edges.setdefault((src, dst), (kind, raw))

    sources = [rel for rel, item in files.items() if item["ext"] == ".md" and item["size"] < 2_000_000
               and not item["dataless"] and item["git_state"] != "ignored"]
    for src in sources:
        try:
            text = (root / src).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if DERIVED_MARKER in text[:600]:
            continue
        seen = set()
        if src.startswith(case_root + "/") and src.endswith("/CASE.md") and src.count("/") == case_root.count("/") + 2:
            front = parse_frontmatter(text)
            for key in DECLARED_KEYS:
                values = front.get(key)
                for value in values if isinstance(values, list) else []:
                    dst, looks = resolve(value, src, "path")
                    if dst:
                        add_edge(src, dst, "declared:" + key, value)
                    elif looks:
                        broken.setdefault((src, value), "declared:" + key)
                    seen.add(value)
        for match in MD_LINK.finditer(text):
            dst, looks = resolve(match.group(1), src, "link")
            if dst:
                add_edge(src, dst, "link", match.group(1))
            elif looks and match.group(1) not in seen:
                broken.setdefault((src, match.group(1)), "link")
        for match in WIKI.finditer(text):
            dst, _kind = resolve(match.group(1), src, "wiki")
            if dst:
                add_edge(src, dst, "wikilink", match.group(1))
            elif _kind is not None and not (inventory.mode == "exclude" and "/" not in match.group(1)):
                # A bare unresolved wiki title could identify a pruned private document.
                broken.setdefault((src, match.group(1)), "wikilink")
        for match in TICK.finditer(text):
            raw = match.group(1)
            if raw in seen or (" " in raw.strip() and not raw.startswith(prefixes)):
                continue
            if "/" not in raw and not re.search(r"\.\w{1,5}$", raw):
                continue
            dst, looks = resolve(raw, src, "path")
            if dst:
                add_edge(src, dst, "mention", raw)
            elif looks and raw.startswith(prefixes):
                broken.setdefault((src, raw), "mention")
        for match in bare.finditer(text) if bare else ():
            raw = match.group(1).rstrip(".,:;")
            if "*" in raw or raw.endswith("/"):
                continue
            dst, looks = resolve(raw, src, "path")
            if dst:
                add_edge(src, dst, "mention", raw)
            elif looks:
                broken.setdefault((src, raw), "mention")
        for match in matcher.finditer(text) if matcher else ():
            value = match.group(0)
            hits = [declared_ids[value]] if value in declared_ids else [cid for cid in case_ids if cid.startswith(value + "-")]
            if len(hits) == 1:
                add_edge(src, f"{case_root}/{hits[0]}/CASE.md", "case-id", match.group(0))
        for match in LEGACY_TASK.finditer(text):
            target = legacy.get(match.group(1))
            if target:
                add_edge(src, target, "legacy-id", match.group(0))
                for key in [key for key in broken if key[0] == src and key[1].startswith(match.group(0))]:
                    del broken[key]
    return edges, broken


def classify_broken(raw: str, kind: str, prefixes: tuple[str, ...] = ()) -> str:
    if re.match(r"^tasks/\d{8}", raw):
        return "legacy-task-id"
    if kind.startswith("declared") and (
            (" " in raw.strip() and not raw.startswith(prefixes)) or "：" in raw or "http" in raw):
        return "prose-not-path"
    if kind == "wikilink" and "/" not in raw and "." not in raw:
        return "wikilink-topic"
    return "real-broken"


# ---------------------------------------------------------------- storage

class _Lock:
    """Exclusive rebuild lock; advisory where the platform offers it."""

    def __init__(self, path: Path, *, create: bool = False) -> None:
        self.path = path
        self.create = create
        self.fd: int | None = None

    def __enter__(self) -> "_Lock":
        flags = os.O_RDWR | (os.O_CREAT | os.O_EXCL if self.create else 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            self.fd = os.open(self.path, flags, 0o600)
        except OSError as exc:
            raise AssetError(_("无法打开台账锁：{0}").format(exc), "state-lock") from exc
        try:
            if fcntl is not None:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                msvcrt.locking(self.fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            os.close(self.fd)
            self.fd = None
            raise AssetError(_("台账正在被另一个进程重建，请稍后重试"), "index-locked") from exc
        return self

    def __exit__(self, *_: Any) -> None:
        if self.fd is not None:
            os.close(self.fd)  # closing releases flock / msvcrt locks
            self.fd = None


def number_scope(root: Path, roots: list[str], database: Path, *, with_choice=True) -> str:
    """Reproduce the issuance scope using only the Profile, root and cache metadata."""
    info = root.stat()
    db = database.lstat()
    identity = [str(root), info.st_dev, info.st_ino, roots, ASSET_SCHEMA_VERSION,
                db.st_dev, db.st_ino, db.st_mtime_ns, db.st_size]
    digest = hashlib.sha256(json.dumps(identity).encode())
    if with_choice:
        with suppress(FileNotFoundError):
            choice = asset_policy.choice_path(root).lstat()
            digest.update(f"choice:{choice.st_dev}:{choice.st_ino}:{choice.st_ctime_ns}".encode())
    if _unsafe_path(root, PROFILE.as_posix()):
        raise AssetError(_("索引可能过期：重新查找一次"), "stale")
    profile = root / PROFILE
    if profile.is_file():
        info = profile.lstat()
        if not stat_mode.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise AssetError(_("索引可能过期：重新查找一次"), "stale")
        digest.update(f"{info.st_dev}:{info.st_ino}:{info.st_ctime_ns}".encode())
        digest.update(cache.read_verified(profile, cache.stamp(info)))
    return digest.hexdigest()


@contextmanager
def cache_write(root: Path, state: Path, *, legacy=False, create=False, details=None):
    cache.require(cache_location(root, legacy=legacy) == state)
    fresh = create and not os.path.lexists(state)
    if fresh:
        cache.require(not any(os.path.lexists(p / ".git") for p in state.parents))
        state.mkdir(parents=True, mode=0o700)
    try:
        guard = cache.Guard(root, state, legacy=legacy)
        try:
            guard.validate(fresh=fresh, number_scope=number_scope)
        finally:
            # A v3 ledger adds its HTML target during validation, even on refusal.
            if details is not None:
                details.update({n: "unverified" if f else "absent" for n, f in guard.files.items()})
        if details is not None:
            details.update(guard.outcomes())
    except (OSError, sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
        raise cache.unsafe() from exc
    new = guard.files[LOCK_NAME] is None
    cache.require(create or (not new and guard.version is not None))
    guard.check()
    with _Lock(state / LOCK_NAME, create=new) as lock:
        if new:
            guard.created(lock.fd)
        else:
            cache.require(cache.stamp(os.fstat(lock.fd)) == guard.files[LOCK_NAME])
        guard.check()
        yield guard


def _write_database(path: Path, registry: dict, fingerprint: str, project: Project, guard: cache.Guard) -> None:
    prefixes = _prefixes(project)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".assets.")
    temporary = Path(name)
    original = os.fstat(fd)
    os.close(fd)
    connection = None
    try:
        connection = sqlite3.connect(temporary)
        connection.executescript(CREATE_SQL)
        connection.execute(f"PRAGMA user_version = {ASSET_SCHEMA_VERSION}")
        inventory = registry["inventory"]
        meta = {"cache_owner": guard.database_owner(original),
                "ledger_signature": inventory.signature(registry["files"]),
                "policy": inventory.policy, "private_mode": inventory.mode,
                "classification": json.dumps(inventory.counts, sort_keys=True),
                "schema_version": str(ASSET_SCHEMA_VERSION), "built_at": _now(), "fingerprint": fingerprint,
                "project": str(project.root),
                "roots": json.dumps([r for r in project.roots if not project.boundary.blocks(r)], ensure_ascii=False),
                "file_count": str(len(registry["files"])), "edge_count": str(len(registry["edges"])),
                "denied": str(registry["denied"]), "git": "1" if registry["git"] else "0",
                "skipped": json.dumps(registry["skipped"], ensure_ascii=False)}
        connection.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
        connection.executemany(
            "INSERT INTO containers VALUES (?,?,?,?,?,?,?,?,?)",
            [(item["id"], item["kind"], item["title"], item["status"], item["sensitivity"], item["goal"],
              json.dumps(item["tags"], ensure_ascii=False), json.dumps(item["aliases"], ensure_ascii=False),
              item["updated_at"]) for item in registry["containers"].values()])
        connection.executemany(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(item["path"], item["name"], item["ext"], item["container"], item["container_kind"], item["role"],
              item["size"], item["sensitivity"], item["mtime_ns"], item["sha256"], item["git_state"], item["git_dirty"],
              item["last_commit"], item["dataless"], item["title"], item["family"], item["dates"])
             for item in registry["files"].values()])
        connection.executemany("INSERT INTO edges VALUES (?,?,?,?)",
                               [(src, dst, kind, raw) for (src, dst), (kind, raw) in registry["edges"].items()])
        connection.executemany("INSERT INTO broken VALUES (?,?,?,?)",
                               [(src, raw, kind, classify_broken(raw, kind, prefixes))
                                for (src, raw), kind in registry["broken"].items()])
        asset_graph.build(connection, registry)
        connection.commit()
        connection.close()
        connection = None
        guard.check()
        cache.require(os.path.samestat(original, temporary.lstat()))
        os.replace(temporary, path)
        cache.require(os.path.samestat(original, path.lstat()))
    finally:
        if connection is not None:
            connection.close()
        with suppress(FileNotFoundError):
            if os.path.samestat(original, temporary.lstat()):
                temporary.unlink()


def _open_raw(project: Project) -> sqlite3.Connection:
    path = project._cache_dir() / DB_NAME
    if not path.is_file():
        raise AssetError(_("台账尚未建立，先运行 rebuild（或去掉 --no-refresh）"), "index-missing")
    connection = None
    try:
        if any(os.path.lexists(path.parent / name) for name in cache.SIDECARS):
            raise AssetError(_("台账已失效，请重新构建"), "index-stale")
        connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.row_factory = sqlite3.Row
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error as exc:
        if connection is not None:
            connection.close()
        raise AssetError(_("台账无法读取，请运行 rebuild --force"), "index-corrupt") from exc
    if version != ASSET_SCHEMA_VERSION:
        connection.close()
        raise AssetError(_("台账格式与当前工具不一致，请运行 rebuild --force"), "index-incompatible")
    return connection


def _meta(connection: sqlite3.Connection) -> dict:
    return {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM meta")}


def _meta_for(project: Project) -> dict:
    try:
        connection = _open_raw(project)
        try:
            return _meta(connection)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise AssetError(_("台账无法读取，请运行 rebuild --force"), "index-corrupt") from exc


def _invalidate_views(state: Path, guard: cache.Guard, *, retire: int | None = None) -> None:
    cache.require(state == guard.state == cache_location(guard.root, legacy=guard.legacy))
    names = DERIVED_FILES
    if retire is not None:
        names = (LAST_NAME, DB_NAME) if retire == 2 else (*DERIVED_FILES, DB_NAME)
    guard.remove(names)


def discard_stale(start: Path | None, *, legacy: bool = False, details=None) -> str:
    """Retire a verified bundle under its existing lock. Never create state here."""
    guard = None
    try:
        root = project_root(start, explicit=start is not None)
        cache.require(root.is_dir())
        state = cache_location(root, legacy=legacy)
        try:
            state.lstat()
        except FileNotFoundError:
            return "absent"
        cache.private_directory(state)
        if not any(os.path.lexists(state / name) for name in (DB_NAME, LAST_NAME)):
            return "unverified" if os.path.lexists(state / GRAPH_EXPORT_NAME) else "absent"
        with cache_write(root, state, legacy=legacy, details=details) as guard:
            cache.require(legacy or guard.version == ASSET_SCHEMA_VERSION)
            _invalidate_views(state, guard, retire=guard.version if legacy else None)
            guard.check()
            cache.require(all(guard.files[name] is None for name in guard.names
                              if name != LOCK_NAME and (legacy or name != DB_NAME)))
            if details is not None:
                details.update(guard.outcomes())
                cache.require(all(value in ("removed", "absent") for name, value in details.items()
                                  if name != LOCK_NAME))
                cache.require(details[LOCK_NAME] == "preserved")
            return "retired"
    except (AssetError, OSError, RuntimeError, ValueError, sqlite3.Error):
        if details is not None and guard:
            details.update(guard.outcomes())
        return "partial" if guard and guard.removed else "unverified"


def collection_mode(root: Path) -> str:
    """An unprefixed development ledger is evidence of consent, never a source of results."""
    mode = asset_policy.choice(root)
    if mode != "legacy" or os.path.lexists(cache_location(root) / DB_NAME):
        return mode
    try:
        state = cache_location(root, legacy=True)
        db = state / DB_NAME
        try:
            original = db.lstat()
        except FileNotFoundError:
            return mode
        if (not cache.owned(original) or state.lstat().st_mode & 0o077 or _is_dataless(original)
                or any(os.path.lexists(state / (DB_NAME + suffix)) for suffix in ("-wal", "-shm", "-journal"))):
            raise ValueError
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            if conn.execute("PRAGMA user_version").fetchone()[0] == 2:
                return mode
            rows = conn.execute("SELECT key,value FROM meta WHERE key IN ('project','private_mode')").fetchall()
            meta = dict(rows)
            if len(meta) == len(rows) and meta.get("project"):
                if meta["project"] != str(root) or meta.get("private_mode") == "legacy":
                    return mode
    except (OSError, ValueError, sqlite3.Error, RuntimeError, AssetError):
        pass
    raise AssetError(_("项目的收录选择已丢失，请显式选择后重建"), "choice-missing")


def _check_choice(mode: str, meta: dict) -> None:
    if mode == "legacy" and meta.get("private_mode") in asset_policy.MODES:
        raise AssetError(_("项目的收录选择已丢失，请显式选择后重建"), "choice-missing")


def rebuild(project: Project, force: bool = False, *, private_mode: str | None = None) -> dict:
    if project.static_check:
        raise AssetError(_("图查询参数无效，请查看 --help"), "invalid-request")
    try:
        try:
            current = Project(project.root)
            if private_mode is None:
                collection_mode(project.root)
        except (AssetError, OSError, ValueError, RuntimeError):
            discard_stale(project.root)
            raise
        state = current._cache_dir()
        with cache_write(current.root, state, create=True) as guard:
            result = _rebuild(current, force, private_mode, guard)
            if private_mode is not None:
                # Confirm the new generation under its lock before retiring anything.
                check = status(current)
                if (check.get("status") != "fresh" or check.get("private_mode") != private_mode
                        or check.get("fingerprint") != result["fingerprint"]):
                    raise AssetError(_("重建后索引读回不一致"), "index-stale")
                guard.check()
                files = {}
                result["legacy_cache"] = discard_stale(current.root, legacy=True, details=files)
                result["legacy_files"] = files
            return result
    except (AssetError, OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        error = exc if isinstance(exc, AssetError) else AssetError(
            _("台账重建失败，请检查缓存目录和项目权限"), "index-build")
        if private_mode is not None:
            error = build_failure(error)
        if error is exc:
            raise
        raise error from exc


def build_failure(error):
    failed = AssetError(str(error) + " " + _("未执行旧版缓存清理。"), error.code)
    failed.migration = {"legacy_cache": "not-run", "legacy_files": {}}
    return failed


def _rebuild(project: Project, force: bool, private_mode: str | None, guard: cache.Guard) -> dict:
    state = guard.state
    meta = guard.meta
    try:
        mode = collection_mode(project.root) if private_mode is None else asset_policy.choice(project.root, private_mode)
        _check_choice(mode, meta)
        inventory = Inventory(project, mode)
    except (AssetError, OSError, ValueError, RuntimeError):
        _invalidate_views(state, guard)
        raise
    result = {"ok": True, "private_mode": mode, "state_dir": str(state),
              "classification": dict(inventory.counts)}
    if (not force and "cache_owner" in meta and meta.get("private_mode") == mode
            and meta.get("fingerprint") == inventory.fingerprint):
        guard.check()
        return dict(result, action="no-op", file_count=int(meta["file_count"]), built_at=meta["built_at"],
                    fingerprint=inventory.fingerprint, search_backend=meta["search_backend"])
    _invalidate_views(state, guard)
    registry = scan(project, inventory=inventory)
    _write_database(state / DB_NAME, registry, inventory.fingerprint, project, guard)
    fresh = _meta_for(project)
    cache.require(fresh.get("cache_owner") == guard.database_owner((state / DB_NAME).lstat())
                  and fresh.get("fingerprint") == inventory.fingerprint and fresh.get("private_mode") == mode)
    guard.files[DB_NAME] = cache.file_stamp(state / DB_NAME)
    guard.check()
    return dict(result, action="rebuilt", fingerprint=inventory.fingerprint, search_backend=fresh["search_backend"],
                file_count=len(registry["files"]), edge_count=len(registry["edges"]),
                broken_count=len(registry["broken"]), denied=registry["denied"], built_at=fresh["built_at"])


def status(project: Project, *, on_verified=None) -> dict:
    """Expose a verified public boundary to a local display consumer without another scan."""
    project = Project(project.root, static_check=project.static_check)
    try:
        mode = collection_mode(project.root)
    except AssetError as exc:
        if exc.code != "choice-missing":
            raise
        return {"ok": True, "status": exc.code, "project": str(project.root), "private_mode": "invalid",
                "state_dir": str(project._cache_dir()), "roots": [], "profile": "found" if project.profile_found else "missing"}
    base = {"ok": True, "project": str(project.root), "profile": "found" if project.profile_found else "missing",
            "private_mode": mode, "roots": [r for r in project.roots if not project.boundary.blocks(r)],
            "state_dir": str(project._cache_dir())}
    try:
        meta = _meta_for(project)
    except AssetError as exc:
        return {**base, "status": exc.code.replace("index-", "")}
    if mode == "legacy" and meta.get("private_mode") in asset_policy.MODES:
        return {**base, "status": "choice-missing"}
    inventory = Inventory(project, mode)
    if meta.get("fingerprint") != inventory.fingerprint:
        return {**base, "status": "stale"}
    if on_verified is not None:
        on_verified(project, inventory.label_boundary())
    return {**base, "status": "fresh", "classification": dict(inventory.counts),
            "file_count": int(meta["file_count"]), "edge_count": int(meta["edge_count"]),
            "fingerprint": meta["fingerprint"], "search_backend": meta["search_backend"],
            "built_at": meta["built_at"], "current_file_count": len(inventory.files)}


def _connect(project: Project, refresh: bool, *, strict: bool = False) -> sqlite3.Connection:
    project.public_boundary = None
    if project.static_check:
        project.checked_index = None
        if refresh or not strict:
            raise AssetError(_("图查询参数无效，请查看 --help"), "invalid-request")
    if refresh:
        rebuild(project)
    current = Project(project.root, static_check=project.static_check)
    connection = _open_raw(current)
    try:
        meta = _meta(connection)
        mode = asset_policy.choice(current.root)
        _check_choice(mode, meta)
        if project.static_check:
            if current.profile != project.profile or mode != meta.get("private_mode"):
                raise AssetError(_("台账已失效，请重新构建"), "index-stale")
            if meta.get("git") != "0" or _git_allowed(current):
                raise AssetError(_("无法离线核对 Git 忽略规则"), "git-required")
        inventory = Inventory(current, mode)
        project.boundary = inventory.boundary
        if meta.get("fingerprint") != inventory.fingerprint:
            # Old --no-refresh permits newly added files to remain invisible. Never
            # accept a changed/deleted row, policy, or graph snapshot via that path.
            if not strict and not refresh and inventory.mode == "legacy" and meta.get("policy") == inventory.policy:
                paths = {row[0] for row in connection.execute("SELECT path FROM files")}
                if paths <= inventory.files.keys() and inventory.signature(paths) == meta.get("ledger_signature"):
                    return connection
            raise AssetError(_("台账已失效，请重新构建"), "index-stale")
        if project.static_check:
            if any(level not in ("shared", "private", "local-only") for level in inventory.levels.values()):
                raise AssetError(_("图索引不可用，请检查配置和台账状态"), "unknown-scope")
            visible = connection.execute("SELECT count(*) FROM files WHERE sensitivity='shared'").fetchone()[0]
            project.checked_index = {"status": "fresh", "built_at": meta["built_at"], "file_count": visible}
        if strict:
            project.public_boundary = inventory.label_boundary()
        return connection
    except BaseException:
        connection.close()
        raise


def validate_result_paths(project: Project, paths) -> None:
    """Recheck a pending WF batch before it may even stat its files."""
    connection = _connect(project, refresh=False, strict=True)
    try:
        if any(not connection.execute("SELECT 1 FROM files WHERE path=?", (path,)).fetchone() for path in paths):
            raise AssetError(_("索引可能过期：重新查找一次"), "stale")
    finally:
        connection.close()


def graph_snapshot(project: Project, *, refresh: bool = True, include_private: bool = False,
                   terms: tuple[str, ...] = (), synonyms: bool = False, **filters) -> dict:
    """B2/B3 read boundary. Never hand a raw SQLite handle to a renderer."""
    connection = _connect(project, refresh, strict=True)
    try:
        alternatives = None
        if synonyms and terms:
            words = [word for term in ([terms] if isinstance(terms, str) else terms) for word in term.split()]
            alternatives = expand_terms(words, project.synonyms())
            if len(alternatives) > 32 or sum(map(len, alternatives)) > 128 or any(
                    len(word) > 256 for group in alternatives for word in group):
                raise AssetError(_("查询词或同义词过多"), "invalid-request")
        return asset_graph.snapshot(connection, _meta(connection), include_private, terms,
                                    alternatives=alternatives, **filters)
    finally:
        connection.close()


# ---------------------------------------------------------------- queries

def _containers(connection: sqlite3.Connection) -> dict[str, dict]:
    return {row["id"]: dict(row) for row in connection.execute("SELECT * FROM containers")}


def _row_info(row: sqlite3.Row, info: dict, inbound: collections.Counter) -> dict:
    container = info.get(row["container"], {})
    return {"path": row["path"], "name": row["name"], "title": row["title"], "role": row["role"],
            "container": row["container"], "container_kind": row["container_kind"],
            "case_title": container.get("title", ""), "status": container.get("status", ""),
            "sensitivity": row["sensitivity"],
            "modified": _iso(row["mtime_ns"] / 1e9), "size": row["size"],
            "git": row["git_state"] + ("+dirty" if row["git_dirty"] else ""),
            "dataless": bool(row["dataless"]), "referenced_by": inbound.get(row["path"], 0)}


def _group_families(rows: list, info: dict, inbound: collections.Counter, limit: int) -> tuple[list, int]:
    """rows: [(score, mtime_ns, row)] -> family groups, best first; the newest version leads each group."""
    groups: dict[str, list] = collections.OrderedDict()
    for score, mtime, row in rows:
        groups.setdefault(row["family"], []).append((score, mtime, row))
    out = []
    for members in groups.values():
        members.sort(key=lambda member: (version_rank(member[2]["name"]), member[1]), reverse=True)
        head = _row_info(members[0][2], info, inbound)
        head["versions"] = [{"path": member[2]["path"], "name": member[2]["name"],
                             "modified": _iso(member[1] / 1e9), "git": member[2]["git_state"]}
                            for member in members[1:]]
        out.append((max(member[0] for member in members), members[0][1], head))
    out.sort(key=lambda group: (group[0], group[1]), reverse=True)
    return [group[2] for group in out[:limit]], len(out)


def _inbound_counts(connection: sqlite3.Connection) -> collections.Counter:
    return collections.Counter(row[0] for row in connection.execute("SELECT dst FROM edges"))


def find(project: Project, terms: list[str], *, kind: str | None = None, ext: str | None = None,
         container: str | None = None, content: bool = False, limit: int = 10, refresh: bool = True) -> dict:
    connection = _connect(project, refresh)
    try:
        info, inbound = _containers(connection), _inbound_counts(connection)
        text_terms, query_dates = parse_query(terms)
        expanded = expand_terms(text_terms, project.synonyms())
        ext_value = ("." + ext.lstrip(".").lower()) if ext else None
        scored = []
        for row in connection.execute("SELECT * FROM files"):
            if (kind and row["role"] != kind) or (ext_value and row["ext"] != ext_value):
                continue
            if container and container.lower() not in row["container"].lower():
                continue
            if query_dates:
                file_dates = set(row["dates"].split())
                if not any((year + md in file_dates) if year else (md in file_dates) for year, md in query_dates):
                    continue
            owner = info.get(row["container"], {})
            name, title = row["name"].lower(), row["title"].lower()
            head = " ".join([name, title, row["path"].lower()])
            meta = " ".join([owner.get("title", ""), owner.get("goal", ""), owner.get("tags", ""),
                             owner.get("aliases", "")]).lower()
            score, hit, body = 0, True, None
            for alternatives in expanded:
                if any(word in name or word in title for word in alternatives):
                    score += 5
                elif any(word in head for word in alternatives):
                    score += 3
                elif any(word in meta for word in alternatives):
                    score += 1
                elif content and row["ext"] in TEXT_EXT and row["size"] <= CONTENT_LIMIT \
                        and not row["dataless"] and row["git_state"] != "ignored":
                    if body is None:
                        if project.boundary.blocks(row["path"]) or _unsafe_path(project.root, row["path"]):
                            hit = False
                            break
                        try:
                            body = (project.root / row["path"]).read_text(encoding="utf-8", errors="replace").lower()
                            body = "\n".join(line for line in body.splitlines()
                                             if not project.boundary.sensitive_text(line))
                        except OSError:
                            body = ""
                    if any(word in body for word in alternatives):
                        score += 2
                    else:
                        hit = False
                else:
                    hit = False
                if not hit:
                    break
            if not hit:
                continue
            score += (4 if query_dates else 0) + ROLE_SCORE.get(row["role"], 0)
            score += {"active": 2, "waiting": 1}.get(owner.get("status", ""), 0)
            scored.append((score, row["mtime_ns"], row))
        groups, total = _group_families(scored, info, inbound, limit)
        return {"ok": True, "total": total, "files": len(scored), "returned": len(groups), "results": groups,
                "query": {"terms": text_terms, "dates": [f"{year or '*'}-{md}" for year, md in query_dates]}}
    finally:
        connection.close()


def recent(project: Project, *, limit: int = 15, refresh: bool = True) -> dict:
    connection = _connect(project, refresh)
    try:
        info, inbound = _containers(connection), _inbound_counts(connection)
        rows = connection.execute("SELECT * FROM files WHERE role IN ('deliverable','draft','project-file') "
                                  "ORDER BY mtime_ns DESC LIMIT 400").fetchall()
        groups, _total = _group_families([(0, row["mtime_ns"], row) for row in rows], info, inbound, limit)
        return {"ok": True, "results": groups, "returned": len(groups)}
    finally:
        connection.close()


def cases(project: Project, term: str | None = None, *, limit: int = 30, refresh: bool = True) -> dict:
    connection = _connect(project, refresh)
    try:
        counts = {row[0]: row[1] for row in connection.execute("SELECT container, COUNT(*) FROM files GROUP BY container")}
        groups = project.synonyms()
        rows = []
        for row in connection.execute("SELECT * FROM containers WHERE kind = 'case'"):
            haystack = " ".join([row["id"], row["title"], row["goal"], row["tags"], row["aliases"]]).lower()
            if term:
                words, _dates = parse_query([term])
                if not all(any(word in haystack for word in alternatives)
                           for alternatives in expand_terms(words, groups)):
                    continue
            rows.append({"id": row["id"], "title": row["title"], "status": row["status"],
                         "updated_at": row["updated_at"], "files": counts.get(row["id"], 0)})
        rows.sort(key=lambda item: item["updated_at"], reverse=True)
        rows.sort(key=lambda item: STATUS_ORDER.get(item["status"], 6))
        return {"ok": True, "total": len(rows), "results": rows[:limit]}
    finally:
        connection.close()


def _inbound_rows(connection: sqlite3.Connection, path: str) -> list[dict]:
    out = [{"src": row["src"], "type": row["type"], "via": "file"}
           for row in connection.execute("SELECT src, type FROM edges WHERE dst = ?", (path,))]
    parent = os.path.dirname(path)
    while parent:
        for row in connection.execute("SELECT src, type FROM edges WHERE dst = ?", (parent + "/",)):
            out.append({"src": row["src"], "type": row["type"], "via": "directory:" + parent + "/"})
        parent = os.path.dirname(parent)
    return out


def refs(project: Project, path: str, *, depth: int = 1, refresh: bool = True) -> dict:
    connection = _connect(project, refresh)
    try:
        path = path.strip()
        while path.startswith("./"):
            path = path[2:]
        if not connection.execute("SELECT 1 FROM files WHERE path = ?", (path,)).fetchone() and \
                not connection.execute("SELECT 1 FROM edges WHERE dst = ? OR dst = ?",
                                       (path, path.rstrip("/") + "/")).fetchone():
            raise AssetError(_("台账里没有这个路径：{0}").format(path), "unknown-path")
        outbound = [{"dst": row["dst"], "type": row["type"]}
                    for row in connection.execute("SELECT dst, type FROM edges WHERE src = ? ORDER BY dst", (path,))]
        direct, seen_src = [], set()
        for row in _inbound_rows(connection, path):
            if row["src"] not in seen_src:
                seen_src.add(row["src"])
                direct.append(row)
        layers, seen = [direct], {path} | seen_src
        frontier = [row["src"] for row in direct]
        for _depth in range(max(depth, 1) - 1):
            following = []
            for node in frontier:
                for row in _inbound_rows(connection, node):
                    if row["src"] not in seen:
                        seen.add(row["src"])
                        following.append(row)
            if not following:
                break
            layers.append(following)
            frontier = [row["src"] for row in following]
        owner = connection.execute("SELECT container FROM files WHERE path = ?", (path,)).fetchone()
        affected = sorted({project.container_of(row["src"])[0] for layer in layers for row in layer}
                          - ({owner["container"]} if owner else set()))
        return {"ok": True, "path": path, "outbound": outbound,
                "inbound": [dict(row, depth=index + 1) for index, layer in enumerate(layers) for row in layer],
                "affected_containers": affected}
    finally:
        connection.close()


def check(project: Project, *, limit: int = 50, refresh: bool = True) -> dict:
    connection = _connect(project, refresh)
    try:
        info = _containers(connection)
        files = {row["path"]: dict(row) for row in connection.execute("SELECT * FROM files")}
        edges = [(row["src"], row["dst"], row["type"]) for row in connection.execute("SELECT src, dst, type FROM edges")]
        inbound: dict[str, set] = collections.defaultdict(set)
        declared: dict[str, set] = collections.defaultdict(set)
        reference_dirs = set()
        docs_dir = re.compile(r"^" + re.escape(project.case_root) + r"/[^/]+/docs(/|$)")
        for src, dst, kind in edges:
            inbound[dst.rstrip("/")].add(src)
            if kind.startswith("declared"):
                declared[project.container_of(src)[0]].add(dst.rstrip("/"))
            if dst.endswith("/") and docs_dir.match(dst):
                reference_dirs.add(dst.rstrip("/"))
        tiers: collections.Counter = collections.Counter()
        unclaimed: dict[str, list] = collections.defaultdict(list)
        directory_only: dict[str, list] = collections.defaultdict(list)
        for path, item in files.items():
            if item["container_kind"] != "case" or item["role"] not in ("deliverable", "draft") \
                    or item["name"].startswith("~$"):
                continue
            if path in declared[item["container"]] or any(src != path for src in inbound.get(path, ())):
                tiers["file"] += 1
            elif any(path.startswith(directory + "/") for directory in reference_dirs):
                tiers["directory"] += 1
                directory_only[item["container"]].append(path)
            else:
                tiers["none"] += 1
                unclaimed[item["container"]].append(path)
        broken: dict[str, list] = collections.defaultdict(list)
        for row in connection.execute("SELECT src, raw, type, class FROM broken ORDER BY src, raw"):
            broken[row["class"]].append({"src": row["src"], "raw": row["raw"], "type": row["type"]})
        by_hash: dict[str, list] = collections.defaultdict(list)
        for path, item in files.items():
            if item["sha256"] and item["size"] > 10 * 1024:
                by_hash[item["sha256"]].append(path)
        duplicates = [sorted(paths) for paths in by_hash.values()
                      if len(paths) > 1 and len({files[path]["container"] for path in paths}) > 1]
        upstream_newer = []
        for src, dst, kind in edges:
            source, target = files.get(src), files.get(dst)
            if not source or not target or source["container"] == target["container"] or kind == "case-id":
                continue
            if target["mtime_ns"] > source["mtime_ns"] and target["container_kind"] == source["container_kind"] == "case":
                upstream_newer.append({"src": src, "dst": dst, "dst_modified": _iso(target["mtime_ns"] / 1e9),
                                       "src_modified": _iso(source["mtime_ns"] / 1e9)})
        meta = _meta(connection)
        return {
            "ok": True, "built_at": meta.get("built_at", ""),
            "totals": {"files": len(files), "edges": len(edges), "denied": int(meta.get("denied", 0)),
                       "git": dict(collections.Counter(item["git_state"] for item in files.values()))},
            "claim_tiers": dict(tiers),
            "unclaimed": {key: value[:limit] for key, value in sorted(unclaimed.items())},
            "directory_only": {key: len(value) for key, value in sorted(directory_only.items())},
            "broken": {key: value[:limit] for key, value in broken.items()},
            "broken_counts": {key: len(value) for key, value in broken.items()},
            "duplicates": duplicates[:limit],
            "upstream_newer": upstream_newer[:limit],
            "untracked_new": sorted(path for path, item in files.items() if item["git_state"] == "untracked")[:limit],
            "skipped": json.loads(meta.get("skipped", "[]"))[:limit],
            "case_status": dict(collections.Counter(item["status"] for item in info.values() if item["kind"] == "case")),
        }
    finally:
        connection.close()


# ---------------------------------------------------------------- cli

def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=_("交付物台账：登记 Case 与额外扫描根下的文件，按标题、日期、同义词查找，追踪版本与引用。"))
    result.add_argument("--project", type=Path, default=None)
    result.add_argument("--output", choices=("text", "json"), default="text")
    # The same options are accepted after the subcommand, where people tend to type them.
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--project", type=Path, default=argparse.SUPPRESS)
    shared.add_argument("--output", choices=("text", "json"), default=argparse.SUPPRESS)
    sub = result.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str, refresh: bool = True) -> argparse.ArgumentParser:
        item = sub.add_parser(name, parents=[shared], help=help_text)
        if refresh:
            item.add_argument("--no-refresh", action="store_true", help=_("不先增量重建，直接读现有台账"))
        return item

    build = command("rebuild", _("重建台账（文件清单未变时为 no-op）"), refresh=False)
    build.epilog = _("明确选择范围时会清除可核实的本项目旧版台账与序号。旧版仍可自行重扫源文件。")
    build.add_argument("--force", action="store_true")
    modes = build.add_mutually_exclusive_group()
    modes.add_argument("--index-private", dest="private_mode", action="store_const", const="include",
                       help=_("本项目收录私密资料，仍跳过禁读路径；不授权图查询展开"))
    modes.add_argument("--exclude-private", dest="private_mode", action="store_const", const="exclude",
                       help=_("本项目排除私密和敏感度不明的资料"))
    command("status", _("台账是否最新、位置与扫描根"), refresh=False)
    search = command("find", _("按标题、文件名、日期与同义词查找，同一系列的版本归为一组"))
    search.add_argument("terms", nargs="*")
    search.add_argument("--kind", help=_("角色：deliverable / draft / source / data / image / script / process / project-file"))
    search.add_argument("--ext")
    search.add_argument("--in", dest="container", help=_("限定 Case 或目录（片段匹配）"))
    search.add_argument("--content", action="store_true", help=_("名称不命中时再查文本正文（≤1 MiB）"))
    search.add_argument("--limit", type=int, default=10)
    latest = command("recent", _("最近改动的交付物"))
    latest.add_argument("--limit", type=int, default=15)
    listing = command("cases", _("Case 列表（进行中在前）与各自登记的文件数"))
    listing.add_argument("term", nargs="?")
    listing.add_argument("--limit", type=int, default=30)
    reference = command("refs", _("谁引用它、它引用谁、改动会波及哪些 Case"))
    reference.add_argument("path")
    reference.add_argument("--depth", type=int, default=1)
    inspect = command("check", _("巡检：无人认领的交付物、断链、跨容器重复、上游更新"))
    inspect.add_argument("--limit", type=int, default=50)
    return result


def render_text(command: str, result: dict) -> str:
    if command in ("find", "recent"):
        lines = []
        for index, item in enumerate(result["results"], 1):
            owner = item["case_title"] or item["container"]
            lines.append(f"{index:>2}. {item['title'] or item['name']}  [{owner}] {item['git']}  {item['path']}")
            lines += [_("      版本 {0}  {1}").format(version['name'], version['path']) for version in item["versions"]]
        return "\n".join(lines) or _("没有找到。")
    if command == "cases":
        return "\n".join(_("{0:9} {1}  {2}  ({3} 个文件)").format(item['status'] or '-', item['id'], item['title'], item['files'])
                         for item in result["results"]) or _("没有 Case。")
    if command == "refs":
        lines = [result["path"]]
        lines += [f"  ← {item['src']}" + ("" if item["via"] == "file" else f"  ({item['via']})")
                  for item in result["inbound"]]
        lines += [f"  → {item['dst']}" for item in result["outbound"]]
        if result["affected_containers"]:
            lines.append(_("  改动会波及：") + _("、").join(result["affected_containers"]))
        return "\n".join(lines)
    if command == "check":
        totals, tiers, counts = result["totals"], result["claim_tiers"], result["broken_counts"]
        git = totals["git"]
        lines = [_("文件 {0} · 引用 {1} · 拒绝登记的凭据类文件 {2}").format(totals['files'], totals['edges'], totals['denied']),
                 _("Git：已入库 {0} / 被忽略 {1} / 未提交 {2} / 非 Git {3}").format(git.get('tracked', 0), git.get('ignored', 0), git.get('untracked', 0), git.get('none', 0)),
                 _("交付物：文件级被引用 {0} · 仅目录覆盖 {1} · 无人认领 {2}").format(tiers.get('file', 0), tiers.get('directory', 0), tiers.get('none', 0)),
                 _("断链：{0} · 说明文字 {1} · 旧 Task 路径 {2} · 主题链接 {3}").format(counts.get('real-broken', 0), counts.get('prose-not-path', 0), counts.get('legacy-task-id', 0), counts.get('wikilink-topic', 0))]
        lines += [_("  断链 {0} → {1}").format(item['src'], item['raw']) for item in result["broken"].get("real-broken", [])]
        lines += [_("  无人认领 {0}").format(path) for paths in result["unclaimed"].values() for path in paths]
        lines += [_("  重复 ") + " ≡ ".join(group) for group in result["duplicates"]]
        return "\n".join(lines)
    return json.dumps(result, ensure_ascii=False, indent=2)


def run(project: Project, args: argparse.Namespace) -> dict:
    refresh = not getattr(args, "no_refresh", False)
    if args.command == "rebuild":
        return rebuild(project, force=args.force, private_mode=args.private_mode)
    if args.command == "status":
        return status(project)
    if args.command == "find":
        return find(project, args.terms, kind=args.kind, ext=args.ext, container=args.container,
                    content=args.content, limit=args.limit, refresh=refresh)
    if args.command == "recent":
        return recent(project, limit=args.limit, refresh=refresh)
    if args.command == "cases":
        return cases(project, args.term, limit=args.limit, refresh=refresh)
    if args.command == "refs":
        return refs(project, args.path, depth=args.depth, refresh=refresh)
    return check(project, limit=args.limit, refresh=refresh)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    project = None
    try:
        project = Project.discover(args.project, explicit=args.project is not None)
        result = run(project, args)
    except AssetError as exc:
        if args.command == "rebuild" and project is None:
            discard_stale(args.project)
            if args.private_mode:
                exc = build_failure(exc)
        payload = {"ok": False, "code": exc.code, "error": str(exc), **getattr(exc, "migration", {})}
        if args.output == "json":
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.output == "json"
          else render_text(args.command, result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
