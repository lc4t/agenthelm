"""Explicit single-reference inventory probe. Never resolve a program from a project's PATH or arguments."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import agent_pack_capability_state as state
import agent_pack_clients as registry
import agent_pack_inventory as inventory
import agent_pack_probe_target as target
import agent_pack_mcp_discovery as mcp
import agent_pack_static_inventory as static
from i18n_agent_pack import _


class Refused(ValueError):
    """Only constant reason codes may reach diagnostics."""


def _select(home, projects, clients, types, scope, ref, project_id, revision, snapshot_id):
    if not (projects and ref and project_id and revision and snapshot_id):
        raise Refused("selection-required")
    captured = []

    def capture(candidate, raw):
        if candidate == ref:
            captured.append(raw)

    report = static._observe(home, projects, clients, types, scope, capture=capture)
    try:
        row = static.resolve_ref(report, ref, project_id=project_id, revision=revision, snapshot_id=snapshot_id)
    except ValueError as exc:
        raise Refused(exc.args[0]) from None
    if len(captured) != 1 or row["source_kind"] != "native" or row["via_symlink"]:
        raise Refused("native-mcp-required")
    owner = row["ownership"]
    if (owner["status"] in ("legacy", "ambiguous")
            or owner["status"] == "recorded" and owner["project_id"] != project_id):
        raise Refused("ownership-unconfirmed")
    if row["status"]["configured"]["state"] != "yes" or not row["name"] or row["name"] == inventory.REDACTED:
        raise Refused("invalid-definition")
    selected = row.get("project_enabled", {}).get(project_id)
    if selected and selected["state"] == "no":
        row = {**row, "status": {**row["status"], "enabled": selected}}
    return report, row, captured[0]


def _executable(row, raw, trusted, projects):
    if row["transport"] != "stdio":
        return None, "unsupported-transport"
    if (set(raw) - {"command", "type", "args", "enabled", "env"} or not target.safe_args(raw.get("args", []))
            or raw.get("env", {}) != {} or raw.get("enabled", True) is not True):
        return None, "unsupported-launch-options"
    path = Path(trusted)
    if not path.is_absolute() or str(path) != raw["command"]:
        raise Refused("executable-mismatch")
    if any(path.is_relative_to(project.resolve()) for project in projects) or path.resolve() != path:
        raise Refused("unsafe-executable")
    if not path.is_file() or not os.access(path, os.X_OK):
        return None, "executable-unavailable"
    return target.Program.inspect(path, raw.get("args", []), projects), None


def _review_path(client):
    stores = registry.stores(client, "mcp")
    if any(s.get("approval_required") or s.get("root_key") == "mcp_servers" for s in stores):
        return "/mcp"
    return "MCP settings"


def _target(row, raw, identity, status, projects, trusted, https):
    if any(s["enabled"]["state"] == "no" or s["approved"]["state"] in ("no", "pending")
           for s in (row["status"], status)):
        return None, None, "disabled-or-rejected"
    if https:
        from agent_pack_mcp_http import endpoint

        if row["transport"] != "http" or raw.get("type", "http") not in ("http", "streamable-http"):
            return None, None, "unsupported-transport"
        if set(raw) - {"type", "url", "enabled"} or raw.get("enabled", True) is not True:
            return None, None, "unsupported-http-options"
        if https != raw.get("url"):
            raise Refused("endpoint-mismatch")
        endpoint(https)
        return https, target.fingerprint(identity, "https", https), None
    program, reason = _executable(row, raw, trusted, projects)
    if reason:
        return None, None, reason
    digest = target.fingerprint(identity, "stdio", str(program.path), program.args, program.sha256,
                                str(program.interpreter), program.interpreter_hash)
    return program, digest, None


def _read_input():
    """Explicit stdin only. One bounded document, terminated by EOF."""
    if os.name != "posix" or sys.stdin.isatty():
        raise Refused("client-input-required")
    deadline = time.monotonic() + 2
    data = bytearray()
    while len(data) <= mcp.MAX_BYTES:
        fd = sys.stdin.fileno()
        mcp.wait_ready(fd, deadline)
        chunk = os.read(fd, 65536)
        if not chunk:
            return mcp.decode(data)
        data.extend(chunk)
    raise Refused("client-input-limit")


def _sdk(record, row, expand):
    """Claude Agent SDK >=0.3.274. An existing host must project one McpServerStatus without its config."""
    entries = record["mcpServerStatus"]
    if (not any(d.get("approval_required") for d in registry.stores(row["client"], "mcp"))
            or not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict)):
        raise Refused("invalid-sdk-source")
    entry = entries[0]
    if (entry.get("name") != row["name"] or entry.get("source") != row["scope"]
            or entry.get("scope", row["scope"]) != row["scope"] or "config" in entry):
        raise Refused("invalid-sdk-source")
    tokens = {"connected": "Connected", "failed": "Failed to connect", "needs-auth": "Needs authentication",
              "pending": "Pending", "disabled": "Disabled for this project"}
    token = entry.get("status")
    if not isinstance(token, str) or token not in tokens:
        raise Refused("invalid-client-status")
    tools = None
    if token == "connected" and "tools" in entry:
        items = entry["tools"]
        if not isinstance(items, list) or len(items) > mcp.MAX_TOOLS or not all(isinstance(t, dict) for t in items):
            raise Refused("invalid-client-tools")
        tools = [mcp.display_tool(t, expand) for t in items]
        if len({t["name"] for t in items}) != len(tools):
            raise Refused("invalid-client-tools")
    return tokens[token], tools


def _client(record, identity, status, row, expand):
    """An operator-supplied observation, not a live query. Require binding even when there is only one name."""
    if not isinstance(record, dict) or any(record.get(k) != v for k, v in identity.items()):
        raise Refused("client-identity-mismatch")
    try:
        observed = datetime.fromisoformat(record["observed_at"])
        age = (datetime.now(timezone.utc) - observed).total_seconds()
    except (ValueError, TypeError, KeyError, OverflowError):
        raise Refused("invalid-client-time") from None
    if not 0 <= age <= 300:
        raise Refused("stale-client-evidence")
    checked = observed.astimezone(timezone.utc).isoformat(timespec="seconds")
    source = "client-report"
    result = mcp.empty(source, "not-observed")
    result.update(checked_at=checked, verified=False, provenance="unverified-import")
    tools = None
    if "mcpServerStatus" in record:
        if {"status", "tools", "complete"}.intersection(record):
            raise Refused("ambiguous-client-report")
        token, tools = _sdk(record, row, expand)
        result["format"] = "agent-sdk-mcpServerStatus"
    else:
        token = record.get("status")
    if token not in ("Connected", "Needs authentication", "Failed to connect", "Pending approval", "Rejected",
                     "Disabled for this project", "Pending", "unknown"):
        raise Refused("invalid-client-status")

    def observed_fact(value, reason, next_step="inspect-client"):
        return state.fact(value, source, reason, next_step, checked_at=checked, verified=False)

    if token in ("Connected", "Failed to connect"):
        result["connected"] = "yes" if token == "Connected" else "no"
        status["connected"] = observed_fact(result["connected"], "client-connection")
    elif token == "Pending":
        result.update(reason="client-pending")
    elif token == "Needs authentication":
        status["authorized"] = observed_fact("required", "authorization-required", "authorize-in-client")
        result.update(reason="authorization-required", next="authorize-in-client", authorized="required")
    elif token in ("Pending approval", "Rejected"):
        status["approved"] = observed_fact("pending" if token == "Pending approval" else "no", "client-approval")
    elif token == "Disabled for this project":
        status["enabled"] = observed_fact("no", "client-disabled")
    if "tools" in record:
        names = record["tools"]
        if (token != "Connected" or record.get("complete") is not True
                or not isinstance(names, list) or len(names) > mcp.MAX_TOOLS
                or not all(isinstance(name, str) for name in names) or len(set(names)) != len(names)):
            raise Refused("invalid-client-tools")
        tools = [{"name": mcp.tool_name(name), "description": None} for name in names]
    if tools is not None:
        result.update(state="complete", count=len(tools), tools=tools, reason=None, next="compare-independent")
        status["tools"] = observed_fact("complete", "client-list")
    return result


def _comparison(client, independent):
    # A handshake can succeed before a later tools/list page requires authentication.
    if (client["state"] == "complete" and independent.get("authorized") in ("denied", "required")
            or independent["state"] == "complete" and client.get("authorized") == "required"):
        return "authorization-differs"
    if "unknown" not in (client["connected"], independent["connected"]) and client["connected"] != independent["connected"]:
        return "connection-differs"
    if client["count"] is None or independent["count"] is None:
        return "unknown"
    if client["count"] != independent["count"]:
        return "count-differs"
    left, right = ({tool["name"] for tool in side["tools"]} for side in (client, independent))
    if None in left or None in right:
        return "unknown"
    return "same" if left == right else "tools-differ"


def probe(home, projects, *, ref, project_id, revision, snapshot_id, clients=None, types="all", scope="all",
          trust_executable=None, client_record=None, prepare_probe=False, expect_target=None,
          trust_https=None, expand_tools=False):
    """Re-read exactly the same A1 view. A client record grants no execution authority."""
    selected = trust_executable or trust_https
    if (trust_executable and trust_https or prepare_probe and (expect_target or client_record is not None or expand_tools)
            or not selected and (prepare_probe or expect_target)):
        raise Refused("single-target-required")
    if not selected and client_record is None:
        raise Refused("consent-required")
    selection = (home, projects, clients, types, scope, ref, project_id, revision, snapshot_id)
    report, row, raw = _select(*selection)
    identity = dict(ref=ref, project_id=project_id, revision=revision, snapshot_id=snapshot_id)
    source = "independent-https" if trust_https else "independent-stdio"
    result = {**identity, "schema_version": 1, "mode": "probe", "checked_at": report["checked_at"],
              "selected_project_id": project_id, "project_id": row["project_id"], "project_ids": row["project_ids"],
              "client": row["client"], "scope": row["scope"], "store": row["store"], "status": dict(row["status"]),
              "source_id": row["source_id"], "file_id": row["file_id"], "logical_id": row["logical_id"],
              "client_tools": mcp.empty("client-report"), "independent": mcp.empty(source)}
    if client_record is not None:
        result["client_tools"] = _client(client_record, identity, result["status"], row, expand_tools)
        for key, fact in row["status"].items():
            if fact["evidence"] == "setting" and fact != result["status"][key]:
                result["status"][key]["setting"] = fact
    if selected:
        endpoint, digest, reason = _target(row, raw, identity, result["status"], projects, trust_executable, trust_https)
        if prepare_probe:
            if reason:
                return {"mode": "probe-preview", "error": reason, "manual_review": _review_path(row["client"]),
                        "next": "inspect-client"}
            preview = {**identity, "project_id": row["project_id"], "selected_project_id": project_id,
                       "project_ids": row["project_ids"], "mode": "probe-preview", "schema_version": 1, "target_digest": digest,
                       "transport": row["transport"]}
            if not trust_https:
                preview.update(executable_sha256=endpoint.sha256, argument_count=len(endpoint.args))
            return preview
        if reason:
            result["independent"] = mcp.empty(source, reason)
        else:
            if not expect_target or expect_target != digest:
                raise Refused("target-confirmation-required")
            _select(*selection)
            result["independent"] = mcp.discover(endpoint, expand=expand_tools, remote=bool(trust_https))
            _select(*selection)  # discard results if configuration changed during the handshake
        result["independent"]["checked_at"] = state.now()
    result["manual_review"] = _review_path(row["client"])
    result["comparison"] = _comparison(result["client_tools"], result["independent"])
    return result


def render_text(result):
    if result["mode"] == "probe-preview":
        return _("仅预览，未执行。核对配置和程序后使用 --expect-target {0}").format(result["target_digest"])
    lines = [_("客户端记录和独立检测分别显示，当前会话加载状态未知。")]
    if result["client_tools"].get("verified") is False:
        lines.append(_("外部导入记录，未经客户端核验，不可作为授权或写入依据。"))
    for key, fact in result["status"].items():
        if fact["evidence"] != "unknown":
            lines.append(_("{0} = {1}，证据 {2}，检查时间 {3}").format(
                key, fact["state"], fact["evidence"], fact.get("checked_at", result["checked_at"])))
    for key, label in (("client_tools", _("客户端记录")), ("independent", _("独立检测"))):
        side = result[key]
        count = side["count"] if side["count"] is not None else _("未知")
        lines.append(_("{0} 工具数 {1}，状态 {2}，原因 {3}，下一步 {4}").format(
            label, count, side["state"], side["reason"] or "-", side["next"]))
        for tool in side["tools"]:
            lines.append("  " + (tool["name"] or _("已隐藏")))
            if tool.get("untrusted"):
                lines.append(_("    不可信说明（{0}） {1}").format(tool["description_reason"], tool["description"] or "-"))
    lines.append(_("对比结果 {0}").format(result["comparison"]))
    lines.append(_("在所选项目的 {0} 客户端打开 {1}，核对来源，按需授权后重新检查。").format(
        result["client"], result["manual_review"]))
    return "\n".join(lines)


def run(args, home):
    try:
        if args.static or args.include_description or not args.project:
            raise Refused("explicit-project-required")
        fields = {}
        for key in ("probe", "project_id", "revision", "snapshot_id", "trust_executable", "trust_https", "expect_target"):
            values = getattr(args, key)
            if values is not None and len(values) != 1:
                raise Refused("single-target-required")
            fields[key] = values[0] if values else None
        result = probe(home, args.project, clients=args.client, types=args.type, scope=args.scope,
                       prepare_probe=args.prepare_probe, expand_tools=args.expand_tools,
                       ref=fields.pop("probe"), client_record=_read_input() if args.client_evidence else None, **fields)
        if "error" in result:
            return result, 2
        incomplete = (not args.prepare_probe and (args.trust_executable or args.trust_https)
                      and result["independent"]["state"] != "complete")
        return result, 1 if incomplete else 0
    except Refused as exc:
        reason = exc.args[0]
    except mcp.Failure as exc:
        reason = exc.args[0]
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
        reason = "invalid-input"
    return {"mode": "probe", "error": reason, "next": "refresh-static"}, 2
