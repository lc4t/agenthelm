"""项目私有的候选收件箱：低摩擦暂存 Agent 在工作中发现的观点，从不写入 OPINION.md、Profile 或锁。

收件箱记录的是“待用户裁决的候选”，不是规则。状态只有五种：pending（待确认）、trial（项目内试行）、
formal（用户已同意转正，正文仍须经 opinion-manager 的完整预览与确认写入）、held（暂缓）、rejected（丢弃）。
暂存（add）无需确认；任何状态变化（decide）都必须带 ``--confirmed``，表示用户已看过候选全文并明确表态。
``formal`` 只表示“用户已批准”，尚未写入 OPINION.md；``adopt`` 把“预览 → 用户确认 → 写入 → 读回 → 置 formal”合成一步确认，
内部只调用 versioned 的 profile / compose / verify（含各自的指纹校验），不另开写入路径。
"""

from __future__ import annotations

import argparse
import difflib
import fcntl
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import tempfile
from argparse import Namespace
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import inbox_text as words
import inbox_relations
import inbox_routes
import versioned
from rule_lines import (GLOBAL_VALUES, RULE_WORDS, candidate_rule, custom_section_lines, is_global,  # noqa: F401
                        localized_global, parse_line, route_problem, rule_qualifiers)


STORE = Path(".opinion") / "inbox.json"
ASK_STATE = Path(".opinion") / "ask-state.json"
MAX_ASK_SESSIONS = 50
STATUSES = ("pending", "trial", "formal", "held", "rejected")
DECIDABLE = ("pending", "trial", "formal", "held", "rejected")
OPEN_STATUSES = ("pending", "trial")
EMPTY = {"schema_version": 1, "candidates": {}}
MAX_TITLE, MAX_TEXT, MAX_QUOTE, MAX_FIELD = 120, 1200, 600, 300
# 本版软必填：缺 trigger / purpose 时 add 仍成功并返回 warnings。置 True 即变为严格拒绝（留给之后的 major）。
STRICT_REQUIRED = False
REQUIRED_FIELDS = ("trigger", "purpose")
OPTIONAL_FIELDS = ("exclude", "relation")
FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS
# 占位词：传入这些值等于没填，一律拒绝（比较前去掉空白与标点并转小写）。
PLACEHOLDERS = frozenset({"所有", "全部", "相关", "一切", "任何", "无", "tbd", "any", "all", "everything", "relevant", "anything", "na", "none"})
RUNTIME = Path(__file__).resolve().with_name("opinion_manager.py")

LANGUAGE = words.DEFAULT_LANGUAGE


class InboxError(ValueError):
    pass


def say(key: str, **fields: Any) -> str:
    return words.text(key, LANGUAGE, **fields)


def fail(key: str, **fields: Any) -> None:
    raise InboxError(say(key, **fields))


def now() -> datetime:
    return datetime.now(UTC)


def stamp(moment: datetime | None = None) -> str:
    return (moment or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def days_since(value: str | None, moment: datetime | None = None) -> float:
    if not value:
        return 0.0
    return max(0.0, ((moment or now()) - parse_stamp(value)).total_seconds() / 86400)


def store_path(root: Path) -> Path:
    for item in (root / ".opinion", root / STORE):
        if item.is_symlink():
            fail("err_symlink", path=item)
    return root / STORE


def git_status(root: Path, target_path: Path = STORE) -> str:
    """只读判断 .opinion 下某个文件（缺省 inbox.json）在 Git 里的状态；从不修改任何文件。"""
    def git(*arguments: str) -> int | None:
        try:
            return subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, check=False, timeout=5).returncode
        except (OSError, subprocess.SubprocessError):
            return None

    target = target_path.as_posix()
    inside = git("rev-parse", "--is-inside-work-tree")
    if inside is None:
        return "unknown"
    if inside != 0:
        return "no-git"
    if git("ls-files", "--error-unmatch", "--", target) == 0:
        return "tracked"
    ignored = git("check-ignore", "-q", "--", target)
    return "ignored" if ignored == 0 else ("not-ignored" if ignored == 1 else "unknown")


def exposure(root: Path) -> dict[str, Any]:
    state = git_status(root)
    result = {"ok": True, "status": "read-only", "git": state, "needs_notice": state != "ignored",
              "message": say("exposure_notice") + say("gap") + say(f"state_{state}")}
    if (root / ASK_STATE).exists() and not (root / ASK_STATE).is_symlink():
        ask = git_status(root, ASK_STATE)
        result["ask_state"] = {"git": ask, "needs_notice": ask != "ignored"}
        result["message"] += say("gap") + say("exposure_ask_state") + say("gap") + say(f"state_{ask}")
    return result


def normalized(title: str, text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", "", f"{title}{text}").lower().encode("utf-8")).hexdigest()


def load(root: Path) -> dict[str, Any]:
    path = store_path(root)
    if not path.exists():
        return json.loads(json.dumps(EMPTY))
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("candidates"), dict):
        fail("err_format", path=path)
    return data


def save(root: Path, data: dict[str, Any]) -> None:
    write_json(store_path(root), data)


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".inbox-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()


class Locked:
    """读改写一致：同一项目的多个会话同时暂存时不丢失。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    def __enter__(self) -> dict[str, Any]:
        directory = store_path(self.root).parent
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / ".inbox.lock"
        if path.is_symlink():
            fail("err_symlink", path=path)
        self.guard = path.open("a")
        try:
            fcntl.flock(self.guard, fcntl.LOCK_EX)
            return load(self.root)
        except BaseException:
            self.guard.close()  # __exit__ is not called if __enter__ fails
            raise

    def __exit__(self, *_: object) -> None:
        fcntl.flock(self.guard, fcntl.LOCK_UN)
        self.guard.close()


def clean(value: str | None, label: str, limit: int, *, required: bool = True) -> str:
    text = (value or "").strip()
    if required and not text:
        fail("err_empty", label=say(label))
    if len(text) > limit:
        fail("err_too_long", label=say(label), limit=limit)
    return text


def field_value(value: str | None, name: str, limit: int = MAX_FIELD) -> str:
    """可选字段：未传入返回空串；传入了就必须有内容且不是占位词（relation 只要求非空）。"""
    if value is None:
        return ""
    text = clean(value, f"label_{name}", limit)
    if name != "relation" and re.sub(r"[\W_]+", "", text.lower()) in PLACEHOLDERS:
        fail("err_placeholder", label=say(f"label_{name}"), value=text)
    return text


def missing_fields(candidate: dict[str, Any]) -> list[str]:
    return [name for name in REQUIRED_FIELDS if not candidate.get(name)]


def route_from_args(args: argparse.Namespace, existing: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """--route-* 参数 -> 路由对象；没有任何 --route-* 参数返回 None（不改变）。revise 时在已有路由上合并。"""
    skill, when, on = (getattr(args, name, None) for name in ("route_skill", "route_when", "route_on"))
    final = bool(getattr(args, "route_final", False))
    if skill is None and when is None and on is None and not final:
        return None
    route = {"when": "before", "final": False, "on": "", **(existing or {})}
    if skill is None and not existing:
        fail("err_route_need_skill")
    if skill is not None:
        route["skill"] = skill.strip()
    if on is not None:
        route["on"] = on.strip()
    if when is not None:
        route["when"] = when
        if when != "after" and not final:
            route["final"] = False
    if final:
        route["final"] = True
        if when is None:
            route["when"] = "after"
    problem = route_problem(route)
    if problem:
        fail(f"err_route_{problem}", value=route.get(problem) or "")
    return {key: route[key] for key in ("skill", "when", "final", "on")}


def tag_vocabulary(root: Path) -> list[str] | None:
    """项目当前生效 Profile 的标签词表；没有锁或没有标签声明为 None。"""
    path = root / "opinion.lock.json"
    if not versioned.safe_path(path).is_file():
        return None
    loading = versioned.read_object(path).get("profile", {}).get("loading")
    return [tag["id"] for tag in loading["tags"]] if isinstance(loading, dict) and isinstance(loading.get("tags"), list) else None


def check_tags(root: Path, tags: list[str]) -> list[str]:
    """候选标签对照词表：规范为排序去重的列表；没有词表或含未知标签都报错并列出有效标签。"""
    vocabulary = tag_vocabulary(root)
    if vocabulary is None:
        fail("err_tag_none")
    unknown = [tag for tag in tags if tag not in vocabulary]
    if unknown:
        fail("err_tag_unknown", value=say("sep").join(unknown), valid=say("sep").join(vocabulary))
    return sorted(set(tags))


def route_warnings(candidate: dict[str, Any], root: Path) -> list[str]:
    if not candidate.get("route"):
        return []
    size = inbox_routes.line_bytes(candidate_rule(candidate, versioned.project_language(root)))
    return [say("warn_route_long", bytes=size, limit=inbox_routes.MAX_LINE_BYTES)] if size > inbox_routes.MAX_LINE_BYTES else []


def next_identity(data: dict[str, Any], moment: datetime) -> str:
    prefix = f"cand-{moment:%Y%m%d}-"
    used = [int(key[len(prefix):]) for key in data["candidates"] if key.startswith(prefix) and key[len(prefix):].isdigit()]
    return f"{prefix}{max(used, default=0) + 1:03d}"


def add(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    title = clean(args.title, "label_title", MAX_TITLE)
    text = clean(args.text, "label_text", MAX_TEXT)
    quote = clean(args.quote, "label_quote", MAX_QUOTE, required=False)
    scopes = [clean(item, "label_scope", MAX_TITLE) for item in args.scope]
    if not scopes:
        fail("err_scope")
    extras = {name: field_value(getattr(args, name, None), name) for name in FIELDS}
    route = route_from_args(args)
    if route:
        extras["route"] = route
    if getattr(args, "tag", None):
        extras["tags"] = check_tags(root, args.tag)
    if is_global(extras["trigger"]) and not quote:
        fail("err_global_quote")
    absent = [name for name in REQUIRED_FIELDS if not extras[name]]
    if absent and STRICT_REQUIRED:
        fail("err_missing_fields", fields=say("sep").join(say(f"label_{name}") for name in absent))
    moment = now()
    first = not store_path(root).exists()
    with Locked(root) as data:
        digest = normalized(title, text)
        for existing in data["candidates"].values():
            if existing["digest"] == digest:
                if args.quote and args.quote.strip() and args.quote.strip() not in existing["quotes"]:
                    existing["quotes"].append(args.quote.strip())
                    existing["updated_at"] = stamp(moment)
                    save(root, data)
                return {"ok": True, "status": "duplicate", "id": existing["id"], "state": existing["status"]}
        identity = next_identity(data, moment)
        data["candidates"][identity] = {
            "id": identity, "title": title, "text": text, "scopes": scopes, "quotes": [quote] if quote else [],
            **extras, "status": "pending", "digest": digest, "client": args.client or "", "session": args.session or "",
            "created_at": stamp(moment), "updated_at": stamp(moment), "last_action_at": stamp(moment),
            "trial_since": None, "presented": 0, "presented_at": None,
            "history": [{"at": stamp(moment), "to": "pending", "note": "captured"}],
        }
        save(root, data)
    result = {"ok": True, "status": "added", "id": identity, "state": "pending", "writes_stable_rules": False,
              "complete": not absent, "warnings": [say("warn_missing_fields", fields=say("sep").join(say(f"label_{name}") for name in absent))] if absent else []}
    result["warnings"] += route_warnings({**extras, "title": title, "text": text, "scopes": scopes}, root)
    result["ask_hint"] = words.text("ask_hint", LANGUAGE, runtime=RUNTIME, project=root, session=words.session_flag(args.session or ""))
    if first:
        notice = exposure(root)
        if notice["needs_notice"]:
            result["notice"] = notice["message"]
    return result


def revise(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """修订候选内容。pending 且从未展示（presented==0）时是 Agent 自己的暂存修正，无需确认；其他状态必须 --confirmed。
    旧值写进 history，摘要重算，与其他候选撞摘要时报错；状态不变。"""
    if len(args.ids) != 1:
        fail("err_revise_one")
    changes: dict[str, Any] = {}
    if args.title is not None:
        changes["title"] = clean(args.title, "label_title", MAX_TITLE)
    if args.text is not None:
        changes["text"] = clean(args.text, "label_text", MAX_TEXT)
    if args.scope:
        changes["scopes"] = [clean(item, "label_scope", MAX_TITLE) for item in args.scope]
    for name in FIELDS:
        if getattr(args, name, None) is not None:
            changes[name] = field_value(getattr(args, name), name)
    if getattr(args, "tag", None) and getattr(args, "tag_clear", False):
        fail("err_tag_clear_exclusive")
    if getattr(args, "tag", None):
        changes["tags"] = check_tags(root, args.tag)
    elif getattr(args, "tag_clear", False):
        changes["tags"] = []
    quote = clean(args.quote, "label_quote", MAX_QUOTE, required=False)
    clearing = bool(getattr(args, "route_clear", False))
    routing = any(getattr(args, name, None) is not None for name in ("route_skill", "route_when", "route_on")) or bool(getattr(args, "route_final", False))
    if clearing and routing:
        fail("err_route_clear_exclusive")
    routing = routing or clearing
    if not changes and not quote and not routing:
        fail("err_revise_nothing")
    moment = now()
    with Locked(root) as data:
        candidate = data["candidates"].get(args.ids[0])
        if candidate is None:
            fail("err_missing", id=args.ids[0])
        if not (candidate["status"] == "pending" and not candidate["presented"]) and not args.confirmed:
            fail("err_revise_confirm", status=candidate["status"])
        if routing:
            changes["route"] = None if clearing else route_from_args(args, candidate.get("route"))
        blank = lambda name: [] if name in ("scopes", "tags") else (None if name == "route" else "")  # noqa: E731
        previous = {name: candidate.get(name, blank(name)) for name, value in changes.items()
                    if candidate.get(name, blank(name)) != value}
        quotes = list(candidate["quotes"]) + ([quote] if quote and quote not in candidate["quotes"] else [])
        if quotes != candidate["quotes"]:
            previous["quotes"] = list(candidate["quotes"])
        if not previous:
            return {"ok": True, "status": "unchanged", "id": candidate["id"], "changed": [], "candidate": view(candidate), "warnings": []}
        merged = {**candidate, **{name: value for name, value in changes.items() if name in previous}, "quotes": quotes}
        digest = normalized(merged["title"], merged["text"])
        for other in data["candidates"].values():
            if other["id"] != candidate["id"] and other["digest"] == digest:
                fail("err_revise_collision", id=other["id"])
        if is_global(merged.get("trigger") or "") and not quotes:
            fail("err_global_quote")
        if STRICT_REQUIRED and missing_fields(merged):
            fail("err_missing_fields", fields=say("sep").join(say(f"label_{name}") for name in missing_fields(merged)))
        candidate.update({name: merged[name] for name in previous if name != "quotes"})
        candidate["quotes"], candidate["digest"] = quotes, digest
        candidate["updated_at"] = stamp(moment)
        if args.confirmed:
            candidate["last_action_at"] = stamp(moment)
        candidate["history"].append({"at": stamp(moment), "to": candidate["status"], "note": "revised", "previous": previous})
        save(root, data)
        shown = with_relations(candidate, inbox_relations.targets(root, data))
    warnings = route_warnings(candidate, root)
    if candidate["status"] == "formal":
        warnings.append(say("warn_revise_formal"))
    if missing_fields(candidate):
        warnings.append(say("warn_missing_fields", fields=say("sep").join(say(f"label_{name}") for name in missing_fields(candidate))))
    return {"ok": True, "status": "written", "id": candidate["id"], "changed": sorted(previous), "candidate": shown,
            "writes_stable_rules": False, "warnings": warnings}


def check(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """只读：列出缺条件 / 目的的候选（pending、trial）与 OPINION.md 自定义行；认不出格式的行标「未结构化」。不写任何文件。"""
    data = load(root)
    candidates = [{"id": item["id"], "title": item["title"], "status": item["status"], "text": item["text"], "scopes": item["scopes"],
                   "trigger": item.get("trigger") or "", "purpose": item.get("purpose") or "",
                   "missing": missing_fields(item), "revise_command": revise_command(root, item["id"])}
                  for item in select(data, list(OPEN_STATUSES)) if missing_fields(item)]
    lines = []
    path = root / "OPINION.md"
    content = versioned.read_text(path) if path.exists() else ""
    for number, line in custom_section_lines(content):
        parsed = parse_line(line)
        if parsed is None:
            lines.append({"line": number, "format": "unstructured", "title": "", "missing": [], "text": inbox_relations.snippet(line)})
        elif missing_fields(parsed):
            lines.append({"line": number, "format": parsed["format"], "title": parsed["title"], "missing": missing_fields(parsed),
                          "text": inbox_relations.snippet(parsed["text"])})
    return {"ok": True, "status": "read-only", "candidates": candidates, "custom_lines": lines,
            "summary": {"candidates_incomplete": len(candidates), "custom_lines_incomplete": sum(1 for item in lines if item["format"] != "unstructured"),
                        "custom_lines_unstructured": sum(1 for item in lines if item["format"] == "unstructured")},
            "next_step": say("check_next") if candidates or lines else say("check_clean"), "writes_stable_rules": False}


def revise_command(root: Path, identity: str) -> str:
    return f"python3 {shlex.quote(str(RUNTIME))} inbox revise {shlex.quote(identity)} --project {shlex.quote(str(root))} --trigger \"<…>\" --purpose \"<…>\" --lang {LANGUAGE}"


def decide(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    if not args.confirmed:
        fail("err_confirm")
    if args.to not in DECIDABLE:
        fail("err_to", choices=say("sep").join(DECIDABLE))
    moment = now()
    changed = []
    with Locked(root) as data:
        for identity in args.ids:
            candidate = data["candidates"].get(identity)
            if candidate is None:
                fail("err_missing", id=identity)
        for identity in args.ids:
            candidate = data["candidates"][identity]
            if candidate["status"] == args.to:
                continue
            candidate["status"] = args.to
            candidate["updated_at"] = candidate["last_action_at"] = stamp(moment)
            candidate["trial_since"] = stamp(moment) if args.to == "trial" else None
            candidate["history"].append({"at": stamp(moment), "to": args.to, "note": (args.note or "").strip()})
            changed.append(identity)
        save(root, data)
    result = {"ok": True, "status": "written", "changed": changed, "to": args.to, "reminder": "",
              "writes_stable_rules": False, "candidates": [view(data["candidates"][identity]) for identity in args.ids]}
    if args.to == "formal":
        result["reminder"] = say("formal_reminder")
        result["in_opinion"] = False
        ids = list(dict.fromkeys(args.ids))
        reopen = shlex.join(["python3", str(RUNTIME), "inbox", "decide", *ids, "--project", str(root),
                             "--to", "pending", "--confirmed", "--lang", LANGUAGE])
        result["next_step"] = say("formal_next", reopen=reopen, command=adopt_command(root, ids))
    return result


def adopt_command(root: Path, ids: list[str], confirm: str | None = None) -> str:
    tail = f" --apply --confirm {confirm}" if confirm else ""
    return f"python3 {shlex.quote(str(RUNTIME))} inbox adopt {' '.join(shlex.quote(item) for item in ids)} --project {shlex.quote(str(root))}{tail} --lang {LANGUAGE}"


DEFAULT_PROFILE = "private.my-opinion"


def fingerprint_input(item: dict[str, Any]) -> list[Any]:
    """采纳指纹里每条候选的输入；没有新字段的旧记录与旧版指纹一致。"""
    base = [item["title"], item["text"], item["scopes"]]
    extras = [item.get(name) or "" for name in ("trigger", "purpose", "exclude")]
    tail = [item["route"]] if item.get("route") else []
    if item.get("tags"):
        tail.append({"tags": sorted(item["tags"])})
    if tail:
        return [item["id"], versioned.digest(base + extras + tail)]
    return [item["id"], versioned.digest(base + extras if any(extras) else base)]


def raw(path: Path) -> bytes | None:
    versioned.safe_path(path)
    return path.read_bytes() if path.exists() else None


def restore(path: Path, content: bytes | None, *, mode: int = 0o644) -> None:
    if content is None:
        path.unlink(missing_ok=True)
        return
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def adoptable(data: dict[str, Any], ids: list[str]) -> list[dict[str, Any]]:
    missing = [item for item in ids if item not in data["candidates"]]
    if missing:
        fail("err_missing", id=say("sep").join(missing))
    done = [item for item in ids if data["candidates"][item]["status"] == "formal"]
    if done:
        fail("err_adopt_formal", ids=say("sep").join(done))
    return [data["candidates"][item] for item in ids]


def adopt_plan(root: Path, items: list[dict[str, Any]], workdir: Path) -> dict[str, Any]:
    """只读：与 profile / compose 的预览同一套函数，返回写入所需的全部输入与各自指纹。"""
    workdir = workdir.resolve()  # versioned.safe_path 拒绝含符号链接的路径；macOS 的临时目录在 /var -> /private/var 之下
    lock_path = root / "opinion.lock.json"
    current_lock = versioned.file_state(lock_path)
    previous = versioned.validate_lock(json.loads(current_lock))["profile"] if current_lock is not None else None
    language = versioned.project_language(root)
    for item in items:
        if item.get("tags"):
            check_tags(root, item["tags"])
    custom = "\n\n".join(part for part in ((previous or {}).get("custom"), "\n".join(candidate_rule(item, language) for item in items)) if part)
    custom_file = workdir / "custom.md"
    custom_file.write_text(custom + "\n", encoding="utf-8")
    identity, release = (previous["id"], previous["version"]) if previous else (DEFAULT_PROFILE, "0.0.0")
    major, minor, patch = versioned.version(release)
    while True:
        patch += 1
        number = f"{major}.{minor}.{patch}" if previous else "1.0.0"
        target = root / ".opinion" / "profiles" / identity / "versions" / f"{number}.json"
        if not target.exists():
            break
    from_profile = None
    if previous:
        from_profile = workdir / "previous-profile.json"
        from_profile.write_text(versioned.pretty(previous), encoding="utf-8")
    profile_args = Namespace(project=root, id=identity, version=number, template=[], rule=[], remove_template=[], remove_rule=[],
                             custom_file=custom_file, from_profile=from_profile, overrides_file=None, resolutions_file=None,
                             loading_file=None, remove_loading=False, no_tags=False, catalog=versioned.PUBLIC_CATALOG, apply=False, confirm=None)
    drafted = versioned.profile_command(profile_args)
    if drafted["unresolved"]:
        fail("err_adopt_unresolved", ids=say("sep").join(drafted["unresolved"]))
    preview_file = workdir / "profile.json"
    preview_file.write_text(versioned.pretty(drafted["profile"]), encoding="utf-8")
    compose_args = Namespace(project=root, profile=preview_file, template=[], rule=[], custom_file=None, replace=False,
                             accept_current=None, apply=False, confirm=None)
    composed = versioned.compose_command(compose_args)
    fingerprint = versioned.digest({"candidates": [fingerprint_input(item) for item in items],
                                    "profile": drafted["confirmation_sha256"], "compose": composed["confirmation_sha256"]})
    return {"profile_args": profile_args, "compose_args": compose_args, "drafted": drafted, "composed": composed,
            "fingerprint": fingerprint, "items": items, "target": target, "profile_id": f"{identity}@{number}", "preview_file": preview_file}


METADATA = re.compile(r"<!-- opinion-manager:metadata\n.*?\n-->\n?", re.DOTALL)
MAX_DIFF = 4000


def adopt_preview(root: Path, ids: list[str], plan: dict[str, Any]) -> dict[str, Any]:
    composed = plan["composed"]
    language = versioned.project_language(root)
    conflicts = plan["drafted"].get("changes", {}).get("conflicts", [])
    matches = [shown_match(item, language) for item in plan["items"]]
    return {"ok": True, "status": "preview", "ids": ids, "profile": plan["profile_id"], "profile_path": str(plan["target"]),
            "path": composed["path"], "content": composed["content"], "blocked": composed["blocked"],
            "confirmation_sha256": plan["fingerprint"], "writes_stable_rules": False,
            "candidates": [view(item) for item in plan["items"]],
            "added_lines": [candidate_rule(item, language) for item in plan["items"]],
            "shown": {item["id"]: match for item, match in zip(plan["items"], matches)},
            "shown_matches": bool(matches) and all(matches) and not composed["blocked"] and not conflicts,
            **{key: composed[key] for key in ("untranslated", "warnings") if key in composed},
            "next_step": say("adopt_blocked") if composed["blocked"] else
                         say("adopt_next", command=adopt_command(root, ids, plan["fingerprint"]))}


def is_pure_append(root: Path, plan: dict[str, Any], added: list[str]) -> bool:
    """机械判断：已有受管 OPINION.md（有锁），新内容相对现有内容只在元数据区之外多出恰好 added 这些行
    （空行不计），没有删除、没有修改。元数据区（Profile 版本与 sha256）允许变化。"""
    destination = root / "OPINION.md"
    if not (root / "opinion.lock.json").is_file() or not destination.is_file() or plan["composed"]["blocked"]:
        return False
    old = METADATA.sub("", destination.read_text(encoding="utf-8")).splitlines()
    new = METADATA.sub("", plan["composed"]["content"]).splitlines()
    inserted: list[str] = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "insert":
            inserted += [line for line in new[b1:b2] if line.strip()]
        elif tag != "equal":
            return False
    return inserted == added


def shown_reasons(root: Path, plan: dict[str, Any], preview: dict[str, Any]) -> list[str]:
    """--shown 不能一步写入的原因（机械条件，按固定顺序）；空列表表示三项条件都满足。"""
    reasons = []
    if preview["blocked"]:
        reasons.append("blocked")
    if plan["drafted"].get("changes", {}).get("conflicts"):
        reasons.append("conflicts")
    if not all(preview["shown"].values()):
        reasons.append("shown_mismatch")
    if not is_pure_append(root, plan, preview["added_lines"]):
        reasons.append("not_pure_append")
    if any(is_global(item.get("trigger") or "") or item.get("route") for item in plan["items"]):
        reasons.append("global_or_route")
    return reasons


def adopt_write(root: Path, data: dict[str, Any], plan: dict[str, Any], ids: list[str], history_extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """持锁写入：Profile、OPINION.md、锁，读回核对，最后才把候选置为 formal；任何失败恢复三个文件。"""
    destination, lock_path = root / "OPINION.md", root / "opinion.lock.json"
    items = plan["items"]
    before = {destination: raw(destination), lock_path: raw(lock_path)}
    target = plan["target"]
    created = []
    for directory in (target.parent, target.parent.parent, target.parent.parent.parent):
        if not directory.exists():
            created.append(directory)
    existed = target.exists()
    try:
        versioned.profile_command(Namespace(**{**vars(plan["profile_args"]), "apply": True, "confirm": plan["drafted"]["confirmation_sha256"]}))
        versioned.compose_command(Namespace(**{**vars(plan["compose_args"]), "profile": target, "apply": True,
                                               "confirm": plan["composed"]["confirmation_sha256"]}))
        verified = versioned.verify_project(root)
        if destination.read_text(encoding="utf-8") != plan["composed"]["content"]:
            fail("err_adopt_readback")
        moment = now()
        for item in items:
            item["status"] = "formal"
            item["updated_at"] = item["last_action_at"] = stamp(moment)
            item["trial_since"] = None
            item["history"].append({"at": stamp(moment), "to": "formal", "note": f"adopted:{plan['profile_id']}", **(history_extra or {})})
        save(root, data)
    except BaseException:
        for path, content in before.items():
            restore(path, content)
        if not existed:
            target.unlink(missing_ok=True)
        for directory in created:
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    return verified


def shown_rollback(root: Path, ids: list[str], previous: dict[str, Any]) -> dict[str, Any]:
    prefix = f"python3 {shlex.quote(str(RUNTIME))}"
    profile = shlex.quote(str(previous["path"]))
    project = shlex.quote(str(root))
    return {"preview": f"{prefix} compose --project {project} --profile {profile} --output json",
            "apply": f"{prefix} compose --project {project} --profile {profile} --output json --apply --confirm <confirmation_sha256 of the preview>",
            "candidates": f"{prefix} inbox decide {' '.join(shlex.quote(item) for item in ids)} --project {project} --to pending --confirmed"}


def adopt(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    ids = list(dict.fromkeys(args.ids))
    shown = bool(getattr(args, "shown", False))
    if shown and (not args.apply or args.confirm):
        fail("err_adopt_shown_args")
    if not args.apply:
        with tempfile.TemporaryDirectory(prefix="opinion-adopt-") as workdir:
            plan = adopt_plan(root, adoptable(load(root), ids), Path(workdir))
        return adopt_preview(root, ids, plan)
    if not args.confirm and not shown:
        fail("err_adopt_confirm")
    destination = root / "OPINION.md"
    with Locked(root) as data, tempfile.TemporaryDirectory(prefix="opinion-adopt-") as workdir:
        items = adoptable(data, ids)
        plan = adopt_plan(root, items, Path(workdir))
        if shown:
            preview = adopt_preview(root, ids, plan)
            reasons = shown_reasons(root, plan, preview)
            if reasons:
                return {"ok": True, "status": "needs-confirmation", "reasons": reasons, "writes_stable_rules": False,
                        "message": say("adopt_shown_needs", reasons=say("sep").join(say(f"adopt_shown_{reason}") for reason in reasons)),
                        "preview": preview}
            old_content = destination.read_text(encoding="utf-8")
            lock = versioned.validate_lock(json.loads(versioned.file_state(root / "opinion.lock.json")))["profile"]
            previous = {"id": f"{lock['id']}@{lock['version']}",
                        "path": str(root / ".opinion" / "profiles" / lock["id"] / "versions" / f"{lock['version']}.json")}
        else:
            if plan["fingerprint"] != args.confirm:
                fail("err_adopt_stale", fingerprint=plan["fingerprint"])
            if plan["composed"]["blocked"]:
                raise InboxError(plan["composed"]["blocked"])
        verified = adopt_write(root, data, plan, ids, {"previous": previous["id"]} if shown else None)
    result = {"ok": True, "status": "written", "ids": ids, "changed": ids, "profile": plan["profile_id"], "path": str(destination),
              "verified": verified, "writes_stable_rules": True, "message": say("adopt_done", count=len(ids))}
    if shown:
        diff = "".join(difflib.unified_diff(old_content.splitlines(True), plan["composed"]["content"].splitlines(True), "OPINION.md", "OPINION.md"))
        result.update({"pure_append": True, "added_lines": preview["added_lines"], "previous_profile": previous,
                       "diff": diff[:MAX_DIFF], "diff_truncated": len(diff) > MAX_DIFF,
                       "rollback": shown_rollback(root, ids, previous), "message": say("adopt_shown_done", count=len(ids), previous=previous["id"])})
    return result


def line_digest(candidate: dict[str, Any], language: str) -> str:
    return versioned.text_digest(candidate_rule(candidate, language))


def shown_snapshot(candidate: dict[str, Any], language: str, moment: datetime) -> dict[str, str]:
    """展示快照：此刻候选将被渲染成的规则行的摘要。之后候选或项目语言变化，摘要就对不上。"""
    return {"at": stamp(moment), "language": language, "line_sha256": line_digest(candidate, language)}


def shown_match(candidate: dict[str, Any], language: str) -> bool:
    snapshot = candidate.get("shown")
    return isinstance(snapshot, dict) and snapshot.get("line_sha256") == line_digest(candidate, language)


def present(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    language = versioned.project_language(root)
    moment = now()
    marked = []
    with Locked(root) as data:
        for identity in args.ids:
            candidate = data["candidates"].get(identity)
            if candidate is not None:
                candidate["presented"] += 1
                candidate["presented_at"] = stamp(moment)
                candidate["shown"] = shown_snapshot(candidate, language, moment)
                marked.append(identity)
        save(root, data)
    pool = inbox_relations.targets(root, data) if marked else []
    return {"ok": True, "status": "written", "marked": marked, "candidates": [with_relations(data["candidates"][identity], pool) for identity in marked]}


def read_ask_state(path: Path) -> dict[str, Any]:
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema_version": 1, "last_allowed_at": None, "sessions": {}}
    if not isinstance(state, dict) or not isinstance(state.get("sessions"), dict):
        fail("err_format", path=path)

    def valid_count(value: Any) -> bool:
        return type(value) is int and value >= 0

    if state.get("last_allowed_at") is not None:
        try:
            parse_stamp(state["last_allowed_at"])
        except (TypeError, ValueError):
            fail("err_format", path=path)
    for entry in state["sessions"].values():
        if not isinstance(entry, dict) or not valid_count(entry.get("count")) or not isinstance(entry.get("last_at", ""), str):
            fail("err_format", path=path)
    if "suppressed" in state:
        muted = state["suppressed"]
        if (not isinstance(muted, dict) or not valid_count(muted.get("count"))
                or not isinstance(muted.get("reasons", {}), dict)
                or not all(valid_count(n) for n in muted.get("reasons", {}).values())):
            fail("err_format", path=path)
    return state


def clamp_future(state: dict[str, Any], moment: datetime) -> bool:
    """last_allowed_at 晚于现在（时钟回拨、跨机同步）时压回现在，返回是否改了。这样最坏只多挡一个冷却期：
    若只在比较时取 min，起点会随现在滑动，反而永远挡下去。只读调用（--peek）在内存里压，不落盘。"""
    last = state.get("last_allowed_at")
    if last and parse_stamp(last) > moment:
        state["last_allowed_at"] = stamp(moment)
        return True
    return False


def judge_ask(state: dict[str, Any], session: str | None, cooldown: float, limit: int, moment: datetime) -> tuple[str, int, datetime | None]:
    """放行判断：返回 (原因, 本会话已放行次数, 计冷却的起点)。调用前先 clamp_future。"""
    last = state.get("last_allowed_at")
    count = int((state["sessions"].get(session) or {}).get("count", 0)) if session else 0
    start = parse_stamp(last) if last else None
    elapsed = (moment - start).total_seconds() / 3600 if start else None
    if session and count >= limit:
        return "session_limit", count, start
    if elapsed is not None and elapsed < cooldown:
        return "cooldown", count, start
    return "ok", count, start


def record_ask(state: dict[str, Any], session: str | None, count: int, moment: datetime) -> None:
    state["last_allowed_at"] = stamp(moment)
    if session:
        state["sessions"][session] = {"count": count + 1, "last_at": stamp(moment)}
        recent = sorted(state["sessions"].items(), key=lambda pair: pair[1].get("last_at", ""))[-MAX_ASK_SESSIONS:]
        state["sessions"] = dict(recent)


def check_ask_options(root: Path, cooldown: float, limit: int) -> None:
    if not math.isfinite(cooldown) or cooldown < 0:
        fail("err_cooldown")
    if limit < 1:
        fail("err_max_per_session")
    for item in (root / ".opinion", root / ASK_STATE):
        if item.is_symlink():
            fail("err_symlink", path=item)


@contextmanager
def ask_guard(root: Path, peek: bool) -> Iterator[None]:
    """Writers serialize both replacements. Readers never create a lock or wait for a writer."""
    path = root / ".opinion" / ".ask.lock"
    if path.is_symlink():
        fail("err_symlink", path=path)
    if not peek:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            yield
        return
    try:
        guard = path.open("rb")
    except FileNotFoundError:
        guard = None
    if guard is None:
        # The first writer creates a persistent lock before changing either file.
        yield
        try:
            path.lstat()
        except FileNotFoundError:
            return
        fail("err_ask_busy")
    with guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("err_ask_busy")
        yield


def gate(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """询问节流（只记账，不决定要不要问）：同项目 cooldown 小时内最多放行一次，同会话最多 max-per-session 次。
    状态在 .opinion/ask-state.json；--peek 只读。放行且没有 --peek 时才记一次。"""
    cooldown, limit = args.cooldown_hours, args.max_per_session
    check_ask_options(root, cooldown, limit)
    moment = now()
    with ask_guard(root, args.peek):
        path = root / ASK_STATE
        state = read_ask_state(path)
        repaired = clamp_future(state, moment)
        reason, count, start = judge_ask(state, args.session, cooldown, limit, moment)
        allowed = reason == "ok"
        recorded = allowed and not args.peek
        if recorded:
            record_ask(state, args.session, count, moment)
        if (recorded or repaired) and not args.peek:
            write_json(path, state)
    next_allowed = stamp(start + timedelta(hours=cooldown)) if reason == "cooldown" and start else None
    return {"ok": True, "status": "written" if recorded else "read-only", "allowed": allowed, "reason": reason, "peek": bool(args.peek),
            "recorded": recorded, "cooldown_hours": cooldown, "max_per_session": limit, "session": args.session or "",
            "session_count": count + (1 if recorded and args.session else 0), "last_allowed_at": state.get("last_allowed_at"),
            "next_allowed_at": next_allowed, "message": say(f"gate_{reason}"),
            **({"suppressed": state["suppressed"]} if state.get("suppressed") else {})}


def askable(data: dict[str, Any], session: str | None) -> list[dict[str, Any]]:
    """可询问的候选：未展示的 pending。给了会话时，限本会话暂存的与没有会话归属的（Skill 暂存不带 --session）。"""
    items = select(data, ["pending"], None, True)
    return [item for item in items if not session or item["session"] in (session, "")]


def ask(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """原子的询问：在同一把锁里判断节流、取候选、记账并记展示快照。被限制或没有可问的候选时返回 silent，且不含候选清单。
    --peek 只读；--digest 只返回一行汇总（记账，不记展示快照）；--user-initiated 是用户主动要看：不受限、不记账，只记展示快照。
    锁顺序固定为 .ask.lock → .inbox.lock，全仓没有其他嵌套。"""
    cooldown, limit = args.cooldown_hours, args.max_per_session
    check_ask_options(root, cooldown, limit)
    initiated = bool(getattr(args, "user_initiated", False))
    digest, peek = bool(getattr(args, "digest", False)), bool(args.peek)
    if initiated and (digest or peek):
        fail("err_ask_initiated")
    moment = now()
    session = args.session

    def silent(reason: str, start: datetime | None = None) -> dict[str, Any]:
        nxt = stamp(start + timedelta(hours=cooldown)) if reason == "cooldown" and start else None
        return {"ok": True, "status": "silent", "allowed": False, "reason": reason, "peek": peek, "recorded": False,
                "next_allowed_at": nxt, "message": say(f"ask_silent_{reason}")}

    if not store_path(root).exists():
        return silent("nothing")
    with ask_guard(root, peek):
        path = root / ASK_STATE
        state = read_ask_state(path)
        clamp_future(state, moment)
        reason, count, start = judge_ask(state, session, cooldown, limit, moment)
        if not initiated and reason != "ok":
            if not peek:
                muted = state.setdefault("suppressed", {"count": 0, "last_at": None, "reasons": {}})
                muted["count"] = int(muted.get("count", 0)) + 1
                muted["last_at"] = stamp(moment)
                muted.setdefault("reasons", {})[reason] = int(muted["reasons"].get(reason, 0)) + 1
                write_json(path, state)
            return silent(reason, start)
        # Single-file inbox writers use os.replace. Only ask spans both files.
        with (nullcontext(load(root)) if peek else Locked(root)) as data:
            try:
                items = askable(data, session) if not initiated else select(data, ["pending"], None, False)
            except (KeyError, TypeError):
                fail("err_format", path=root / STORE)
            if not items:
                return silent("nothing")
            if peek:
                return {"ok": True, "status": "read-only", "allowed": True, "reason": "ok", "peek": True, "recorded": False,
                        "count": len(items), "ids": [item["id"] for item in items], "message": say("ask_peek_ok")}
            if not initiated:
                record_ask(state, session, count, moment)
            if digest:
                write_json(path, state)
                return {"ok": True, "status": "written", "allowed": True, "reason": "ok", "recorded": True, "digest": True,
                        "count": len(items), "ids": [item["id"] for item in items], "line": say("ask_digest_line", count=len(items)),
                        "message": say("ask_digest_ok")}
            language = versioned.project_language(root)
            for item in items:
                item["presented"] += 1
                item["presented_at"] = stamp(moment)
                item["shown"] = shown_snapshot(item, language, moment)
            pool = inbox_relations.targets(root, data)
            if not initiated:
                previous = raw(path)
                write_json(path, state)
            try:
                save(root, data)
            except OSError:
                # Do not spend the ask when the second atomic replacement fails.
                if not initiated:
                    restore(path, previous, mode=0o600)
                raise
    return {"ok": True, "status": "written", "allowed": True, "reason": "ok", "recorded": not initiated, "presented": [item["id"] for item in items],
            "candidates": [with_relations(item, pool) for item in items], "message": say("ask_ok")}


def expire(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """试行超过天数未转正则回到待确认。回退只改状态，仍保留 last_action_at，因此计入“久未处理”。"""
    if args.days < 1:
        fail("err_days")
    moment = now()
    reverted = []
    with Locked(root) as data:
        for candidate in data["candidates"].values():
            if candidate["status"] == "trial" and days_since(candidate["trial_since"], moment) >= args.days:
                candidate["status"] = "pending"
                candidate.pop("shown", None)  # keep presentation counts, require a fresh decision after expiry
                candidate["trial_since"] = None
                candidate["updated_at"] = stamp(moment)
                candidate["history"].append({"at": stamp(moment), "to": "pending", "note": f"trial-expired:{args.days}d"})
                reverted.append(candidate["id"])
        if reverted:
            save(root, data)
    return {"ok": True, "status": "written" if reverted else "unchanged", "reverted": reverted}


def view(candidate: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "title", "text", "scopes", "quotes", "status", "created_at", "updated_at", "last_action_at",
            "trial_since", "presented", "presented_at", "session", "client")
    shown = {key: candidate[key] for key in keys}
    shown.update({name: candidate.get(name) or "" for name in FIELDS})
    shown["complete"] = not missing_fields(candidate)
    shown["global"] = is_global(candidate.get("trigger") or "")
    if candidate.get("route"):
        shown["route"] = candidate["route"]
    if candidate.get("tags"):
        shown["tags"] = candidate["tags"]
    return shown


def select(data: dict[str, Any], statuses: list[str] | None, session: str | None = None,
           unpresented: bool = False) -> list[dict[str, Any]]:
    items = [item for item in data["candidates"].values() if not statuses or item["status"] in statuses]
    if session:
        items = [item for item in items if item["session"] == session]
    if unpresented:
        items = [item for item in items if not item["presented"]]
    return sorted(items, key=lambda item: (item["created_at"], item["id"]))


def field_lines(item: dict[str, Any]) -> list[str]:
    """列表里的条件 / 目的 / 不适用 / 关系备注；缺必填项时标「不完整」，全局声明标「全局（请用户确认）」。"""
    lines = []
    for name in FIELDS:
        value = item.get(name) or ""
        if value:
            mark = say("global_mark") if name == "trigger" and is_global(value) else ""
            lines.append(say(f"list_{name}", value=value, mark=mark))
    if item.get("route"):
        lines.append(say("list_route", value=inbox_routes.route_text(item["route"], say)))
    if item.get("tags"):
        lines.append(say("list_tags", value=say("sep").join(item["tags"])))
    missing = missing_fields(item)
    if missing:
        lines.append(say("list_incomplete", fields=say("sep").join(say(f"label_{name}") for name in missing)))
    return lines


def with_relations(item: dict[str, Any], pool: list[dict[str, str]]) -> dict[str, Any]:
    shown = view(item)
    shown["relations"] = [{**entry, "note": say("relations_note")} for entry in inbox_relations.relations_for(item, pool)]
    return shown


def relation_lines(relations: list[dict[str, Any]]) -> list[str]:
    return [say("list_relations", kind=say(f"kind_{entry['kind']}"), ref=entry["with"]["ref"], evidence=entry["evidence"]) for entry in relations]


def brief_qualifiers(item: dict[str, Any]) -> str:
    """试行条目括号内的适用范围，后接条件 / 目的 / 不适用；跟随界面语言。"""
    parts = [say("sep").join(item["scopes"])]
    for name in ("trigger", "purpose", "exclude"):
        if item.get(name):
            parts.append(say(f"brief_{name}", value=item[name]))
    if item.get("route"):
        parts.append(say("brief_route", value=inbox_routes.route_text(item["route"], say)))
    return say("brief_join").join(parts)


def listing(root: Path, args: argparse.Namespace) -> dict[str, Any] | str:
    statuses = args.status.split(",") if args.status else None
    for item in statuses or []:
        if item not in STATUSES:
            fail("err_status", status=item)
    data = load(root)
    items = select(data, statuses, args.session, args.unpresented)
    pool = inbox_relations.targets(root, data) if items else []
    if args.output == "markdown":
        if not items:
            return say("list_empty") + "\n"
        lines = []
        for number, item in enumerate(items, 1):
            lines.append(f"{number}. **{item['title']}** ({item['id']} · {item['status']})")
            lines.append(say("list_rule", text=item["text"]))
            lines.append(say("list_scope", scopes=say("sep").join(item["scopes"])))
            lines.extend(field_lines(item))
            lines.extend(relation_lines(inbox_relations.relations_for(item, pool)))
            if item["quotes"]:
                lines.append(say("list_quote", quote=item["quotes"][-1]))
        return "\n".join(lines) + "\n"
    return {"ok": True, "status": "read-only", "value": [with_relations(item, pool) for item in items]}


def pending(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """待确认项提供者：agent-pack 的会话开始检测按此契约汇总各来源（opinion 候选、SOP 待办等）。"""
    data = load(root)
    moment = now()
    open_items = select(data, list(OPEN_STATUSES))
    counts = {status: len(select(data, [status])) for status in STATUSES}
    waiting = [item for item in open_items if item["status"] == "pending"]
    command = f"python3 {shlex.quote(str(RUNTIME))} inbox list --project {shlex.quote(str(root))} --status pending,trial --output markdown"
    items = [{"id": item["id"], "source": "opinion", "kind": "candidate", "title": item["title"],
              "status": item["status"], "created_at": item["created_at"], "last_action_at": item["last_action_at"],
              "age_days": round(days_since(item["last_action_at"], moment), 1), "hint_command": command,
              **{name: item.get(name) or "" for name in FIELDS}, "complete": not missing_fields(item),
              **({"route": item["route"]} if item.get("route") else {})}
             for item in open_items]
    session_items = select(data, ["pending"], args.session, True) if args.session else []
    last_actions = [item["last_action_at"] for item in data["candidates"].values()]
    return {"ok": True, "status": "read-only", "source": "opinion", "items": items, "counts": counts,
            "oldest_pending_days": round(max((days_since(item["last_action_at"], moment) for item in waiting), default=0.0), 1),
            "last_action_at": max(last_actions) if last_actions else None,
            "session_unpresented": [item["id"] for item in session_items]}


def brief(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    data = load(root)
    trial = select(data, ["trial"])
    mode = getattr(args, "mode", None) or "ask"
    cooldown = getattr(args, "cooldown_hours", 24)
    limit = getattr(args, "max_per_session", 1)
    if not math.isfinite(cooldown) or cooldown < 0:
        fail("err_cooldown")
    if limit < 1:
        fail("err_max_per_session")
    protocol = words.protocol(LANGUAGE, runtime=RUNTIME, project=root, lang=LANGUAGE, session=args.session or "",
                              mode=mode, cooldown=cooldown, limit=limit)
    lines = [protocol]
    used = len(protocol)
    shown = []
    if trial:
        lines.append(say("brief_trial_header"))
        for item in trial:
            entry = say("brief_trial_entry", id=item["id"], title=item["title"], text=item["text"],
                        scopes=brief_qualifiers(item))
            if used + len(entry) > args.max_chars:
                lines.append(say("brief_trial_more", count=len(trial) - len(shown)))
                break
            lines.append(entry)
            used += len(entry)
            shown.append(item["id"])
    waiting = len(select(data, ["pending"]))
    if waiting:
        lines.append(say("brief_pending" if mode == "ask" else "brief_pending_quiet", count=waiting))
    return {"ok": True, "status": "read-only", "text": "\n".join(lines), "trial_shown": shown,
            "pending": waiting, "trial": len(trial), "mode": mode}


def routes(root: Path, args: argparse.Namespace) -> dict[str, Any] | str:
    """只读：路由规则清单与机械检查（inbox routes list）。"""
    if args.ids not in ([], ["list"]):
        fail("err_routes_action")
    result = inbox_routes.listing(root, load(root), versioned.project_language(root), say)
    return inbox_routes.markdown(result, say) if args.output == "markdown" else result


def add_command(subparsers: Any) -> None:
    parser = subparsers.add_parser("inbox", help="Project-private candidate inbox: stash, decide and summarize pending items; only adopt --apply writes OPINION.md after verification")
    parser.add_argument("action", choices=("add", "list", "decide", "adopt", "present", "expire", "pending", "brief", "exposure", "check", "revise", "gate", "routes", "ask"))
    parser.add_argument("ids", nargs="*", help="candidate ids for decide / adopt / present")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--title")
    parser.add_argument("--text")
    parser.add_argument("--scope", action="append", default=[])
    parser.add_argument("--quote", help="the user's own words, kept as evidence for the candidate (revise: appended)")
    parser.add_argument("--trigger", help="add: when the rule applies (required in spirit: omitting it only warns; placeholders such as 'all' are rejected)")
    parser.add_argument("--purpose", help="add: why the rule exists (omitting it only warns)")
    parser.add_argument("--exclude", help="add: when the rule does not apply")
    parser.add_argument("--relation", help="add: the agent's own note on how this relates to existing rules; stored and shown verbatim, never interpreted")
    parser.add_argument("--route-skill", help="add / revise: route this rule to a skill by name (lowercase letters, digits, hyphens; at most 64 characters)")
    parser.add_argument("--route-when", choices=("before", "after", "instead"), help="add / revise: when to use the routed skill (default before)")
    parser.add_argument("--route-final", action="store_true", help="add / revise: the routed skill is the last step before delivery (implies --route-when after)")
    parser.add_argument("--route-on", help="add / revise: a short tag (lowercase letters, digits, hyphens) for mechanical comparison between routes")
    parser.add_argument("--route-clear", action="store_true", help="revise: remove the whole route (cannot be combined with the other --route-* options)")
    parser.add_argument("--tag", action="append", default=[], help="add / revise: load this rule on demand under a tag of the project's closed tag vocabulary (repeatable; revise replaces the whole set)")
    parser.add_argument("--tag-clear", action="store_true", help="revise: remove all tags (the rule becomes always loaded; cannot be combined with --tag)")
    parser.add_argument("--client", help="source client: claude / codex / cursor")
    parser.add_argument("--session", help="source session id; lets the end-of-task confirmation cover only this session's candidates")
    parser.add_argument("--status", help="list: comma-separated status filter")
    parser.add_argument("--unpresented", action="store_true", help="list: only candidates not yet shown to the user")
    parser.add_argument("--to", choices=DECIDABLE)
    parser.add_argument("--confirmed", action="store_true", help="the user has seen the full candidate and stated a decision explicitly")
    parser.add_argument("--note")
    parser.add_argument("--apply", action="store_true", help="adopt: write OPINION.md and the lock (needs --confirm or --shown); without it adopt only previews")
    parser.add_argument("--confirm", help="adopt: the confirmation_sha256 of the preview the user has reviewed")
    parser.add_argument("--shown", action="store_true", help="adopt: with --apply and without --confirm, the user has seen and approved the candidate text; the tool writes in one step only if the shown snapshots match, nothing conflicts or is blocked and the result is a pure append, otherwise it writes nothing and returns needs-confirmation with the reasons")
    parser.add_argument("--days", type=int, help="expire: revert trials older than this many days to pending")
    parser.add_argument("--cooldown-hours", type=float, default=24, help="gate / ask / brief: allow at most one ask per project within this many hours (default 24)")
    parser.add_argument("--max-per-session", type=int, default=1, help="gate / ask / brief: allow at most this many asks per session (default 1)")
    parser.add_argument("--peek", action="store_true", help="gate / ask: only report whether an ask would be allowed; record nothing")
    parser.add_argument("--digest", action="store_true", help="ask: return one summary line instead of the candidate list (still counts against the gate)")
    parser.add_argument("--user-initiated", action="store_true", help="ask: the user asked to see the candidates; not throttled and not counted, only the shown snapshot is recorded")
    parser.add_argument("--max-chars", type=int, default=6000, help="brief: size limit of the text")
    parser.add_argument("--mode", choices=("ask", "digest", "quiet"), default="ask", help="brief: how the protocol asks for confirmation (ask: once per cooldown and session, digest: one closing sentence, quiet: only the session-start summary)")
    parser.add_argument("--output", choices=("json", "markdown"), default="json")
    parser.add_argument("--lang", choices=("auto", *words.LANGUAGES), help="message language: zh / en; by default AGENTHELM_LANG, then the system locale, then English")


def run(args: argparse.Namespace) -> dict[str, Any] | str:
    global LANGUAGE
    LANGUAGE = words.resolve_language(getattr(args, "lang", None))
    root = Path(os.path.abspath(args.project.expanduser()))
    if not root.is_dir():
        fail("err_project", path=root)
    if args.action == "add":
        return add(root, args)
    if args.action == "list":
        return listing(root, args)
    if args.action == "pending":
        return pending(root, args)
    if args.action == "brief":
        return brief(root, args)
    if args.action == "exposure":
        return exposure(root)
    if args.action == "check":
        return check(root, args)
    if args.action == "gate":
        return gate(root, args)
    if args.action == "ask":
        return ask(root, args)
    if args.action == "routes":
        return routes(root, args)
    if args.action in ("decide", "adopt", "present", "revise") and not args.ids:
        fail("err_ids")
    if args.action == "adopt":
        return adopt(root, args)
    if args.action == "revise":
        return revise(root, args)
    if args.action == "decide":
        if not args.to:
            fail("err_need_to")
        return decide(root, args)
    if args.action == "present":
        return present(root, args)
    if args.days is None:
        fail("err_need_days")
    return expire(root, args)


def execute(args: argparse.Namespace) -> tuple[int, str]:
    try:
        result = run(args)
    except (InboxError, versioned.OpinionVersionError, OSError, json.JSONDecodeError) as exc:
        return 2, versioned.pretty({"ok": False, "error": str(exc)})
    return 0, result if isinstance(result, str) else versioned.pretty(result)
