"""Project-scoped A1/A2 evidence only. No probe, subprocess, persistent cache or store names in output."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import assets
import project_extensions
from project_dashboard import INVALID, timestamp

FIELDS = ("configured", "enabled", "approved", "authorized", "connected", "loaded", "tools")
REASONS = ("definition-present", "explicit-setting", "explicit-disable", "explicit-denial", "explicit-grant",
           "invalid-definition", "missing-or-invalid-setting", "workspace-trust-unknown", "unreadable-settings",
           "project-approval-unknown", "not-observed", "client-disabled", "authorization-required", "client-list",
           "client-connection", "client-approval", "not-requested", "client-pending", "cursor-loop", "page-limit",
           "forbidden", "transport-error", "tools-not-advertised", "tool-limit", "unsupported-transport")


def _guard(static, project):
    # A1 allows linked skills. The home view has no consent to follow an alias into excluded material.
    def allowed(path):
        rel = path.relative_to(project.root).as_posix()
        return not project.boundary.blocks(rel) and not assets._unsafe_path(project.root, rel)

    home = Path.home()
    if home.is_relative_to(project.root) or any(assets._unsafe_path(home, rel)
            for rel in (".claude.json", ".claude/settings.json")):
        return False
    paths = {project.root / ".claude" / name for name in ("settings.json", "settings.local.json")}
    checked = set()
    for client in static.inv.CLIENTS:
        for key in ("skills", "mcp"):
            for store in (*static.registry.stores(client, key), *static.registry.compat_reads(client, key)):
                if store["scope"] != "project":
                    continue
                path = static.inv.resolve_store(store["path"], Path.home(), project.root)
                if path in checked:
                    continue
                checked.add(path)
                if not allowed(path):
                    return False
                if key == "skills" and path.is_dir():
                    paths.update(child / "SKILL.md" for child in path.iterdir())
    return all(allowed(path) for path in paths)


def _fact(value, checked, *, imported=False):
    evidence = value.get("evidence")
    state = value.get("state")
    reason = value.get("reason")
    if (evidence not in (("client-report",) if imported else ("file", "setting", "unknown"))
            or state not in ("yes", "no", "unknown", "pending", "required", "complete")):
        return {"state": "unknown", "evidence": "unknown", "reason": "invalid", "checked_at": None}
    return {"state": state if evidence != "unknown" else "unknown", "evidence": evidence,
            "reason": reason if reason in REASONS else "unknown", "checked_at": checked}


def _current(checked):
    if checked is None:
        return False
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(checked)).total_seconds()
    return 0 <= age <= 300


def _observation(side, client):
    source = side.get("source")
    if source not in (("client-report",) if client else ("independent-stdio", "independent-https")):
        raise ValueError
    checked = timestamp(side.get("checked_at"))
    data = {"source": source, "checked_at": checked, "count": None, "state": "unknown",
            "connected": "unknown", "authorized": "unknown", "verified": False if client else None}
    if checked is None:
        return dict(data, reason="not-observed")
    if side.get("stale") or side.get("expired") or not _current(checked):
        return dict(data, reason="stale")
    for field, valid in (("connected", ("yes", "no")), ("authorized", ("required", "denied"))):
        if side.get(field) in valid:
            data[field] = side[field]
    count = side.get("count")
    tools = side.get("tools")
    if (side.get("state") == "complete" and side.get("reason") is None and type(count) is int
            and isinstance(tools, list) and len(tools) == count and all(isinstance(t, dict) for t in tools)
            and (client or (data["connected"] == "yes" and type(side.get("pages")) is int and side["pages"] > 0))):
        return dict(data, state="complete", count=count, reason=None)
    reason = side.get("reason")
    return dict(data, state="partial" if side.get("state") == "partial" else "unknown",
                reason=reason if reason in REASONS else "incomplete")


def _attach(report, observations, rows, pid):
    for probe in observations:
        if (probe.get("expired") or probe.get("stale") or not _current(timestamp(probe.get("checked_at")))
                or probe["mode"] != "probe" or type(probe["schema_version"]) is not int
                or probe["schema_version"] != 1 or probe["selected_project_id"] != pid
                or probe["snapshot_id"] != report["snapshot_id"]):
            raise ValueError
        row, item = rows[probe["ref"]]
        if (not row["revision"] or "client_tools" in item or any(
                row[k] != probe[k] for k in ("revision", "client", "scope", "project_id", "source_id", "file_id"))):
            raise ValueError
        client = _observation(probe["client_tools"], True)
        independent = _observation(probe["independent"], False)
        item.update(client_tools=client, independent=independent)
        if client["checked_at"] and client["reason"] != "stale":
            item["client_status"] = {k: _fact(v, client["checked_at"], imported=True)
                                     for k, v in probe["status"].items() if k in FIELDS and k != "loaded"
                                     and v.get("evidence") == "client-report"}


def summary(provider, project, observations):
    data = {"source": "inventory.static", "scope": "project", "status": "unknown", "checked_at": None,
            "skills": None, "mcps": None, "session_loaded": "unknown", "observations": []}
    try:
        if not project:
            return dict(data, reason="restricted")
        if provider.host is None:
            return dict(data, reason="missing-host" if not project_extensions.agenthelm_command(None) else "cli-only")
        runtime = Path(provider.host.__file__).resolve().parent
        if not (runtime / "agent_pack_static_inventory.py").is_file():
            return dict(data, reason="incompatible")
        import agent_pack_static_inventory as static
        if Path(static.__file__).resolve().parent != runtime or not _guard(static, project):
            return dict(data, reason="restricted")
        pid = static.core.project_id(project.root)
        report = static.observe_projects(Path.home(), [project.root], scope="project")
        checked = timestamp(report["checked_at"])
        if (report["mode"] != "static" or type(report["schema_version"]) is not int or report["schema_version"] != 1
                or not all(isinstance(report[key], list) for key in ("skills", "mcps", "unknown"))
                or [p["project_id"] for p in report["projects"]] != [pid]
                or report["filters"] != {"type": "all", "scope": "project"}):
            return dict(data, reason="incompatible")
        if report.get("stale") or report.get("expired") or not _current(checked):
            return dict(data, reason="stale", checked_at=checked)
        rows, facts = {}, []
        for key, kind in (("skills", "skill"), ("mcps", "mcp")):
            for row in report[key]:
                if (row["project_ids"] != [pid] or row["client"] not in static.inv.CLIENTS
                        or row["scope"] not in ("project", "local") or row["kind"] != kind):
                    raise ValueError
                status = {v["kind"]: _fact(v, checked) for v in static.capability.readiness(report, row)
                          if v["kind"] in FIELDS}
                if set(status) != set(FIELDS) or any(status[key]["state"] != "unknown"
                                                     for key in ("connected", "authorized", "loaded", "tools")):
                    raise ValueError
                item = {"client": row["client"], "scope": row["scope"], "kind": kind, "status": status}
                facts.append(item)
                if kind == "mcp":
                    rows[row["ref"]] = (row, item)
        if not facts:
            return dict(data, checked_at=checked, reason="unreadable" if report["unknown"] else "not-observed")
        partial = bool(report["unknown"])
        result = dict(data, checked_at=checked, status="partial" if partial else "observed",
                      skills=len(report["skills"]) or None, mcps=len(report["mcps"]) or None, observations=facts)
        if partial:
            result["reason"] = "unreadable"
        if observations:
            try:
                _attach(report, observations, rows, pid)
            except INVALID:
                result.update(status="partial", reason="unmatched-observation")
        return result
    except (ImportError, *INVALID):
        return dict(data, reason="unavailable")
