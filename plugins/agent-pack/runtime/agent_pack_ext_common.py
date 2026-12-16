#!/usr/bin/env python3
"""Shared building blocks of the Skill write commands (``agenthelm relocate`` / ``dedupe``).

Plan shape, ``plan_digest``, directory-tree digest and read-back, synced-folder heuristic, and the archive step
(a move into the recovery directory, never a delete) live here so both commands behave the same way. Nothing in
this module prints a secret: it only ever sees Skill directories and paths.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from i18n_agent_pack import _, N_

RUNTIME_DIR = Path(__file__).resolve().parent
if str(RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(RUNTIME_DIR))

SCHEMA_VERSION = 1
PROMISES = ("certain", "best-effort", "cannot-promise")
MAX_TREE_FILES = 20000
# Folder names of the common file-sync products. A heuristic: a match demotes a symlink to a copy and the plan says
# so; no match proves nothing (the official documentation on symlinks inside synced folders was not found).
SYNC_FOLDER_MARKERS = ("icloud drive", "mobile documents", "dropbox", "onedrive", "google drive", "googledrive",
                       "cloudstorage", "box sync", "pcloud", "nextcloud", "syncthing")


def unsupported_block(text: str | None, feature: str) -> dict | None:
    """A ``blocked`` entry when ``text`` (a reference ``kind:name@client:scope`` or a target ``client:scope``) names a client whose
    driver declares ``feature`` unsupported (``unsupported`` in the driver); ``None`` otherwise. The reason is the driver's own."""
    import agent_pack_clients as registry  # noqa: PLC0415 - shipped next to this file

    if not text:
        return None
    client = (text.rpartition("@")[2] if "@" in text else text).partition(":")[0].split("#", 1)[0]
    reason = registry.unsupported(client, feature)
    return blocked("unsupported-client", _("{0} 不支持 {1}：{2}").format(client, feature, reason)) if reason else None


class ExtError(Exception):
    """A failure that must roll back and be reported without a traceback."""


MCP_ACTION_TEXT = {
    "write-mcp-entry": N_("写入 {to}：条目 {name}（原样复制，不显示任何值）"),
    "verify-mcp-readback": N_("读回校验 {to}：条目 {name} 与源逐字段一致"),
    "retire-mcp-entry": N_("校验通过后从 {from} 移除源条目 {name}；原片段存入恢复目录 mcp/（0600），配置文件先整份逐字节备份"),
    "update-state": N_("更新 agent-pack 的归属记录：{name} → {place}"),
    "manual-remove-mcp": N_("{ref}：不可由工具归档，见下面的手工命令"),
}


def checked_mcp_writer(directory):
    """Check before importing a possible old mover, then verify the actual loaded bindings."""
    try:
        import agent_pack_config as core
        path = str(directory / "agent_pack_mcp_move.py")
        core.require_native_interfaces(path)
        import agent_pack_mcp_move as writer
        core.require_native_interfaces(path)
        return writer
    except RuntimeError as exc:
        raise ExtError(str(exc)) from exc
    except (ImportError, AttributeError, SyntaxError, OSError, ValueError) as exc:
        raise ExtError(_("原生接口不兼容，请从同一安装重新加载 agent-pack。{0}").format(exc)) from exc


def canonical(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def plan_digest(plan: dict) -> str:
    """SHA-256 over the plan without its own digest and without per-run values (timestamps)."""
    body = {key: value for key, value in plan.items() if key not in ("plan_digest", "recovery_dir", "next")}
    return hashlib.sha256(canonical(_without_text(body)).encode("utf-8")).hexdigest()


def _without_text(value: Any) -> Any:
    """Localized wording (``message`` / ``text``) is not part of the digest: it must not depend on the language."""
    if isinstance(value, dict):
        return {key: _without_text(item) for key, item in value.items() if key not in ("message", "text")}
    if isinstance(value, list):
        return [_without_text(item) for item in value]
    return value


def warning(code: str, message: str, **detail: Any) -> dict:
    return {"code": code, "message": message, **detail}


def step(step_id: str, action: str, promise: str, **detail: Any) -> dict:
    assert promise in PROMISES
    return {"id": step_id, "action": action, "promise": promise, **detail}


def blocked(code: str, message: str, **detail: Any) -> dict:
    return {"code": code, "message": message, **detail}


# ------------------------------------------------------------------ directory trees

def tree_manifest(root: Path) -> list[list[str]] | None:
    """``[kind, relative path, digest-or-target]`` for every entry below ``root`` (a directory, or a link to one).

    Files carry their SHA-256 and executable bit, symbolic links their literal target, empty directories only the
    path. ``None`` when the tree has more than ``MAX_TREE_FILES`` entries. Symbolic links are never followed.
    """
    top = Path(os.path.realpath(root))
    rows: list[list[str]] = []
    for base, dirs, files in os.walk(top, followlinks=False):
        dirs.sort()
        base_path = Path(base)
        relative_base = base_path.relative_to(top)
        for name in sorted(dirs):
            full = base_path / name
            if full.is_symlink():
                rows.append(["l", (relative_base / name).as_posix(), os.readlink(full)])
        if not dirs and not files and base_path != top:
            rows.append(["d", relative_base.as_posix(), ""])
        for name in sorted(files):
            full = base_path / name
            rel = (relative_base / name).as_posix()
            if full.is_symlink():
                rows.append(["l", rel, os.readlink(full)])
                continue
            digest = hashlib.sha256()
            with full.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            rows.append(["f", rel, digest.hexdigest() + (":x" if os.access(full, os.X_OK) else "")])
        if len(rows) > MAX_TREE_FILES:
            return None
    rows.sort(key=lambda row: (row[1], row[0]))
    return rows


def tree_digest(manifest: list[list[str]]) -> str:
    return hashlib.sha256(canonical(manifest).encode("utf-8")).hexdigest()


def external_links(root: Path, manifest: list[list[str]]) -> list[str]:
    """Relative paths of symbolic links inside the tree that point outside it (or are absolute)."""
    top = Path(os.path.realpath(root))
    bad = []
    for kind, rel, target in manifest:
        if kind != "l":
            continue
        resolved = Path(os.path.realpath(top / rel))
        inside = resolved == top or str(resolved).startswith(str(top) + os.sep)
        if os.path.isabs(target) or not inside:
            bad.append(rel)
    return bad


def copy_tree(source: Path, destination: Path) -> None:
    """Copy keeping inner symbolic links as links and file modes; ``destination`` must not exist."""
    shutil.copytree(Path(os.path.realpath(source)), destination, symlinks=True)


def readback_matches(source_manifest: list[list[str]], target: Path) -> bool:
    """Per-file comparison of relative paths and content digests (includes ``SKILL.md``)."""
    manifest = tree_manifest(target)
    return manifest is not None and manifest == source_manifest


# ------------------------------------------------------------------ paths

def display(path: Path | str, home: Path, project: Path | None) -> str:
    text = str(path)
    for base, label in ((project, "<project>"), (home, "~")):
        if base is None:
            continue
        prefix = str(base)
        if text == prefix:
            return label
        if text.startswith(prefix + os.sep):
            return label + text[len(prefix):]
    return text


def shell_path(path: Path | str, home: Path) -> str:
    """A path that can be pasted into a shell: ``~/`` kept outside the quotes so the shell expands it."""
    text = str(path)
    prefix = str(home) + os.sep
    if text.startswith(prefix):
        return "~/" + shlex.quote(text[len(prefix):])
    return shlex.quote(text)


def sync_folder_hint(path: Path) -> str | None:
    """Name of the sync-product folder ``path`` sits in (checked on the literal and the resolved path), else ``None``."""
    for candidate in (Path(os.path.abspath(path)), Path(os.path.realpath(path))):
        for part in candidate.parts:
            lowered = part.lower()
            for marker in SYNC_FOLDER_MARKERS:
                if lowered == marker or lowered.startswith(marker + " ") or lowered.startswith(marker + "-"):
                    return part
    return None


def recovery_base(home: Path, override: Path | None = None) -> Path:
    return (override or home / ".agent-pack" / "recovery").expanduser().resolve()


def new_recovery_dir(base: Path, label: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = base / f"{stamp}-{label}"
    directory.mkdir(parents=True, mode=0o700)
    os.chmod(directory, 0o700)
    return directory


# ------------------------------------------------------------------ archive (a move, never a delete)

def archive(path: Path, recovery: Path, bucket: str, name: str) -> Path:
    """Move ``path`` (a directory or a symbolic link) to ``recovery/<bucket>/<name>``; returns the new place."""
    destination = recovery / bucket / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise ExtError(f"archive destination exists: {destination.name}")
    os.rename(path, destination)  # Never copy-and-delete across filesystems.
    return destination


def restore_line(archived: Path, original: Path, home: Path) -> str:
    return f"mv {shell_path(archived, home)} {shell_path(original, home)}"


def remove_empty_parents(paths):
    import agent_pack_guard as guard

    missing = []
    for path, parents in reversed(paths):
        try:
            if guard.directories(path / "child") != parents:
                raise guard.Changed("parent-changed")
            path.rmdir()
        except (OSError, guard.Changed):
            missing.append(path)
    return missing


def make_parents(directory: Path, created: list[tuple]) -> None:
    """Create missing directories and remember their identities, outermost first."""
    import agent_pack_guard as guard

    missing = []
    current = directory
    while not current.exists():
        missing.append(current)
        current = current.parent
    for item in reversed(missing):
        item.mkdir()
        created.append((item, guard.directories(item / "child")))


def write_private_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    os.replace(temporary, path)


def use_color(stream=None) -> bool:
    stream = stream or sys.stdout
    return bool(getattr(stream, "isatty", lambda: False)()) and not os.environ.get("NO_COLOR")


def red(text: str, color: bool) -> str:
    return f"\033[31m{text}\033[0m" if color else text


def check_recovery(home, project, override):
    from agent_pack_guard import directories
    base = (override or home / ".agent-pack/recovery").expanduser().absolute()
    if base.resolve() != base or base.is_relative_to(project):
        raise ValueError("unsafe-recovery")
    directories(base / "unused", writable=True)


def skill_guard(path, boundary, *, retire=False, copying=False):
    """Bind a reviewed skill tree, permission bits, links and parent chain. No contents in the plan."""
    import stat
    import agent_pack_config as core
    import agent_pack_guard as guard

    real = path.resolve(strict=True)
    if not real.is_relative_to(boundary) or not real.is_dir() or (retire and path.is_symlink()):
        raise ExtError("unsafe-source")
    parents = guard.directories(real, retire)
    aliases = [(p, guard.identity(p.lstat())) for p in (path, *path.parents) if p.is_symlink()]
    manifest = tree_manifest(real)
    if manifest is None or external_links(real, manifest) or not (real / "SKILL.md").is_file():
        raise ExtError("unsafe-source")
    keys = []
    for entry in [real, *sorted(real.rglob("*"))]:
        s = entry.lstat()
        keys.append((entry, guard.identity(s)))
        if stat.S_ISLNK(s.st_mode) or stat.S_ISDIR(s.st_mode):
            continue
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
            raise ExtError("unsafe-source")
        if copying:
            if (entry.name == ".env" or entry.suffix in (".key", ".p12", ".pem")
                    or s.st_size > guard.MAX_CONFIG
                    or core.SECRET_VALUE_RE.search(entry.read_bytes().decode("utf-8", "ignore"))):
                raise ExtError("private-content")
    return guard.digest([path, parents, aliases, manifest, keys])


def archive_skill(path, recovery, name, moved, manifest):
    """Register the original before publishing the archive, even if rename raises after moving it."""
    import agent_pack_guard as guard

    expected = guard.tree(path)
    if expected is None or path.is_symlink() or not readback_matches(manifest, path):
        raise ExtError("source-changed")
    destination = recovery / "skills" / name
    moved.append((destination, path, expected))
    archived = archive(path, recovery, "skills", name)
    expected.check(archived, moved=True)
    if not readback_matches(manifest, archived):
        raise ExtError("archive-readback")
    return archived


def skill_failure(exc, moved, created, home, project, recovery, made_dirs=()):
    """Verify each restoration. Keep the published target if the source could not be restored."""
    import agent_pack_guard as guard

    restored, missing = [], []
    for archived, path, expected in reversed(moved):
        try:
            if not archived.exists() and not archived.is_symlink():
                expected.check(path)
            else:
                guard.move_checked(archived, path, expected, restoring=True)
            restored.append(display(path, home, project))
        except Exception:
            missing.append(display(path, home, project))
    for path, token in reversed(list(created.items())):
        try:
            if missing:
                raise ExtError("source-unrestored")
            guard.move_checked(path, recovery / "rollback-copy", token)
            restored.append(display(path, home, project))
        except Exception:
            missing.append(display(path, home, project))
    missing.extend(display(path, home, project) for path in remove_empty_parents(made_dirs))
    return {**guard.failure(exc, {"restored": restored, "unrestored": missing}),
            "recovery_dir": display(recovery, home, project) if recovery else None}


def bind_skill_routes(plan, ctx, home, project, legacy_refs, client):
    """Resolve legacy selectors once. Recheck rule edits against the same pre-move snapshot before each archive."""
    import agent_pack_inventory as inv
    import agent_pack_static_inventory as static
    import agenthelm
    import agenthelm_routes as routes

    manager = agenthelm.resolve_plugin("opinion-manager", agenthelm.current_env(home),
                                      accept=lambda p: (p / "runtime/route_check.py").is_file()).path
    # Same readers as the source inventory, including an explicitly selected non-default driver.
    snapshot = static.observe_projects(home, [project], inv.clients_with(client), types="skills")
    selected = [static.resolve_ref(snapshot, legacy) for legacy in legacy_refs]
    if any(row["client"] != client or row["ownership"]["status"] != "unknown" for row in selected):
        raise ExtError("managed-or-ambiguous")
    refs = [row["ref"] for row in selected]

    def impacts():
        return [routes.route_impacts(manager, snapshot, [project], ref) for ref in refs]

    plan["routes"] = impacts()
    if any(report["unknown_projects"] for report in plan["routes"]):
        plan["blocked"].append(blocked("unknown-routes", _("无法读取路由，请核对项目目录、OPINION.md 和收件箱。")))

    def verify():
        if impacts() != plan["routes"]:
            raise ExtError("route-drift")

    ctx["verify_routes"] = verify


def route_lines(plan):
    return [_("路由影响与未确认项目") + " " + json.dumps(row, ensure_ascii=False)
            for row in plan.get("routes", []) if row["impacts"] or row["unknown_projects"]]
