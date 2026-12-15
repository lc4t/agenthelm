"""Read-only Opinion route validation. The host provides a reduced Skill inventory on stdin."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import inbox
import inbox_routes
import inbox_text
import rule_lines
import versioned
from i18n_opinion import _, resolve_language


def read_inventory(source: str | None) -> dict | None:
    if source is None:
        return None
    data = json.loads(sys.stdin.read() if source == "-" else versioned.read_text(Path(source)))
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1
            or not isinstance(data.get("skills"), list) or not all(isinstance(row, dict) for row in data["skills"])):
        raise ValueError
    return data


def match(row: dict) -> dict:
    """Only protocol enums and opaque identities may cross back into the result."""
    result = {}
    for key, prefix in (("ref", "r"), ("file_id", "f"), ("source_id", "s"), ("project", "p")):
        if re.fullmatch(prefix + r"-[0-9a-f]{32}", str(row.get(key))):
            result["project_id" if key == "project" else key] = row[key]
    client = row.get("client")
    result["client"] = client if isinstance(client, str) and re.fullmatch("[a-z][a-z0-9-]{0,31}", client) else None
    for key, allowed in (("scope", ("user", "project", "plugin")), ("source_kind", ("native", "compat", "plugin")),
                         ("evidence", ("file", "declared", "observed"))):
        result[key] = row.get(key) if row.get(key) in allowed else "unknown"
    result.setdefault("project_id", None)
    result["enabled"] = row["enabled"] if type(row.get("enabled")) is bool else "unknown"
    if type(row.get("plugin_enabled")) is bool:
        result["plugin_enabled"] = row["plugin_enabled"]
    result["loaded"] = "unknown"
    return result


def target(skill: str, inventory: dict | None) -> dict:
    data = inventory or {}
    client, project = data.get("client"), data.get("project")
    matches, local, others = [], [], []
    uncertain = not inventory or bool(data.get("incomplete"))
    for row in data.get("skills", []):
        if row.get("name") != skill:
            continue
        item = match(row)
        matches.append(item)
        if (not item["client"] or item["scope"] == "unknown"
                or (item["scope"] == "project" and (not project or not row.get("project")))):
            uncertain = True
            continue
        here = item["scope"] != "project" or row["project"] == project
        selected = not client or item["client"] == client
        if here and selected:
            local.append(item)
        elif item["enabled"] is not False and item.get("plugin_enabled") is not False and item["evidence"] in ("file", "observed"):
            others.append("found-other-client" if here else "found-other-scope")
        else:
            uncertain = True
    active = [m for m in local if m["enabled"] is not False and m.get("plugin_enabled") is not False]
    sources = {m.get("file_id") or m.get("source_id") or m.get("ref") or index for index, m in enumerate(active)}
    if len(sources) > 1:
        status = "ambiguous"
    elif active:
        status = "found" if any(m["evidence"] in ("file", "observed") for m in active) else "unknown"
    elif local:
        status = "disabled"
    elif uncertain:
        status = "unknown"
    elif "found-other-client" in others:
        status = "found-other-client"
    else:
        status = "found-other-scope" if others else "missing"
    enabled = False if status == "disabled" else "unknown"
    if status == "found" and all(m["enabled"] is True for m in active):
        enabled = True
    return {"status": status, "matches": matches, "enabled": enabled, "loaded": "unknown"}


def entries(root: Path, say) -> tuple[list, list]:
    if not root.is_dir():
        raise ValueError
    for path in (root / "OPINION.md", root / versioned.PROJECT_PROFILE, inbox.store_path(root)):
        versioned.safe_path(path)
        if path.exists() and not path.is_file():
            raise ValueError
    data = inbox.load(root)
    for key, item in data["candidates"].items():
        if (not re.fullmatch(r"cand-\d{8}-\d{3,}", key) or key != item.get("id")
                or (item.get("route") and rule_lines.route_problem(item["route"]))):
            raise ValueError
    rows = inbox_routes.collect(root, data, versioned.project_language(root), strict=True)
    conflicts = inbox_routes.checks(rows, say)
    return rows, conflicts


def check(root: Path, inventory: dict | None) -> dict:
    language = resolve_language()

    def say(key, **kwargs):
        return inbox_text.text(key, language, **kwargs)

    rows, conflicts = entries(root, say)
    routes, errors, warnings = [], 0, len(conflicts)
    for row in rows:
        if row["structure"] == "unstructured":
            continue
        ref = row["ref"]
        result = {"rule": ref, **{k: row[k] for k in ("source", "status", "line", "skill", "when", "final", "on") if k in row}}
        issues = [{"code": c["code"], "severity": "warn", "related": [r for r in c["refs"] if r != ref]}
                  for c in conflicts if ref in c["refs"]]
        if row["structure"] != "route":
            errors += 1
            issues.append({"code": "marker_damaged", "severity": "error"})
        else:
            result["target"] = target(row["skill"], inventory)
            status = result["target"]["status"]
            if status != "found":
                warnings += 1
                issues.append({"code": "target_" + status.replace("-", "_"), "severity": "warn"})
        routes.append({**result, "issues": issues})
    return {"schema_version": 1, "checked_at": inbox.stamp(), "ok": not errors, "status": "read-only",
            "inventory": {"provided": inventory is not None, "schema_version": 1 if inventory else None,
                          "incomplete": not inventory or bool(inventory.get("incomplete")),
                          "skills_seen": len(inventory["skills"]) if inventory else 0},
            "routes": routes, "conflicts": [{"code": c["code"], "rules": c["refs"], "detail": c["detail"]} for c in conflicts],
            "unchecked": [key for key in inbox_routes.UNCHECKED if not inventory or key != "skill_exists"] + ["session_loaded"],
            "summary": {"routes": len(routes), "errors": errors, "warnings": warnings,
                        "unstructured": sum(row["structure"] == "unstructured" for row in rows)}}


def render(report: dict) -> str:
    lines = []
    for row in report["routes"]:
        status = row.get("target", {}).get("status", "marker_damaged")
        lines.append(f"{row['rule']}  {row.get('skill', '-')}  {status}")
    if not lines:
        lines.append(_("没有识别到结构化路由，请核对项目目录和 OPINION.md 自定义规则段。"))
    lines.extend(item["detail"] for item in report["conflicts"])
    lines.append(_("仅检查静态证据，当前会话是否加载未知。"))
    return "\n".join(lines) + "\n"


def execute(args) -> tuple[int, str]:
    try:
        inventory = read_inventory(args.inventory)
    except (OSError, ValueError, versioned.OpinionVersionError, RecursionError):
        error = _("Skill 清单无法读取或格式不支持，需要 schema_version 1 和 skills 数组。")
    else:
        try:
            report = check(args.project.expanduser().resolve(strict=True), inventory)
            return int(args.strict and not report["ok"]), versioned.pretty(report) if args.output == "json" else render(report)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
            error = _("路由数据不可读，请检查项目目录、符号链接和收件箱格式。")
    return 2, versioned.pretty({"ok": False, "error": error}) if args.output == "json" else error + "\n"
