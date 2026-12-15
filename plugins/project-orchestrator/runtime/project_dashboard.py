"""Home snapshot. Never dispatch progress, health, tools, inventory CLI or graph export."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3

import asset_policy
import assets
import case
import graph_query
import graph_view
import memory
import private_paths
import project_write
from i18n_orchestrator import _
from project_base import DEFAULT_TOOLS, GROUP_KEYS, EntryError

INVALID = (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, RuntimeError,
           sqlite3.Error, assets.AssetError, EntryError)
LEVELS = ("must", "suggest", "update", "info", "unavailable")


def timestamp(value):
    if isinstance(value, str) and value.isascii() and "T" in value:
        try:
            instant = datetime.fromisoformat(value)
            if instant.tzinfo is not None:
                return instant.isoformat(timespec="seconds")
        except ValueError:
            pass
    return None


def progress(provider, project):
    """Same directory names, Case parser and status grouping as progress --all.
    The ordinary provider also probes deliverables and runs adapters, so gate each record first.
    """
    info = {"source": "case", "status": "unknown", "visible": None, "invalid": None, "closed": None}
    if project is None:
        return {}, dict(info, reason="invalid")
    if provider.entry["items"]:
        return {}, dict(info, source="adapter", reason="explicit-progress-required")
    if provider.work_mode != "case-workspace":
        return {}, dict(info, source="legacy", reason="not-configured")
    try:
        config = (provider.profile["work"].get("case") or {})
        if provider.case_command or config.get("state", {}).get("authority"):
            return {}, dict(info, source="project", reason="external-authority")
        root = project.case_root
        if project.boundary.blocks(root) or assets._unsafe_path(project.root, root):
            return {}, dict(info, reason="restricted")
        directory = project.root / root
        if not directory.is_dir():
            return {}, dict(info, reason="missing")
        counts = Counter()
        invalid = 0
        for child in directory.iterdir():
            if not case.CASE_DIR_RE.fullmatch(child.name):
                continue
            record = child / "CASE.md"
            rel = record.relative_to(project.root).as_posix()
            if project.boundary.blocks(rel) or assets._unsafe_path(project.root, rel) or not record.is_file():
                continue
            if asset_policy.classify(record, "unknown")[0] != "shared":
                continue
            try:
                data, _body = case.read_case(record)
            except (case.CaseError, UnicodeError, OSError):
                invalid += 1
                continue
            if data.get("id") != child.name or data.get("sensitivity") != "shared":
                continue
            status = data.get("status")
            counts[status if status in GROUP_KEYS else "other"] += 1
        return dict(counts), dict(info, status="partial" if invalid else "checked", invalid=invalid,
                                  visible=sum(counts.values()), closed=sum(counts[k] for k in case.CLOSED))
    except INVALID:
        return {}, dict(info, reason="unavailable")


def checks(report):
    source = {"status": "unknown", "cached_at": None}
    try:
        checked = timestamp(report["read_at"])
        levels = Counter(item["level"] for item in report["findings"])
        if checked and levels.keys() <= set(LEVELS):
            previous = report.get("update_source")
            if isinstance(previous, dict) and previous.get("status") in ("cache", "online", "offline", "unavailable"):
                source = {"status": previous["status"], "cached_at": timestamp(previous.get("cached_at"))}
            return dict(levels), {"source": "session", "status": "historical", "checked_at": checked,
                                  "update_source": source}
    except INVALID:
        pass
    return {}, {"source": "session", "status": "unknown", "checked_at": None, "update_source": source,
                "reason": "not-checked" if report is None else "invalid"}


def startup(provider, project, summaries):
    """Use C4's startup budget with metadata only, even when over budget."""
    result = {"source": "memory", "scope": "startup", "status": "unknown", "problems": []}
    try:
        declared = provider.profile.get("memory") or {}
        if project is None:
            raise ValueError
        if declared.get("policy"):
            path = memory.check_path(declared["policy"])
            boundary = memory.CheckBoundary(provider.root, provider.profile)
            key = private_paths.index_key(path)
            if boundary.blocked(path) or key == memory.DEFAULT_SUMMARY or Path(key).match("mem-*.md"):
                raise ValueError
            policy = memory.read_json(provider.root / path)
            custom = (policy.get("chat_summary") or {}).get("path")
            if custom:
                summaries.add(memory.check_path(custom))
        else:
            return dict(result, status="not-configured")
        boundary.deny(memory.check_path(declared.get("root") or memory.DEFAULT_ROOT))
        files = policy.get("startup_bundle", {}).get("files") or []
        boundary.metadata_only.update(private_paths.index_key(memory.check_path(name)) for name in files)
        report = memory.check_startup(boundary, policy)
        return dict(result, status=report["status"], problems=[p["code"] for p in report["problems"]])
    except INVALID:
        return dict(result, reason="unavailable")


def graph(project, summaries):
    info = {"source": "graph.overview", "visibility": "default", "private_mode": None,
            "outcome": "unknown", "total": None, "restricted": None, "visible": None, "edges": None,
            "next": "graph view"}
    index = {"status": "unknown", "file_count": None, "built_at": ""}
    try:
        if project is None:
            return index, dict(info, reason="invalid")
        for variable in ("XDG_CACHE_HOME", "XDG_STATE_HOME"):
            if os.environ.get(variable):
                base = Path(os.path.abspath(os.environ[variable]))
                if base.is_relative_to(project.root):
                    raise ValueError
        info["private_mode"] = assets.collection_mode(project.root)
        # C4 may protect a summary inside a broader B1 root. No content reads to revalidate it.
        if any(private_paths.index_key(name).startswith(private_paths.index_key(root) + "/")
               for name in summaries for root in project.roots if not project.boundary.blocks(name)):
            return index, dict(info, reason="restricted")
        report = graph_query.overview(project, refresh=False, include_private=False)
        outcome = report["outcome"]
        if report["visibility"] != "default" or report["private_mode"] != info["private_mode"]:
            raise ValueError
        if project.checked_index:
            built = timestamp(project.checked_index["built_at"])
            if not built:
                raise ValueError
            index = dict(project.checked_index, built_at=built)
        if outcome in ("graph_limit", "traversal_limit", "empty", "no_path"):
            return index, dict(info, outcome=outcome)
        counts = report["counts"]
        restricted, edges = report["redacted_count"], report["edge_count"]
        if (outcome != "ok" or not counts.keys() <= set(graph_query.KINDS)
                or not all(type(n) is int and n >= 0 for n in [*counts.values(), restricted, edges])
                or restricted > sum(counts.values()) or not project.checked_index):
            raise ValueError
        total = sum(counts.values())
        return index, dict(info, outcome="ok" if total else "empty", total=total,
                           restricted=restricted, visible=total - restricted, edges=edges)
    except assets.AssetError as exc:
        status = {"index-missing": "missing", "index-stale": "stale", "index-incompatible": "broken",
                  "index-corrupt": "broken", "index-error": "broken"}.get(exc.code, "unknown")
        reason = exc.code if exc.code in ("git-required", "choice-invalid", "choice-missing", "index-incompatible",
                                           "index-missing", "index-stale", "index-corrupt") else "unavailable"
        return dict(index, status=status), dict(info, reason=reason)
    except INVALID:
        return {"status": "unknown", "file_count": None, "built_at": ""}, dict(info, reason="invalid")


def tools(provider, project):
    """Count declarations without resolving arbitrary commands, environment names or dependencies."""
    try:
        rel = memory.check_path(provider.entry["tools"] or DEFAULT_TOOLS.as_posix())
        if project.boundary.blocks(rel) or assets._unsafe_path(provider.root, rel):
            raise ValueError
        path = provider.root / rel
        if not path.exists() and not provider.entry["tools"]:
            return {"declared": None, "available": None, "status": "not-configured"}
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data["tools"]
        if (not isinstance(rows, list) or data.get("schema_version", 1) != 1
                or len({item["id"] for item in rows}) != len(rows)
                or any(not project_write.TOOL_ID_RE.fullmatch(item["id"]) or not isinstance(item["command"], list)
                       or not item["command"] or not all(isinstance(x, str) and x for x in item["command"]) for item in rows)):
            raise ValueError
        return {"declared": len(rows), "available": None if rows else 0, "status": "not-checked"}
    except INVALID:
        return {"declared": None, "available": None, "status": "unavailable"}


def overview(provider, now, observations=()):
    import dashboard_extensions

    try:
        project = assets.Project(provider.root, static_check=True)
        if provider.profile != project.profile:
            provider = type(provider)(provider.root, True, host=provider.host, offline=True)
            if provider.profile != project.profile:
                raise ValueError
    except INVALID:
        project = None

    profile = provider.profile.get("profile")
    types = profile.get("project_type") if isinstance(profile, dict) else None
    summaries = {memory.DEFAULT_SUMMARY}
    budget = startup(provider, project, summaries)
    # A failed startup policy read leaves custom summary paths unknown.
    # Never re-open those files through a wider ledger root.
    index, summary = graph(None if budget["status"] == "unknown" else project, summaries)
    public = project.public_boundary if project and project.checked_index and index["status"] == "fresh" else None
    labels = (graph_view.public_label(value, public) for value in types) if isinstance(types, list) else ()
    kind = _("、").join(filter(None, labels))
    if project:
        for name in summaries:
            project.boundary.deny(name)
    items, details = progress(provider, project)
    levels, health = checks(provider._health if project else None)
    extensions = dashboard_extensions.summary(provider, project, observations)
    return {"schema_version": 1, "mode": "static", "name": graph_view.project_title(project, public),
            "kind": kind or _("通用"), "kind_label": kind + _(" 项目") if kind else _("项目"),
            "launcher": graph_view.public_label(provider.launcher(), public) or None,
            "read_at": now, "index": index, "graph": summary,
            "items_pending": bool(provider.entry["items"] and provider._items is None),
            "items": items, "progress": details, "health": levels, "health_checked": bool(health["checked_at"]),
            "checks": health, "memory": budget, "tools": tools(provider, project),
            "extensions": extensions}


def demo(provider):
    data = provider.overview()
    counts = data["items"]
    inventory = provider._ext_load(False)["inventory"]
    return dict(data, schema_version=1, mode="demo", health_checked=True, items_pending=False,
                progress={"source": "demo", "status": "checked", "visible": sum(counts.values()), "invalid": 0,
                          "closed": sum(counts.get(k, 0) for k in case.CLOSED)},
                checks={"source": "demo", "status": "demo", "checked_at": data["read_at"]},
                memory={"source": "demo", "scope": "startup", "status": "not-configured", "problems": []},
                graph={"source": "demo", "outcome": "unsupported"},
                extensions={"source": "demo", "status": "demo", "skills": len(inventory["skills"]),
                            "mcps": len(inventory["mcps"]), "observations": []})


def home_states(provider, data):
    """Only annotate unavailable actions. Full capability checks belong to explicit commands."""
    if provider.simulated:
        return {item["id"]: item for item in provider.capabilities()}
    missing = {}
    if data["progress"]["source"] == "legacy":
        missing["progress"] = _("项目没有使用 Case 工作目录")
    adapter = provider.entry["items"]
    if (adapter and adapter.get("write") is not True) or (not adapter and (
            provider.case_command or provider.work_mode != "case-workspace")):
        missing["record"] = _("没有可用的事项写接口")
    if not data["tools"]["declared"]:
        missing["tools"] = _("工具未声明或无法读取")
    if data["extensions"].get("reason") == "missing-host":
        missing["extensions"] = _("未找到 agent-pack 的 inventory：没有可运行的 agenthelm 命令")
    return {key: {"state": "unavailable", "reason": reason} for key, reason in missing.items()}
