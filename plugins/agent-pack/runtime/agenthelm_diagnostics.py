"""Additional explicit-check output only. No client probes, sync, network or session hook."""
from __future__ import annotations

import re
from pathlib import Path

from i18n_agent_pack import _


def safe_detail(value: str) -> str:
    """Do not forward credential-shaped literals or command lines embedded in error messages."""
    import agent_pack_config as core

    if (core.SECRET_VALUE_RE.search(value) or re.search(r"(?i)(?:token|password|secret|api[_-]?key|authorization)(?:\s*[:=]|\s+\S)", value)
            or "\n" in value or "\r" in value):
        return _("[敏感内容已隐藏]")
    return value


def static_switches(report: dict, row: dict, selected_project_id: str) -> dict:
    """Consume A2 facts from an existing snapshot. No discovery, import of probe code or claim of loading."""
    if (not row.get("status") or not report.get("checked_at") or report.get("mode") != "static"
            or selected_project_id not in row.get("project_ids", ())
            or row.get("project_id") not in (None, selected_project_id)):
        return {}
    try:
        from agent_pack_capability_state import readiness

        return {fact["kind"]: fact["state"] == "yes" for fact in readiness(report, row)
                if fact.get("subject") == row["ref"] and fact.get("client") == row["client"]
                and fact.get("kind") in ("enabled", "plugin_enabled") and fact.get("evidence") == "setting"
                and fact.get("state") in ("yes", "no")}
    except (ImportError, AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError):
        return {}  # Previous releases may lack the module or some fields.


def capability_doctor(project: Path, *, static_missing: tuple[str, ...] = ()) -> dict | None:
    """Accept only confirmed missing command names from a static check. Never run a probe to fill evidence gaps."""
    try:
        import agent_pack_config as core

        root = core.find_project_root(project)
        path = root / core.PROJECT_PROFILE_RELATIVE
        if core.path_problem(path, root) or not isinstance(core._read_json(path).get("capabilities"), dict):
            return None
        result = core.doctor(root, clients=[])
        warnings = [safe_detail(item) for item in result["warnings"]]
        for name in sorted(set(static_missing)):
            if re.fullmatch(r"[\w.+-]{1,80}", name) and not core.looks_like_token(name):
                warnings.append(_("静态检查未找到命令 {0}，请核对安装位置和 PATH。").format(name))
        return {"ok": result["ok"], "issues": [safe_detail(item) for item in result["issues"]], "warnings": warnings}
    except Exception:  # Optional across versions. An unreadable project must not fail an update check.
        return None


def render(report: dict, informational: tuple[str, ...]) -> list[str]:
    lines = []
    info, issue = _("提示"), _("问题")
    states = list(report["install_state"]["clients"].values())
    mixed = {row["plugin"] for state in states for row in state["conflicts"]}
    shown = {row["path"] for state in states for row in state["installs"]
             if any(row["plugin"] == conflict["plugin"] for conflict in state["conflicts"])}
    diagnostics = report["diagnostics"]
    for item in diagnostics["issues"]:
        kind = item["issue"]
        if kind == "duplicate" and item["plugin"] in mixed:
            continue
        if kind == "incomplete" and any(s["state"] in ("partial", "dev") and s["missing"] for s in states):
            continue  # install_state already lists the missing plugins
        label = info if kind in informational else issue
        lines.append(f"  [{label}·{kind}] {item['plugin'] or ''} {item['detail']}".rstrip())
    for item in diagnostics["legacy"]:
        if item["path"] not in shown:
            lines.append(f"  [{info}·legacy] {item['kind']} {item['name']}: {item['path']}")
    capability = report.get("capability_doctor", {})
    for key, label in (("issues", issue), ("warnings", info)):
        lines.extend(f"  [{label}] {text}" for text in capability.get(key, []))
    for drift in report["capabilities"]:
        client = drift["client"]
        for key in ("missing", "different", "stale", "dangling", "missing_env"):
            lines.extend(f"  [{issue}·{client}] {key} {safe_detail(value)}" for value in drift.get(key, []))
        if drift.get("coupled"):
            lines.append(_("  [{0}·{1}] 安装记录指向另一个包目录。").format(issue, client))
        if set(drift) == {"client", "in_sync"}:
            lines.append(_("  [{0}·{1}] 无法比较，请核对项目的能力声明。").format(info, client))
    return [_("诊断："), *lines] if lines else []
