"""私有目录：Profile 的 ``privacy.forbidden_default_reads`` 声明，缺省约定为项目根目录的 ``private/``。

约定（只有两条，其余照常）：
- 读取前须经用户确认——Agent 默认不读，读之前向用户列出要读的路径；
- 内容默认不进入 git——目录里放一个 ``.gitignore``（``*`` 加 ``!.gitignore``），随项目走，不改项目根的 .gitignore。

用到私有目录的 Case 标为 ``sensitivity: private``。本模块只依赖标准库，不依赖 case.py / sop.py，三者可以互相调用。
资料索引使用 IndexBoundary，在遍历和读取前排除禁读路径。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from i18n_orchestrator import _

PROFILE = Path(".agents/moe.sakanano.agent-pack/project.json")
CONVENTION = "private"
IGNORE_FILE = ".gitignore"
# 与 agents-init 新项目生成的 private/.gitignore 相同（tests/test_private_paths_sync.py 核对两处一致）。
IGNORE_TEXT = "# agenthelm: 本目录内容默认不进入 git；读取前须经用户确认。\n*\n!.gitignore\n"
IGNORE_TEXT_EN = "# agenthelm: this directory is kept out of git by default; get the user's confirmation before reading it.\n*\n!.gitignore\n"
GIT_TIMEOUT = 10


def unique_object(pairs: list[tuple[str, Any]]) -> dict:
    """JSON object hook for policy inputs. Never echo untrusted keys or values."""
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError(_("JSON 对象包含重复键"))
    return data


def read_config(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if not isinstance(data, dict):
        raise ValueError(_("JSON 根节点必须是对象：{0}").format(path.name))
    return data


def clean(value: Any) -> str | None:
    """Profile 里的一项规范成项目内相对路径（不带首尾斜杠）；绝对路径、~、含 .. 的返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.startswith(("~", "/")) or re.match(r"^[A-Za-z]:[\\/]", text):
        return None
    normal = os.path.normpath(text)
    if normal in (".", "") or normal.startswith("..") or Path(normal).is_absolute():
        return None
    return Path(normal).as_posix()


def declared(project: Path) -> list[str]:
    """项目的私有路径：Profile 声明的 + 约定的 private/（目录存在时）。"""
    found: list[str] = []
    try:
        data = read_config(project / PROFILE)
    except FileNotFoundError:
        data = {}
    privacy = data.get("privacy") if isinstance(data, dict) else None
    items = privacy.get("forbidden_default_reads") if isinstance(privacy, dict) else None
    for value in items if isinstance(items, list) else []:
        path = clean(value)
        if path and path not in found:
            found.append(path)
    convention = project / CONVENTION
    if CONVENTION not in found and convention.is_dir() and not convention.is_symlink():
        found.append(CONVENTION)
    return found


def relative(project: Path, value: str | Path) -> str | None:
    """项目内的路径（相对或绝对）→ 项目相对路径；在项目外返回 None。"""
    path = Path(str(value)).expanduser()
    if path.is_absolute():
        try:
            return Path(os.path.normpath(path)).relative_to(Path(os.path.normpath(project.resolve()))).as_posix()
        except ValueError:
            try:
                return path.resolve().relative_to(project.resolve()).as_posix()
            except ValueError:
                return None
    return clean(str(value))


def is_private(project: Path, value: str | Path, dirs: list[str] | None = None) -> bool:
    rel = relative(project, value)
    if rel is None:
        return False
    return any(rel == item or rel.startswith(item + "/") for item in (declared(project) if dirs is None else dirs))


def mentions(text: str, dirs: list[str]) -> list[str]:
    """文本里把哪些私有路径当作路径用到了（``private/…``、``./private/…``）。目录要带斜杠；声明的是文件名（带扩展名）时按文件名匹配。"""
    found = []
    for item in dirs:
        is_file = "." in item.rsplit("/", 1)[-1]
        tail = r"(?:/|(?![\w\-]))" if is_file else "/"
        if re.search(r"(?<![\w.\-/])(?:\./)?" + re.escape(item) + tail, text):
            found.append(item)
    return found


def git_state(project: Path, directory: str) -> dict:
    """私有路径是否被 git 忽略、是否已有文件被跟踪。不在 git 仓库或没有 git 时 ignored 为 None。"""
    result: dict[str, Any] = {"dir": directory, "exists": (project / directory).exists(), "ignored": None, "tracked": []}
    probe = f"{directory}/.agenthelm-probe"
    try:
        checked = subprocess.run(["git", "-C", str(project), "check-ignore", "-q", "--", probe],
                                 capture_output=True, check=False, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return result
    if checked.returncode not in (0, 1):
        return result
    result["ignored"] = checked.returncode == 0
    try:
        listed = subprocess.run(["git", "-C", str(project), "ls-files", "-z", "--", directory],
                                capture_output=True, check=False, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return result
    names = [item for item in listed.stdout.decode("utf-8", errors="replace").split("\0") if item]
    result["tracked"] = [name for name in names if name != f"{directory}/{IGNORE_FILE}"]
    return result


def git_path_state(project: Path, rel: str) -> dict:
    """项目内某个路径（文件或目录）本身是否被 git 忽略、是否已有文件被跟踪。

    不在 git 仓库、没有 git、命令失败或超时时 ignored 为 None（调用方按“未知”处理，不报问题）。
    目录用其下的探测路径判断（与 git_state 一致），文件直接判断路径本身。只读，不写任何文件。"""
    result: dict[str, Any] = {"path": rel, "ignored": None, "tracked": []}
    target = project / rel
    probe = f"{rel}/.agenthelm-probe" if target.is_dir() else rel
    try:
        checked = subprocess.run(["git", "-C", str(project), "check-ignore", "-q", "--", probe],
                                 capture_output=True, check=False, timeout=GIT_TIMEOUT)
        if checked.returncode not in (0, 1):
            return result
        listed = subprocess.run(["git", "-C", str(project), "ls-files", "-z", "--", rel],
                                capture_output=True, check=False, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return result
    if listed.returncode != 0:
        return result
    result["tracked"] = [item for item in listed.stdout.decode("utf-8", errors="replace").split("\0") if item]
    result["ignored"] = checked.returncode == 0
    return result


def symlink_escape(project: Path, rel: str) -> tuple[str, str] | None:
    """项目内相对路径的某一级（从项目根之下逐级检查，不含项目根及其祖先）是符号链接且目标在项目外时，
    返回（该级的项目相对路径，解析后的目标）；否则 None。项目根自身或祖先是符号链接（如 macOS 的 /var）不算。"""
    try:
        base = project.resolve()
    except OSError:
        return None
    current = project
    parts: list[str] = []
    for part in Path(rel).parts:
        current = current / part
        parts.append(part)
        if not current.is_symlink():
            continue
        try:
            target = current.resolve()
        except (OSError, RuntimeError):
            return "/".join(parts), ""
        if target != base and base not in target.parents:
            return "/".join(parts), str(target)
    return None


SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".db3")
SQLITE_MAGIC = b"SQLite format 3\x00"


def is_sqlite(project: Path, rel: str, *, read_content: bool = True) -> bool:
    """按扩展名，或（read_content 为真且是普通文件）按文件头判断是否 SQLite 数据库。"""
    if rel.lower().endswith(SQLITE_SUFFIXES):
        return True
    path = project / rel
    if not read_content or path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            return handle.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC
    except OSError:
        return False


def ignore_text(project: Path) -> str:
    """The .gitignore text in the project's file language (Profile ``language``; zh when missing)."""
    try:
        data = read_config(project / PROFILE)
    except (OSError, ValueError):
        data = {}
    return IGNORE_TEXT_EN if isinstance(data, dict) and data.get("language") == "en" else IGNORE_TEXT


def plan_ignore(project: Path, directory: str) -> list[dict]:
    """需要写入的 .gitignore（只在它不存在时创建；已有的从不修改）。"""
    target = project / directory
    if target.exists() and not target.is_dir():
        return []
    path = target / IGNORE_FILE
    return [] if path.exists() else [{"path": path, "content": ignore_text(project), "expect": None}]


def index_key(path: str) -> str:
    """Use conservative matching on case-insensitive and Unicode-normalizing volumes."""
    return unicodedata.normalize("NFC", path.replace("\\", "/")).casefold()


class IndexBoundary:
    """Fail closed for a malformed deny list. Never resolve a candidate through a link."""

    def __init__(self, profile: dict) -> None:
        privacy = profile.get("privacy", {})
        items = privacy.get("forbidden_default_reads", []) if isinstance(privacy, dict) else None
        if not isinstance(items, list):
            raise ValueError
        self.denied = {CONVENTION}
        self._aliases: set[str] = set()
        self._names = None
        for value in items:
            if not isinstance(value, str) or "\0" in value or ".." in value.replace("\\", "/").split("/"):
                raise ValueError
            rel = clean(value.replace("\\", "/"))
            if not rel:
                raise ValueError
            self.denied.add(index_key(rel))

    def deny(self, rel: str) -> None:
        self.denied.add(index_key(rel))
        self._names = None

    def signature(self) -> str:
        return json.dumps([sorted(self.denied), sorted(self._aliases)])

    def copy(self) -> "IndexBoundary":
        other = IndexBoundary({})
        other.denied = self.denied.copy()
        other._aliases = self._aliases.copy()
        return other

    def mask(self, name: str) -> None:
        """Suppress evidence aliases without changing which files can be opened."""
        if name:
            self._aliases.add(index_key(name))
            self._names = None

    def blocks(self, rel: str) -> bool:
        key = index_key(rel).strip("/")
        while key:
            if key in self.denied:
                return True
            key = key.rpartition("/")[0]
        return False

    def sensitive_source(self, path: str) -> bool:
        """Only for an inventoried file, never for a reference or an arbitrary label."""
        return self.blocks(path) or self._sensitive(path, source=True)

    def sensitive_text(self, text: str) -> bool:
        return self._sensitive(text, source=False)

    def _sensitive(self, text: str, *, source: bool) -> bool:
        if not text:
            return False
        if self._names is None:
            # Repeated record filenames are meaningful only with their owner.
            names = {path if path.endswith(("/case.md", "/sop.md")) else path.rsplit("/", 1)[-1]
                     for path in self.denied if path != CONVENTION}
            names.update(self._aliases)
            # A title such as "Private Topic" is ordinary text. Only match the convention as a path.
            # Chinese prose can touch an ID without a space. Keep ASCII identifier
            # continuations intact, e.g. MEM-00012 and MEM-0001-extra.
            alternatives = [re.escape(name) + r"(?![a-z0-9_-])" for name in sorted(names)]
            alternatives.append(re.escape(CONVENTION) + r"(?=/|$)")
            self._names = re.compile(r"(?<![a-z0-9_-])(?:" + "|".join(alternatives) + ")")
        decoded = index_key(unquote(text))
        if re.search(r"\.icloud(?![\w.-])", decoded):
            return True
        match = self._names.search(decoded)
        if not source or not match:
            return bool(match)
        # Full-path denial was checked first. A different owner may use
        # the same directory or filename. Only discount whole components,
        # never encoded text, explicit identifiers or embedded references.
        if unquote(text) != text or "\\" in text:
            return True
        while match:
            start, end = match.span()
            name = match.group()
            if (name in self._aliases or name == CONVENTION or "/" in name
                    or (start and decoded[start - 1] != "/") or (end < len(decoded) and decoded[end] != "/")):
                return True
            # A whole filename match may overlap a restricted ID inside it.
            match = self._names.search(decoded, start + 1)
        return False
