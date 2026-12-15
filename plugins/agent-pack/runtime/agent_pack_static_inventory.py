"""Explicit-directory inventory. File observations only, never a client probe or a write plan.

The legacy report remains a single-project interface for existing consumers. This view reads user stores once,
keeps local sections bound to their selected directory and publishes only an allowlist of fields.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import agent_pack_clients as registry
import agent_pack_capability_state as capability
import agent_pack_config as core
import agent_pack_inventory as inv
import agent_pack_mcp_target as targets
import agent_pack_store_read as stores
from i18n_agent_pack import _


class InvalidProject(ValueError):
    """One-based input index, so an invalid path never appears in diagnostics."""


def _id(prefix: str, *parts) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":")).encode()
    return prefix + "-" + hashlib.sha256(raw).hexdigest()[:32]


def _label(value: str | None) -> str | None:
    if not value:
        return None
    if (not re.fullmatch(r"[\w.@+ -]{1,128}", value) or core.looks_like_token(value)
            or core.SECRET_VALUE_RE.search(value)):
        return inv.REDACTED
    return value


def resolve_ref(report: dict, ref: str, *, project_id: str | None = None, revision: str | None = None,
                snapshot_id: str | None = None) -> dict:
    """Resolve against a freshly read static snapshot. Never treat a legacy ref as a project selector."""
    if not ref or report.get("mode") != "static" or report.get("schema_version") != 1:
        raise ValueError("invalid-ref")
    if snapshot_id is not None and snapshot_id != report["snapshot_id"]:
        raise ValueError("stale-snapshot")
    if project_id is not None and project_id not in {p["project_id"] for p in report["projects"]}:
        raise ValueError("unknown-project")
    matches = [row for key in ("skills", "mcps") for row in report[key]
               if ref in (row["ref"], row["legacy_ref"]) and (project_id is None or project_id in row["project_ids"])]
    if len(matches) != 1:
        raise ValueError("ambiguous-ref" if matches else "ref-not-found")
    row = matches[0]
    if ref == row["legacy_ref"] and row["project_id"] and project_id is None and len(report["projects"]) > 1:
        raise ValueError("project-required")
    if revision is not None and (not revision or revision != row["revision"]):
        raise ValueError("stale-revision")
    return row


def _shared(entries: list[dict]) -> list[dict]:
    files: dict[str, list[dict]] = {}
    for row in entries:
        if row["file_id"]:
            files.setdefault(row["file_id"], []).append(row)
    result = []
    for fid, rows in files.items():
        if len({(r["source_id"], r["client"]) for r in rows}) < 2:
            continue  # several server keys in a single store do not imply several readers
        result.append({"file_id": fid, "refs": sorted(r["ref"] for r in rows),
                       "clients": sorted({r["client"] for r in rows}),
                       "project_ids": sorted({p for r in rows for p in r["project_ids"]}),
                       "stores": sorted({r.get("path", r["store"]) for r in rows}), "hint_only": True})
    return result


def _comparisons(rows: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["logical_id"], []).append(row)
    result = []
    for logical_id, members in groups.items():
        if len(members) < 2:
            continue
        verdict = targets.relation([r["_target"] for r in members])
        if verdict["relation"] == "same" and len({r["project_id"] for r in members}) > 1:
            target = members[0]["_target"]["parts"]["target"]
            if target[0] in ("binary", "script") and not Path(target[1]).is_absolute():
                verdict = {"relation": "unknown", "differs_in": [], "reasons": ["launch-context-unknown"]}
        result.append({"logical_id": logical_id, "name": members[0]["name"], "hint_only": True,
                       "refs": sorted(r["ref"] for r in members), "target_relation": verdict["relation"],
                       "differs_in": verdict["differs_in"], "reasons": verdict["reasons"]})
    return result


def observe_projects(home: Path, projects: list[Path], clients: list[str] | None = None, types: str = "all",
                     scope: str = "all", *, include_description: bool = False) -> dict:
    """No upward discovery, hooks, Profile, authentication or persisted cache."""
    return _observe(home, projects, clients, types, scope, include_description=include_description)


def _observe(home, projects, clients, types, scope, *, include_description=False, capture=None):
    """The probe may capture the selected raw definition in memory. Never attach it to the report."""
    home = home.expanduser().resolve()
    settings = capability.Settings(home)
    roots: dict[str, Path] = {}
    for index, path in enumerate(projects, 1):
        try:
            path = path.expanduser().resolve(strict=True)
            if not path.is_dir():
                raise InvalidProject(index)
            roots.setdefault(core.project_id(path), path)
        except (OSError, RuntimeError):
            raise InvalidProject(index) from None
    if not roots:
        raise InvalidProject(1)
    requested = clients or inv.CLIENTS
    chosen = [c for c in inv.ALL_CLIENTS if c in requested or "all" in requested]
    if set(requested) - {*inv.ALL_CLIENTS, "all"} or types not in inv.TYPES or scope not in inv.SCOPES:
        raise ValueError("invalid-filter")
    skills, mcps, unknown = [], [], []
    claims = inv._state_claims(home) if scope != "project" and any(
        d.get("managed_by") for c in chosen for k in ("skills", "mcp") for d in registry.stores(c, k)) else {}
    configs = {}

    def read_store(client: str, kind: str, decl: dict, pid: str | None, source: str,
                   plugin: dict | None = None) -> None:
        project = roots.get(pid)
        store, level = decl["path"], decl["scope"]
        path = plugin["root"] / decl["filename"] if plugin else inv.resolve_store(store, home, project)
        boundary = project if level == "project" else None
        if plugin:
            boundary = plugin["root"]
        base = {"client": client, "scope": level, "project_id": pid, "store": store}
        source_id = _id("s", pid, store, str(path))

        def problem(reason: str) -> None:
            unknown.append({**base, "reason": reason})

        def entry(name: str, file: Path, value, logical: str) -> dict:
            fid = inv.file_identity(file)
            ref = _id("r", kind, client, level, source_id, name)
            state = claims.get((kind + "s", name), []) if decl.get("managed_by") else []
            owner = state[0][1] if len(state) == 1 else None
            claim = ("ambiguous" if len(state) > 1 else "recorded" if owner else "legacy" if state else "unknown")
            legacy = inv.entry_ref({**base, "name": name}, kind) if source == "native" and _label(name) == name else None
            resolved = file.resolve()
            return {**base, "kind": kind, "name": _label(name), "logical_name": _label(logical),
                    "logical_id": _id("l", kind, logical), "ref": ref, "legacy_ref": legacy,
                    "project_ids": [pid] if pid else list(roots), "source_kind": source, "source_id": source_id,
                    "file_id": fid, "via_symlink": resolved != file,
                    "revision": _id("v", ref, fid, resolved, value, state, plugin) if fid and value is not None else None,
                    "ownership": {"status": claim, "project_id": owner},
                    "plugin": {"name": plugin["name"], "version": plugin["version"]} if plugin else None,
                    "loaded": "unknown", "evidence": "file"}

        reason = core.path_problem(path, boundary)
        if reason:
            problem(reason)
            return
        if kind == "skill":
            if not path.exists():
                return
            if not path.is_dir():
                problem("not-a-directory")
                return
            for child in sorted(path.iterdir()):
                if child.name.startswith("."):
                    continue
                file = child / "SKILL.md"
                reason = core.path_problem(child, boundary)
                if not reason and child.is_dir():
                    reason = core.path_problem(file, boundary)
                if reason:
                    problem(reason)
                    continue
                item = inv.observe_skill(child, client, level, store, home, project, {}, {}, include_description,
                                         inspect_origin=False)
                if not item:
                    continue
                meta = item["frontmatter"] or {}
                row = entry(child.name, file, item["content_sha256"], meta.get("name") or child.name)
                row.update({key: item[key] for key in ("content_sha256", "is_symlink", "description_bytes", "issues",
                                                       "evidence", "frontmatter_ok")})
                row["path"] = store + "/" + (row["name"] or inv.REDACTED)
                row["version"] = _label(item["version"]) or (plugin or {}).get("version")
                if include_description:
                    row["description"] = meta.get("description")
                row["status"] = settings.observe(row, decl, project, plugin, child.name)
                skills.append(row)
            return
        key = (path, decl["format"])
        if key not in configs:
            reader = capability.read_config if capture is not None else stores.read_object
            configs[key] = reader(decl["format"], path)
        data, reason = configs[key]
        if reason:
            problem(reason)
        if data is None:
            return
        root_key = decl["root_key"]
        if "#" in store:
            servers, valid = stores.section_servers(data, store.split("#", 1)[1], project, root_key)
            if not valid:
                problem("claude-local-structure-unrecognized")
                return
        else:
            servers = data.get(root_key, {})
        if not isinstance(servers, dict):
            problem("unexpected-structure")
            return
        options = registry.mcp_options(client)
        for name, raw in sorted(servers.items()):
            row = entry(name, path, raw, name)
            # Keep distinct absolute project paths during private comparison. No target label is exported.
            item = inv.normalize_mcp(name, raw, client, level, store, home, {}, bool(decl.get("trust_required")),
                                     "url" if plugin else options["remote_url_key"], options["disabled_key"])
            row.update({key: item[key] for key in ("transport", "evidence", "notes", "_target")})
            row["target_kind"] = (item["target"] or {}).get("kind", "unknown")
            row["enabled"] = False if item["loaded"] == "no" else "unknown"
            row["status"] = settings.observe(row, decl, project, plugin, name, raw)
            if client == core.native_package_client() and level == "user" and source == "native":
                # One global definition, one independent observation per selected directory.
                row["project_enabled"] = {key: settings.claude_disabled(root, name) or capability.fact()
                                          for key, root in roots.items()}
            if decl.get("approval_required") and row["status"]["approved"]["state"] == "unknown":
                row["notes"].append("project-approval-unknown")
            if capture is not None:
                capture(row["ref"], raw)
            mcps.append(row)

    for client in chosen:
        for kind, key in (("skill", "skills"), ("mcp", "mcp")):
            if types not in ("all", key):
                continue
            for source, declarations in (("native", registry.stores(client, key)),
                                         ("compat", registry.compat_reads(client, key))):
                for decl in declarations:
                    user = decl["scope"] == "user"
                    if scope != "all" and user != (scope == "user"):
                        continue
                    if client == inv.DESKTOP:
                        if not inv.desktop_store():
                            unknown.append({"client": client, "store": inv.DESKTOP_STORE_NAME, "scope": "user",
                                            "project_id": None, "reason": "platform-unsupported"})
                            continue
                        decl = {**decl, "path": inv.desktop_store()}
                    for pid in [None] if user else roots:
                        try:
                            read_store(client, kind, decl, pid, source)
                        except (OSError, RuntimeError):
                            unknown.append({"client": client, "store": decl["path"], "scope": decl["scope"],
                                            "project_id": pid, "reason": "unreadable"})
        if scope == "project":
            continue
        # Only declared package locations. A package on disk is a candidate, not proof of installation or activation.
        try:
            parent = registry.package_dir(client, home)
            packages = set(parent.iterdir()) if parent and parent.is_dir() else set()
            packages.update(core._client_marketplace_plugins(client, home))
            for root in sorted(packages):
                if not root.is_relative_to(home) or not root.is_dir() or root.name.startswith("."):
                    continue
                manifest, reason = stores.read_json_object(root / "plugin.json")
                if reason:
                    unknown.append({"client": client, "store": "plugins", "scope": "user",
                                    "project_id": None, "reason": reason})
                if not manifest or not isinstance(manifest.get("name"), str):
                    continue
                version = manifest.get("version")
                plugin = {"root": root, "name": _label(manifest["name"]),
                          "version": _label(version) if isinstance(version, str) else None}
                for kind, filename in (("skill", "skills"), ("mcp", "mcp.json")):
                    if types in ("all", "skills" if kind == "skill" else "mcp"):
                        label = "/".join(_label(part) or inv.REDACTED for part in root.relative_to(home).parts)
                        decl = {"scope": "user", "path": f"~/{label}/{filename}", "filename": filename,
                                "format": "json", "root_key": "mcpServers"}
                        read_store(client, kind, decl, None, "plugin", plugin)
        except (OSError, RuntimeError):
            unknown.append({"client": client, "store": "plugins", "scope": "user",
                            "project_id": None, "reason": "unreadable"})
    comparisons = _comparisons(mcps)
    for row in mcps:
        del row["_target"]
    snapshot = _id("snapshot", sorted(roots), chosen, types, scope,
                   sorted((r["ref"], r["revision"], _id("status", r["status"], r.get("project_enabled"))) for r in skills + mcps),
                   sorted(_id("u", u) for u in unknown))
    return {"schema_version": 1, "mode": "static", "generated_by": "agenthelm inventory", "snapshot_id": snapshot,
            "checked_at": capability.now(),
            "projects": [{"project_id": pid, "label": _label(path.name)} for pid, path in roots.items()],
            "clients": chosen, "filters": {"type": types, "scope": scope}, "skills": skills, "mcps": mcps,
            "shared_sources": _shared(skills + mcps), "skill_hints": inv.skill_hints(skills),
            "mcp_hints": comparisons, "unknown": unknown}


def render_text(report: dict) -> str:
    lines = [_("静态清单，仅确认文件来源。客户端加载状态未知。")]
    for project in report["projects"]:
        lines.append(_("项目 {0} [{1}]").format(project["label"], project["project_id"]))
    for row in report["skills"] + report["mcps"]:
        lines.append(f"  {row['project_id'] or '*'} {row['client']} {row['scope']} {row['kind']} {row['name']}  "
                     f"{row['source_kind']} {row['store']}  {row['ref']}")
        for key, fact in row["status"].items():
            if fact["evidence"] == "setting":
                lines.append(_("    设置 {0} = {1}（{2}）").format(key, fact["state"], fact["source"]))
        for pid, switch in row.get("project_enabled", {}).items():
            if switch["evidence"] == "setting":
                lines.append(f"    [{pid}] " + _("    设置 {0} = {1}（{2}）").format(
                    "enabled", switch["state"], switch["source"]))
    for group in report["shared_sources"]:
        lines.append(_("共享文件 [{0}] {1}，影响入口 {2}").format(", ".join(group["clients"]), group["file_id"],
                                                     ", ".join(group["stores"])))
    lines.extend(inv.render_skill_hints(report["skill_hints"]))
    relations = {"same": _("相同"), "different": _("不同"), "unknown": _("未知")}
    for hint in report["mcp_hints"]:
        lines.append(_("同名 MCP {0}，目标比较结果 {1}").format(hint["name"], relations[hint["target_relation"]]))
    for row in report["unknown"]:
        lines.append(_("无法判定：{0}（{1}）").format(f"{row['project_id'] or '*'} {row['client']} {row['store']}",
                                               _(inv.REASON_TEXT.get(row["reason"], row["reason"]))))
    return "\n".join(lines)
