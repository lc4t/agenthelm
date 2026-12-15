"""Offline adapter between A1 Skill observations and opinion-manager's read-only route parser."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import agent_pack_clients as clients
import agent_pack_config as core
import agent_pack_static_inventory as static
from agent_pack_inventory import REDACTED
from agenthelm_diagnostics import static_switches
from i18n_agent_pack import _, resolve_language


def inventory_input(snapshot: dict, project_id: str, client: str | None) -> dict:
    """Project an existing snapshot. No paths, descriptions, commands, config or MCP data on the pipe."""
    if (snapshot.get("mode") != "static" or snapshot.get("schema_version") != 1
            or project_id not in {p["project_id"] for p in snapshot["projects"]}):
        raise ValueError("invalid-snapshot")
    incomplete = (snapshot["filters"]["type"] not in ("skills", "all") or snapshot["filters"]["scope"] != "all"
                  or bool(client and (client not in snapshot["clients"] or not clients.stores(client, "skills"))))
    for failure in snapshot["unknown"]:
        if failure["project_id"] in (None, project_id) and client in (None, failure["client"]):
            incomplete = True
    skills = []
    for row in snapshot["skills"]:
        if row["project_id"] is None and project_id not in row["project_ids"]:
            continue
        evidence = row["evidence"] if row["frontmatter_ok"] and not row["issues"] else "unknown"
        switches = static_switches(snapshot, row, row["project_id"] or project_id)
        # A mismatched name is insufficient evidence for either spelling, not evidence of absence.
        for name in dict.fromkeys((row["logical_name"], row["name"])):
            if not name or name == REDACTED:
                if row["project_id"] in (None, project_id) and client in (None, row["client"]):
                    incomplete = True
                continue
            skills.append({**{key: row[key] for key in ("client", "scope", "source_kind", "source_id", "file_id", "ref")},
                           "name": name, "project": row["project_id"], "evidence": evidence,
                           "enabled": row.get("enabled", "unknown"), **switches})
    return {"schema_version": 1, "project": project_id, "client": client, "incomplete": incomplete, "skills": skills}


def unavailable(reason: str) -> dict:
    return {"schema_version": 1, "ok": False, "status": "unknown", "reason": reason, "routes": []}


def check_project(manager: Path | None, project: Path, snapshot: dict | None, client: str | None = None) -> dict:
    """Use only an installed companion resolved by the host, never a script selected by project metadata."""
    if manager is None or not (manager / "runtime/route_check.py").is_file():
        return unavailable("opinion-manager-unavailable")
    try:
        project = project.expanduser().resolve(strict=True)
        pid = core.project_id(project)
        script = manager.resolve() / "runtime/opinion_manager.py"
        argv = [sys.executable, "-E", "-S", "-B", str(script), "routes", "check", "--project", str(project), "--output", "json"]
        payload = None
        if snapshot is not None:
            payload = json.dumps(inventory_input(snapshot, pid, client))
            argv += ["--inventory", "-"]
        completed = subprocess.run(argv, input=payload, capture_output=True, text=True, timeout=10, cwd=script.parent,
                                   env={"AGENTHELM_LANG": resolve_language()})
        result = json.loads(completed.stdout)
        if (completed.returncode or result.get("schema_version") != 1 or result.get("status") != "read-only"
                or not isinstance(result.get("routes"), list) or not isinstance(result.get("summary"), dict)
                or "unstructured" not in result["summary"] or "incomplete" not in result.get("inventory", {})):
            return unavailable("routes-unreadable")
        result.update(selected_project_id=pid, client=client, snapshot_id=snapshot["snapshot_id"] if snapshot else None)
        return result
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return unavailable("routes-unreadable")


def route_impacts(manager: Path | None, snapshot: dict, projects: list[Path], ref: str) -> dict:
    """Preview references for one A1 ref, including aliases of the same file. No new inventory or writes.
    Only explicitly supplied projects are read. Unknown/partial results must not be treated as clearance.
    """
    row = static.resolve_ref(snapshot, ref)
    if row["kind"] != "skill" or row["ref"] != ref:
        raise ValueError("static-skill-ref-required")
    pending = set(row["project_ids"])
    if row["file_id"]:
        for alias in snapshot["skills"]:
            if alias["file_id"] == row["file_id"]:
                pending.update(alias["project_ids"])
    impacts, unknown = [], set()
    for project in projects:
        try:
            pid = core.project_id(project)
        except (OSError, RuntimeError):
            continue  # deleted or inaccessible since the snapshot, left in pending
        if pid not in pending:
            continue
        pending.remove(pid)
        result = check_project(manager, project, snapshot, row["client"])
        if not result["ok"] or result["summary"]["unstructured"] or result["inventory"]["incomplete"]:
            unknown.add(pid)
        for route in result["routes"]:
            target = route.get("target", {})
            matches = [m for m in target.get("matches", []) if m.get("project_id") in (None, pid)
                       and (m.get("ref") == ref or (row["file_id"] and m.get("file_id") == row["file_id"]))]
            if matches:
                impacts.append({"project_id": pid, "rule": route["rule"], "skill": route["skill"],
                                "status": target["status"], "refs": sorted(m["ref"] for m in matches)})
    return {"snapshot_id": snapshot["snapshot_id"], "ref": ref, "impacts": impacts, "unknown_projects": sorted(pending | unknown)}


def render(result: dict) -> str:
    if result.get("reason") == "opinion-manager-unavailable":
        return _("无法检查路由，请更新 opinion-manager 后重试。")
    if result.get("reason"):
        return _("无法读取路由，请核对项目目录、OPINION.md 和收件箱。")
    labels = {"found": _("找到静态记录"), "missing": _("在检查范围内未找到"), "unknown": _("证据不足"),
              "found-other-scope": _("仅在其他项目找到"), "found-other-client": _("仅在其他客户端找到"),
              "disabled": _("已停用"), "ambiguous": _("同名来源不唯一"), "marker_damaged": _("路由标记损坏")}
    lines = []
    for row in result["routes"]:
        status = row.get("target", {}).get("status", "marker_damaged")
        lines.append(f"{row['rule']}  {row.get('skill', '-')}  {labels[status]} ({status})")
    if not lines:
        lines.append(_("没有识别到结构化路由，请核对项目目录和 OPINION.md 自定义规则段。"))
    lines.extend(item["detail"] for item in result["conflicts"])
    lines.append(_("仅检查静态记录，当前会话是否加载未知。可运行 agenthelm inventory --static --type skills 核对来源。"))
    return "\n".join(lines)


def run(args, home: Path, manager: Path | None) -> int:
    projects = args.project or [Path.cwd()]
    selected = list(clients.default_ids())
    if args.client and args.client not in selected:
        selected.append(args.client)
    code = 0
    try:
        snapshot = static.observe_projects(home, projects, selected, types="skills")
    except static.InvalidProject:
        result = unavailable("invalid-project")
        code = 2
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
        result = check_project(manager, projects[0], None, args.client)
    else:
        result = check_project(manager, projects[0], snapshot, args.client)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.output == "json" else render(result))
    return code or int(args.strict and bool(result.get("summary", {}).get("errors")))
