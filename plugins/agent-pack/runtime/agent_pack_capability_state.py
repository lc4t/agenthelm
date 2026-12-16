"""Inventory evidence. Settings describe a particular layer, never an effective client session."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import agent_pack_clients as registry
import agent_pack_store_read as stores


def strict_json(data):
    """Reject duplicate keys and non-standard numeric literals in settings and protocol input."""
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate-key")
        return result

    def invalid(value):
        raise ValueError("invalid-number")

    return json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)


def read_config(fmt, path):
    if fmt == "json":
        return stores._read(path, strict_json, "invalid-json")
    return stores.read_object(fmt, path)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fact(state="unknown", evidence="unknown", reason="not-observed", next_step="inspect-client", **details):
    return {"state": state, "evidence": evidence, "reason": reason, "next": next_step, **details}


def _switch(value, source):
    if type(value) is not bool:
        return fact(reason="missing-or-invalid-setting")
    return fact("yes" if value else "no", "setting", "explicit-setting", source=source)


def _plugin_setting(home, row, root, read):
    spec = registry.sync_spec(row["client"]) or {}
    cleanup = spec.get("cleanup", {})
    if not spec.get("marketplace") or not {"cache_dir", "config_file"} <= cleanup.keys():
        return fact(reason="unsupported-package")
    cache = registry.location(cleanup["cache_dir"], home)
    # Require the market, exact plugin directory and manifest name. A package slug alone is ambiguous.
    name = row["plugin"]["name"]
    if (root.parent.parent.parent != cache or root.resolve() != root or (root / "plugin.json").is_symlink()
            or not name or name != root.parent.name
            or "@" in name or "@" in root.parent.parent.name):
        return fact(reason="marketplace-unknown")
    key = name + "@" + root.parent.parent.name
    config, error = read(registry.location(cleanup["config_file"], home), "toml")
    plugins = (config or {}).get("plugins")
    entry = plugins.get(key) if isinstance(plugins, dict) else None
    if error or not isinstance(entry, dict):
        return fact(reason=error or "missing-or-invalid-setting")
    return _switch(entry.get("enabled"), "user.plugins.enabled")


def _approval(home, project, client, name, read):
    base = registry.default_config_dir(client, home)
    if not base or not project:
        return fact(reason="unsupported-store")
    grant, invalid = None, False
    for layer, path in (("user", base / "settings.json"), ("project", project / base.name / "settings.json"),
                        ("local", project / base.name / "settings.local.json")):
        data, error = read(path, "json")
        invalid |= bool(error)
        if not data:
            continue
        deny, allow = data.get("disabledMcpjsonServers", []), data.get("enabledMcpjsonServers", [])
        all_servers = data.get("enableAllProjectMcpServers", False)
        if not all(isinstance(v, list) and all(isinstance(s, str) for s in v) for v in (deny, allow)):
            invalid = True
            continue
        if name in deny:
            return fact("no", "setting", "explicit-denial", source=layer + ".disabledMcpjsonServers")
        if type(all_servers) is not bool:
            invalid = True
        elif (name in allow or all_servers) and not grant:
            key = "enabledMcpjsonServers" if name in allow else "enableAllProjectMcpServers"
            grant = (layer, layer + "." + key)
    if invalid:
        return fact(reason="unreadable-settings")
    if grant:
        layer, source = grant
        if layer == "user":
            return fact("yes", "setting", "explicit-grant", source=source)
        return fact(evidence="setting", reason="workspace-trust-unknown", source=source)
    return fact(reason="project-approval-unknown")


def _configured(row, raw):
    if row["kind"] == "skill":
        valid = row["frontmatter_ok"] and row["revision"]
    else:
        raw = raw if isinstance(raw, dict) else {}
        options = registry.mcp_options(row["client"])
        command, url = raw.get("command"), raw.get(options["remote_url_key"])
        if row["transport"] == "stdio":
            args = raw.get("args", [])
            valid = (isinstance(command, str) and command.strip() and not url and isinstance(args, list)
                     and all(isinstance(a, str) for a in args) and raw.get("type", "stdio") == "stdio")
        else:
            valid = (isinstance(url, str) and url.startswith(("https://", "http://")) and not command
                     and (not options["type_field_required"] or raw.get("type") in ("http", "sse")))
    return fact("yes", "file", "definition-present") if valid else fact(reason="invalid-definition", next_step="review-config")


class Settings:
    """One cache per observation. Never follow a settings symlink out of a selected directory."""

    def __init__(self, home: Path):
        self.home = home
        self.cache = {}

    def read(self, path, fmt):
        if path not in self.cache:
            try:
                self.cache[path] = (read_config(fmt, path) if path.resolve() == path
                                    else (None, "settings-symlink"))
            except (OSError, RuntimeError):
                self.cache[path] = None, "unreadable"
        return self.cache[path]

    def claude_disabled(self, project, name):
        data, error = self.read(self.home / ".claude.json", "json")
        projects = (data or {}).get("projects", {})
        section = projects.get(str(project)) if isinstance(projects, dict) else None
        disabled = section.get("disabledMcpServers") if isinstance(section, dict) else None
        if (not error and isinstance(disabled, list) and all(isinstance(k, str) for k in disabled)
                and name in disabled):
            return _switch(False, "local.disabledMcpServers")
        return None

    def observe(self, row, decl, project, plugin, name, raw=None):
        status = {key: fact() for key in ("enabled", "loaded", "connected", "approved", "authorized", "tools")}
        status["configured"] = _configured(row, raw)
        if plugin:
            status["plugin_enabled"] = _plugin_setting(self.home, row, plugin["root"], self.read)
        elif decl.get("format") == "toml" and decl.get("root_key") == "mcp_servers" and isinstance(raw, dict):
            status["enabled"] = _switch(raw.get("enabled"), row["scope"] + ".mcp_servers.enabled")
        elif row.get("enabled") is False:
            status["enabled"] = fact("no", "setting", "explicit-disable", source=row["scope"])
        if row["client"] in registry.ids_with_sync("native-package") and project and not plugin:
            # These are project settings only. Absence cannot establish effective enablement.
            if row["kind"] == "skill":
                data, error = self.read(project / ".claude/settings.local.json", "json")
                overrides = (data or {}).get("skillOverrides", {})
                if not error and isinstance(overrides, dict) and row["logical_name"] == name:
                    value = overrides.get(name)
                    if value in ("on", "off"):
                        status["enabled"] = _switch(value == "on", "local.skillOverrides")
            else:
                status["enabled"] = self.claude_disabled(project, name) or status["enabled"]
        if decl.get("approval_required"):
            status["approved"] = _approval(self.home, project, row["client"], name, self.read)
        return status


def readiness(report: dict, row: dict | None = None) -> list[dict]:
    """Project #82 §7 items. No implied readiness, severity policy or automatic action."""
    row = report if row is None else row
    return [{"kind": key, "subject": row["ref"], "client": row["client"], "store": row["store"],
             "severity": "advisory", "checked_at": report["checked_at"], **value}
            for key, value in row["status"].items()]
