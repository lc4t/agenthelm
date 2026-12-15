"""Scope view of a native-package sync (#67): which entries are user-level, which the project declares as project-level,
what a narrowing would take away from other projects, and how the preview groups them.

Pure helpers over plain data so the preview and ``--apply`` read one plan: ``agent_pack_native_package.plan_project``
decides, this module only describes. Nothing here writes. Output never carries configuration values.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import sys

RUNTIME_DIR = Path(__file__).resolve().parent
if str(RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(RUNTIME_DIR))
from i18n_agent_pack import _, N_  # noqa: E402

INTERFACE_REQUIRES = (("agent-pack.native-state", "read", 1, 2),)

SCOPE_FILTERS = ("user", "project", "all")
STATE_SCHEMA = 1

# store ids (the ``store`` field of an operation); a later store is added only with the code that writes it
USER_SKILLS, USER_MCP = "claude-user-skills", "claude-user"
PROJECT_SKILLS, LOCAL_MCP, FILE_MCP = "project-skills", "claude-local", "project-file"

STORE_TITLE = {
    USER_SKILLS: N_("用户级 · 对所有项目生效"),
    USER_MCP: N_("用户级 · 对所有项目生效"),
    PROJECT_SKILLS: N_("项目级 · 仅此项目 · .claude/skills"),
    LOCAL_MCP: N_("项目级 · 仅此项目 · local（~/.claude.json，不进版本库）"),
    FILE_MCP: N_("项目级 · 仅此项目 · 项目文件 .mcp.json"),
}
STORE_ORDER = (USER_SKILLS, USER_MCP, LOCAL_MCP, FILE_MCP, PROJECT_SKILLS)


def normalize_scope(scope: str | None) -> str:
    value = scope or "all"
    if value not in SCOPE_FILTERS:
        raise ValueError(f"unknown --scope: {value} (choose from {', '.join(SCOPE_FILTERS)})")
    return value


def other_projects(home: Path, package: str) -> list[dict[str, Any]]:
    """Ownership records of the other projects synced on this machine (``~/.claude/agent-pack/state/*.json``).

    Only projects that were synced here are visible; a project never synced on this machine cannot be counted.
    """
    directory = home / ".claude" / "agent-pack" / "state"
    found: list[dict[str, Any]] = []
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.json")):
        if path.stem == package or path.is_symlink():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("schema_version") != STATE_SCHEMA:
            continue
        skills = data.get("skills")
        mcps = data.get("mcps")
        # A matching personal entry is visible for impact counts but carries no ownership.
        declared = data.get("declared_mcps", [])
        declared = {n for n in declared if isinstance(n, str)} if isinstance(declared, list) else set()
        found.append({"package": path.stem,
                      "skills": {name for name in skills if isinstance(name, str)} if isinstance(skills, list) else set(),
                      "mcps": declared | (set(mcps) if isinstance(mcps, dict) else set())})
    return found


def narrowing_entry(kind: str, name: str, from_store: str, to_store: str, others: list[dict[str, Any]]) -> dict[str, Any]:
    key = "skills" if kind == "skill" else "mcps"
    return {"kind": kind, "name": name, "from_store": from_store, "to_store": to_store,
            "other_projects": len(others),
            "also_declared_by": sorted(item["package"] for item in others if name in item[key]),
            "counted_from": "state", "status": "not-applied"}


def narrowing_note() -> str:
    return _("只统计在本机同步过的项目（~/.claude/agent-pack/state），未同步过的项目看不到，也无法计入")


# ---------------------------------------------------------------- preview text

def _line(operation: dict[str, Any]) -> str:
    target = operation.get("to") or operation.get("from", "")
    return f"- {operation['action']}: {operation.get('name', '')} -> {target}"


def grouped_lines(value: dict[str, Any]) -> list[str]:
    """Operations of a scope-aware preview, one heading per store (user level first)."""
    lines: list[str] = []
    operations = value.get("operations", [])
    unscoped = [item for item in operations if "store" not in item]
    for item in unscoped:
        lines.append(_line(item))
    for store in STORE_ORDER:
        group = [item for item in operations if item.get("store") == store]
        if not group:
            continue
        lines.append(f"[{_(STORE_TITLE[store])}]")
        lines.extend("  " + _line(item) for item in group)
    return lines


def narrowing_lines(value: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for item in value.get("narrowing", []):
        known = item["other_projects"]
        lines.append("~ " + _("收窄：{n} 个项目将不再看到 {kind} {name}").format(
            n=known, kind=item["kind"], name=item["name"]))
        if item["also_declared_by"]:
            lines.append("  " + _("其中也声明了它的项目记录：{names}").format(names=", ".join(item["also_declared_by"])))
        if item.get("status") == "planned":
            lines.append("  " + _("用户级原条目将归档到恢复目录（可取回）"))
        else:
            lines.append("  " + _("本次不改动用户级原条目"))
    return lines


def skipped_lines(value: dict[str, Any]) -> list[str]:
    return ["~ " + _("跳过 {kind} {name}（{client}）：{reason}").format(
        kind=item["kind"], name=item["name"], client=item["client"], reason=_(REASONS.get(item["reason"], item["reason"])))
        for item in value.get("skipped", [])]


REASONS = {
    "project-skills-symlink": N_("项目 .claude/skills 或 .claude 是符号链接，未写入"),
    "skill-source-outside-project": N_("Skill 源目录不在项目内，未写入"),
    "local-structure-unrecognized": N_("~/.claude.json 里按项目路径存放的条目结构无法识别，未写入"),
    "target-not-writable": N_("目标位置不可写，未写入"),
    "mcp-json-symlink": N_(".mcp.json 是符号链接，未写入"),
    "mcp-json-unreadable": N_(".mcp.json 无法解析，未写入"),
    "project-write-unavailable": N_("项目级写入尚未提供；不会回退写入用户级"),
    "project-native": N_("Skill 由项目 .agents/skills 原生加载，不写用户级包"),
    "client-project-unsupported": N_("该客户端的项目级 MCP 写入尚未提供；不会回退写入用户级"),
}


def skipped_warning(item: dict[str, str]) -> str:
    """The warning for one skipped project-declared entry (a client whose project level is not written yet)."""
    return _("{kind} {name} 声明为项目级，对 {client} 跳过：{reason}").format(
        kind=item["kind"], name=item["name"], client=item["client"], reason=_(REASONS.get(item["reason"], item["reason"])))


def undeclared_warning(names: list[str]) -> str:
    return _("为项目里不存在的条目声明了作用域：{names}").format(names=", ".join(names))


def project_replace_warning(count: int) -> str:
    return _("替换 {n} 个项目级 MCP 条目；它们只对本项目生效（被替换的原文件进恢复目录）").format(n=count)


# ---------------------------------------------------------------- migration and shadowing

def migration_entry(kind: str, name: str, direction: str, from_store: str, to_store: str, *,
                    write_new: str, retire: dict[str, str]) -> dict[str, Any]:
    """One entry whose declared scope changed: write the new location, then retire the old one.

    ``direction`` is ``narrow`` (user -> project) or ``widen`` (project -> user). A Skill's old location is
    archived by the same plan; an MCP entry's old location is only named (``manual``), never edited here.
    """
    return {"kind": kind, "name": name, "direction": direction, "from_store": from_store, "to_store": to_store,
            "steps": [{"step": "write-new", "action": write_new}, {"step": "retire-old", **retire}]}


def migration_lines(value: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for item in value.get("migrations", []):
        arrow = _("收窄") if item["direction"] == "narrow" else _("放宽")
        lines.append("~ " + _("作用域迁移（{direction}）：{kind} {name}").format(
            direction=arrow, kind=item["kind"], name=item["name"]))
        new, old = item["steps"]
        lines.append("  1. " + _("写入新位置：{action}").format(action=new["action"]))
        if old["action"] == "manual":
            lines.append("  2. " + _("从旧位置退役（不自动编辑，请手工执行）：{command}").format(command=old["command"]))
        elif old["action"] == "none":
            lines.append("  2. " + _("旧位置不由本包创建，不退役"))
        else:
            lines.append("  2. " + _("从旧位置退役：{action}").format(action=old["action"]))
    return lines


def widen_warning(kind: str, name: str) -> str:
    return _("放宽：此后所有项目都会看到 {kind} {name}").format(kind=kind, name=name)


def _inventory():
    import agent_pack_inventory  # noqa: PLC0415 - read-only observation layer (M1); only its precedence rules are used

    return agent_pack_inventory


def _template(path: str) -> str:
    """A declared store path as the store name the precedence layer compares: ``<project>/`` is dropped."""
    return path.removeprefix("<project>/")


def skill_shadow(name: str, client: str | None = None) -> dict[str, Any] | None:
    """A project-level Skill that a same-name user-level Skill outranks, by the precedence the inventory layer
    already encodes (declared per client in ``precedence``; for Claude: personal over project, from the official Skills
    documentation). None when the documentation states no precedence."""
    import agent_pack_clients  # noqa: PLC0415 - shipped next to this file

    client = client or _native_client()
    inventory = _inventory()
    user = next(store for store in agent_pack_clients.stores(client, "skills") if store["scope"] == "user")
    project = next(store for store in agent_pack_clients.stores(client, "skills") if store["scope"] == "project")
    group = [{"scope": "user", "store": user["path"]}, {"scope": "project", "store": _template(project["path"])}]
    effective = inventory._skill_effective(client, group)
    if effective.get("evidence") == "unknown" or not effective.get("store"):
        return None
    return {"kind": "skill", "name": name, "client": client, "effective_store": effective["store"],
            "shadowed_store": _template(project["path"]), "rule": effective["rule"], "evidence": effective["evidence"],
            "source_url": effective["source_url"], "advisory": True}


def mcp_shadow(name: str, project_store: str, client: str | None = None) -> dict[str, Any] | None:
    """A same-name user-level MCP entry next to the new project-level one. Only a ``local`` winner is
    concluded (``.mcp.json`` depends on a per-project approval this version does not read)."""
    import agent_pack_clients  # noqa: PLC0415 - shipped next to this file

    client = client or _native_client()
    inventory = _inventory()
    user_path = agent_pack_clients.user_mcp_store(client)["path"]
    scope = "local" if project_store == "local" else "project"
    group = [{"scope": "user", "store": user_path}, {"scope": scope, "store": project_store}]
    effective = inventory._mcp_effective(client, group)
    if effective.get("evidence") == "unknown" or not effective.get("store"):
        return None
    return {"kind": "mcp", "name": name, "client": client, "effective_store": effective["store"],
            "shadowed_store": user_path, "rule": effective["rule"], "evidence": effective["evidence"],
            "source_url": effective["source_url"], "advisory": True}


def _native_client() -> str:
    import agent_pack_clients  # noqa: PLC0415 - shipped next to this file

    return agent_pack_clients.ids_with_sync("native-package")[0]


def project_skills_replace_warning(count: int) -> str:
    return _("替换 {n} 个项目级 Skill；它们只对本项目生效（被替换的原件进恢复目录）").format(n=count)


def sync_folder_warning(service: str | None) -> str:
    return _("项目位于同步盘（{service}）：项目级 Skill 改为复制而不是符号链接（同步盘对符号链接的行为未核实）").format(
        service=service or "?")


def shadow_warning(item: dict[str, Any]) -> str:
    return _("{kind} {name}：{shadowed} 的同名项被 {winner} 优先（{rule}，仅建议）").format(
        kind=item["kind"], name=item["name"], shadowed=item["shadowed_store"], winner=item["effective_store"],
        rule=item["rule"])
