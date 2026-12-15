"""One project, one static ref, one Claude Code setting. No probes or client invocations."""
from __future__ import annotations

import json
import re
from pathlib import Path

import agent_pack_config as core
import agent_pack_ext_common as ext
import agent_pack_guard as guard
import agent_pack_inventory as inv
import agent_pack_static_inventory as static
import agenthelm_routes as routes
from agent_pack_capability_state import readiness, strict_json
from i18n_agent_pack import _

SKILL = "skillOverrides"
MCP = "disabledMcpServers"
STATES = ("on", "name-only", "user-invocable-only", "off")
ERRORS = (ValueError, KeyError, IndexError, TypeError, AttributeError, RuntimeError, OSError, core.AgentPackError)


class Blocked(ValueError):
    pass


def refresh(home: Path, projects: list[Path]):
    return static.observe_projects(home, projects)


def _member(text, start, key):
    """Locate a member value without serializing unrelated sections (notably other projects)."""
    decoder = json.JSONDecoder()
    pos = start + 1
    while True:
        pos = re.compile(r"\s*").match(text, pos).end()
        if text[pos] == "}":
            return None
        start_key = pos
        name, pos = decoder.raw_decode(text, pos)
        pos = re.compile(r"\s*:\s*").match(text, pos).end()
        _, end = decoder.raw_decode(text, pos)
        if name == key:
            return pos, end, start_key
        pos = re.compile(r"\s*").match(text, end).end()
        if text[pos] == "}":
            return None
        pos += 1


def _disable(raw, keys, name):
    """Insert at the first absent level, or change one leaf. Save no arbitrary text for undo."""
    text = (raw if raw is not None else b"{}").decode()
    pos = len(text) - len(text.lstrip())
    data = strict_json(text.encode())
    skill = keys[0] == SKILL
    prior = ""
    inserted = len(keys)
    for i, key in enumerate(keys):
        if not isinstance(data, dict):
            raise Blocked("invalid-setting")
        span = _member(text, pos, key)
        if span is None:
            inserted = i
            value = "off" if skill else [name]
            for subkey in reversed(keys[i:]):
                value = {subkey: value}
            addition = json.dumps(value, separators=(",", ":"))[1:-1] + ("," if data else "")
            pos += 1
            end = pos
            break
        pos, end, _ = span
        data = data[key]
    else:
        if skill:
            if data not in STATES or data == "off":
                raise Blocked("invalid-or-disabled")
            prior = json.dumps(data)
            if text[pos:end] != prior:
                raise Blocked("noncanonical-setting")
            addition = '"off"'
        else:
            if not isinstance(data, list) or not all(isinstance(n, str) for n in data) or name in data:
                raise Blocked("invalid-or-disabled")
            pos += 1
            end = pos
            addition = json.dumps(name) + ("," if data else "")
    result = (text[:pos] + addition + text[end:]).encode()
    strict_json(result)
    return result, {"offset": pos, "length": len(addition), "prior": prior, "created": raw is None,
                    "inserted": inserted}


def _undo(raw, keys, name, edit):
    if raw is None:
        raise Blocked("missing-setting")
    pos, length, prior = edit["offset"], edit["length"], edit["prior"]
    if (prior not in ["", *(json.dumps(x) for x in STATES[:-1])]
            or type(edit["inserted"]) is not int or not 0 <= edit["inserted"] <= len(keys)
            or type(edit["created"]) is not bool
            or bool(prior) != (keys[0] == SKILL and edit["inserted"] == len(keys))):
        raise Blocked("invalid-receipt")
    text = raw.decode()
    old = None if edit["created"] else (text[:pos] + prior + text[pos + length:]).encode()
    try:
        if _disable(old, keys, name) == (raw, edit):
            return old
    except (ValueError, IndexError, AttributeError):
        pass

    # A client may update unrelated counters or reformat its store between sessions.
    # Only a fresh plan may undo the exact disabled leaf. Preserve all other sections verbatim.
    current = strict_json(raw)
    data = current
    pos = len(text) - len(text.lstrip())
    parents = []
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            raise Blocked("setting-changed")
        pos, end, start = _member(text, pos, key)
        parents.append((start, end, len(data)))
        data = data[key]
    if keys[0] == SKILL:
        if data != "off":
            raise Blocked("setting-changed")
        replacement = prior
    else:
        if (not isinstance(data, list) or not all(isinstance(k, str) for k in data)
                or data.count(name) != 1):
            raise Blocked("setting-changed")
        remaining = [k for k in data if k != name]
        replacement = json.dumps(remaining) if remaining or edit["inserted"] == len(keys) else ""
    if not replacement:
        # Remove only empty containers introduced by this edit, stopping at the first sibling.
        for i in reversed(range(edit["inserted"], len(keys))):
            pos, end, size = parents[i]
            if size > 1:
                left = len(text[:pos].rstrip())
                right = len(text) - len(text[end:].lstrip())
                if text[left - 1] == ",":
                    pos = left - 1
                elif text[right] == ",":
                    end = right + 1
                break
    old = (text[:pos] + replacement + text[end:]).encode()
    if strict_json(_disable(old, keys, name)[0]) != current:
        raise Blocked("setting-changed")
    return None if edit["created"] and not strict_json(old) else old


def _shared_setting(projects, setting):
    return any(candidate != setting and candidate.resolve() == setting
               for candidate in (p / ".claude/settings.local.json" for p in projects))


def _plan(home, projects, selected, client, ref, action, manager, plan):
    roots = {core.project_id(p): p for p in projects}
    if selected not in roots or home in projects or any(home.is_relative_to(p) for p in projects):
        raise Blocked("invalid-project")
    root = roots[selected]
    report = refresh(home, projects)
    plan["snapshot_id"] = report["snapshot_id"]
    try:
        row = static.resolve_ref(report, ref, project_id=selected)
    except ValueError:
        raise Blocked("refresh-static") from None
    if row["ref"] != ref or row["client"] != client or action not in ("disable", "enable", "restore"):
        raise Blocked("selection-mismatch")
    skill = row["kind"] == "skill"
    name = row["name"]
    plan.update({key: row[key] for key in ("ref", "kind", "scope", "source_id", "logical_id", "file_id",
                                           "project_id", "revision", "source_kind")})
    plan["manual"] = ("/plugin" if row["source_kind"] == "plugin" else "/skills" if skill else "/mcp")
    plan["review"] = "new-session" if skill else "new-session-check-project-approval"
    if client != core.native_package_client():
        plan["manual"] = row.get("store") if row["source_kind"] == "native" else "plugin-manager"
        raise Blocked("client-read-only")
    if row["source_kind"] != "native" or row["scope"] != "project" or row["project_id"] != selected:
        raise Blocked("unsupported-source-or-scope")
    if (not name or not re.fullmatch(r"[\w-]+", name) or row["logical_name"] != name
            or not row["revision"] or row["status"]["configured"]["state"] != "yes"
            or row["via_symlink"] or row.get("issues") or row["evidence"] != "file"):
        raise Blocked("unsafe-definition")
    if not skill and name in ("workspace", "claude-in-chrome", "computer-use"):
        raise Blocked("reserved-name")
    plan["aliases"] = [{k: a[k] for k in ("refs", "clients", "project_ids", "file_id")}
                       for a in report["shared_sources"] if a["file_id"] == row["file_id"]]
    if skill:
        plan["routes"] = routes.route_impacts(manager, report, projects, ref)
    rows = report["skills" if skill else "mcps"]
    plan["conflicts"] = [other["ref"] for other in rows if other["ref"] != ref and other["client"] == client
                         and selected in other["project_ids"] and name in (other["name"], other["logical_name"])
                         and not (skill and other["source_kind"] == "plugin")]
    if plan["conflicts"]:
        raise Blocked("name-collision")
    if any(a["project_ids"] != [selected] for a in plan["aliases"]):
        raise Blocked("shared-project-source")
    if any(u["client"] == client and u["project_id"] in (None, selected) for u in report["unknown"]):
        raise Blocked("incomplete-inventory")
    if skill and plan["routes"]["unknown_projects"]:
        raise Blocked("unknown-routes")

    source = root / ".claude/skills" / name / "SKILL.md" if skill else root / ".mcp.json"
    setting = root / ".claude/settings.local.json" if skill else home / ".claude.json"
    if skill and _shared_setting(projects, setting):
        raise Blocked("shared-setting")
    keys = [SKILL, name] if skill else ["projects", str(root), MCP]
    receipt = home / ".agent-pack/control" / (ref + ".json")
    files = {"source": guard.capture(source), "setting": guard.capture(setting, True),
             "receipt": guard.capture(receipt, True)}
    if files["source"].raw is None:
        raise Blocked("missing-definition")
    if skill:
        for base in (home, root):
            path = base / ".claude/commands" / (name + ".md")
            files["command-" + ("user" if base == home else "project")] = guard.capture(path)
            if path.exists():
                raise Blocked("command-collision")
    else:
        files["source"].object()
    for key, path in (("user", home / ".claude/settings.json"), ("project", root / ".claude/settings.json"),
                      ("local", root / ".claude/settings.local.json")):
        if path != setting:
            files[key] = guard.capture(path)
            files[key].object()
    data = files["setting"].object()
    if skill:
        overrides = data.get(SKILL, {})
        if not isinstance(overrides, dict) or any(v not in STATES for v in overrides.values()):
            raise Blocked("invalid-setting")
    else:
        sections = data.get("projects", {})
        if not isinstance(sections, dict) or not isinstance(sections.get(str(root), {}), dict):
            raise Blocked("invalid-setting")
        if row["status"]["approved"]["reason"] == "unreadable-settings":
            raise Blocked("invalid-approval")
    binding = {"schema": 1, "ref": ref, "revision": row["revision"], "project_id": selected,
               "source": files["source"].token, "setting": keys[-1] if not skill else SKILL}
    current = files["setting"].raw
    if action == "disable":
        if files["receipt"].raw is not None:
            raise Blocked("receipt-exists")
        after, edit = _disable(current, keys, name)
        record = {**binding, "edit": edit}
    else:
        record = files["receipt"].object()
        if not record or any(record.get(k) != v for k, v in binding.items()):
            raise Blocked("missing-or-stale-receipt")
        after = _undo(current, keys, name, record["edit"])
    plan.update(status="ready", name=name, store=row["store"], setting=binding["setting"], checks={k: f.token for k, f in files.items()},
                effects={"client": client, "project_id": selected, "source_changed": False,
                         "approval_changed": False, "restores_previous": action != "disable"})
    return files, after, record


def control(home: Path, projects: list[Path], *, selected_project_id: str, client: str, ref: str, action: str,
            manager: Path | None = None, apply=False, expect_plan=None):
    """D1 entry point. Only the digest crosses the preview boundary. Never accept a supplied report or plan."""
    plan = {"status": "blocked", "selected_project_id": (selected_project_id if
            re.fullmatch(r"p-[a-f0-9]{32}", str(selected_project_id)) else None), "client": client, "action": action,
            "manual": "inventory --static", "review": "new-session"}
    try:
        home = home.expanduser().resolve(strict=True)
        projects = [p.expanduser().absolute() for p in projects]
        if any(p.resolve(strict=True) != p for p in projects):
            raise Blocked("project-alias")
        files, after, record = _plan(home, projects, selected_project_id, client, ref, action, manager, plan)
    except Blocked as exc:
        plan["reason"] = str(exc)
    except ERRORS:
        plan["reason"] = "unsafe-or-invalid-config"
    plan["plan_digest"] = ext.plan_digest(plan)
    result = {"schema_version": 1, "mode": "apply" if apply else "preview", "plan": plan, "applied": None}
    if not apply:
        return result
    if plan["status"] != "ready" or expect_plan != plan["plan_digest"]:
        result["applied"] = {"status": "refused", "written": False, "reason": "refresh-and-confirm"}
        return result

    def validate():
        fresh = control(home, projects, selected_project_id=selected_project_id, client=client, ref=ref,
                        action=action, manager=manager)
        if fresh["plan"]["plan_digest"] != expect_plan:
            raise guard.Changed("stale-plan")

    tx = guard.Transaction(files)
    try:
        validate()
        if action == "disable":
            tx.json("receipt", record)

        # Only our private receipt may have changed. Check the same A1 and C1 evidence before publishing.
        def verify_selection():
            snapshot = refresh(home, projects)
            if "routes" in plan and _shared_setting(projects, files["setting"].path):
                raise guard.Changed("shared-setting")
            if snapshot["snapshot_id"] != plan["snapshot_id"]:
                raise guard.Changed("stale-snapshot")
            if "routes" in plan and routes.route_impacts(manager, snapshot, projects, ref) != plan["routes"]:
                raise guard.Changed("route-drift")

        tx.write("setting", after, before_commit=verify_selection)
        snapshot = refresh(home, projects)
        row = static.resolve_ref(snapshot, ref, project_id=selected_project_id, revision=plan["revision"])
        facts = readiness(snapshot, row)
        if (row["status"]["enabled"]["state"] == "no") != (action == "disable"):
            raise guard.Changed("readback-mismatch")
        if action != "disable":
            tx.write("receipt", None)
        tx.check()
        result["applied"] = {"status": "applied", "written": True, "readback": {"ok": True,
                             "snapshot_id": snapshot["snapshot_id"], "readiness": facts}}
    except Exception as exc:
        result["applied"] = guard.failure(exc, tx.rollback())
    return result


def run(args, home, manager):
    if args.action == "refresh":
        try:
            report = refresh(home, args.project)
        except ERRORS:
            print(json.dumps({"error": "invalid-project-or-config"}))
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.output == "json" else static.render_text(report))
        return 0
    result = control(home, args.project, selected_project_id=args.selected_project_id, client=args.client,
                     ref=args.ref, action=args.action, manager=manager, apply=args.apply, expect_plan=args.expect_plan)
    plan, applied = result["plan"], result["applied"]
    if args.output == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_("项目 {0} · 客户端 {1} · 操作 {2}").format(plan["selected_project_id"], args.client, args.action))
        if plan.get("ref"):
            print(plan["ref"], plan["kind"], plan["scope"], plan.get("name", ""), plan.get("setting", ""))
        if plan.get("routes"):
            print(_("路由影响与未确认项目"), json.dumps(plan["routes"], ensure_ascii=False))
        if plan.get("aliases"):
            print(_("共享来源（保留原文件）"), json.dumps(plan["aliases"], ensure_ascii=False))
        if plan["status"] == "ready":
            print(_("仅修改项目开关。请在新会话复核，MCP 可能仍需批准。"))
            print(_("计划指纹：{0}").format(plan["plan_digest"]))
            if not applied:
                print("--apply --expect-plan", plan["plan_digest"])
        else:
            print(_("已阻止 [{0}]，请在客户端核对 {1}。").format(plan["reason"], plan["manual"]))
        if applied:
            print(_("结果：{0}").format(applied["status"]), applied.get("reason", ""))
            if applied.get("unrestored"):
                print(_("未恢复项：{0}").format(", ".join(applied["unrestored"])))
    return int(plan["status"] != "ready" or bool(applied and applied["status"] != "applied"))
