"""Native-package projection of a project's capabilities (a client whose driver declares ``sync.write:
native-package``): a dedicated package, sync / reconcile, preserved local credential overrides, and drift reports.
The one client that declares it today is Claude Code, and the file layout below is that client's.

Claude Code has no Agent Plugins loader, so a package is projected onto what it
reads: ``~/.claude/skills/<skill>`` (links), ``~/.claude.json#mcpServers`` (user
scope) and the install record ``~/.claude/agent-pack/plugins/<package>`` (a link
inventory uses to report the version).

``sync`` / ``reconcile`` build a package filtered by the project's Claude policy
into ``~/.claude/agent-pack/packages/<package>/`` instead of borrowing another
client's package directory. ``~/.claude/agent-pack/state/<package>.json`` lists
the Skills and MCP servers this package put into Claude; only those are updated
or removed, entries the user added are never touched. Local credential values
(``headers`` / ``env``) on an MCP entry survive updates unless reset explicitly.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

import agent_pack_config as core
import agent_pack_guard as guard
import agent_pack_ext_common as ext
import agent_pack_mcp_json as mcp_json
import agent_pack_sync_scope as scoping
import agent_pack_native_ownership as evidence
import agent_pack_native_upgrade as legacy
from i18n_agent_pack import _

INTERFACE_PROVIDES = (("agent-pack.native-sync", 2), ("agent-pack.native-state", 2))
INTERFACE_REQUIRES = (("agent-pack.native-state", "read", 2, 2),
                      ("agent-pack.native-state", "write", 2, 2))

OVERRIDE_CONTAINERS = ("headers", "env")
STATE_SCHEMA = 1


# ---------------------------------------------------------------- locations

def _client(client: str | None = None) -> str:
    """``client``, or the client whose driver declares a ``native-package`` sync (the layout this module writes)."""
    return client or core.native_package_client()


def user_config(home: Path, client: str | None = None) -> Path:
    """The client's user-level MCP file, from its driver's first user ``stores.mcp`` entry."""
    return core.user_mcp_file(_client(client), home)


def _root_key(client: str | None = None) -> str:
    """The key holding the servers in that file (``root_key`` of the store); a local or project file uses the same key."""
    return core.mcp_root_key(_client(client))


def _entry(home: Path, name: str, config: dict[str, Any], client: str | None = None) -> dict[str, Any]:
    """A portable entry projected onto the client's own schema (the ``json`` adapter and the client's options)."""
    return core._native_mcp_config(_client(client), config, record_path(home, name, client), data_root(home, name))


def package_root(home: Path, name: str) -> Path:
    return home / ".claude" / "agent-pack" / "packages" / name


def record_path(home: Path, name: str, client: str | None = None) -> Path:
    return core.package_parent(_client(client), home) / name


SYNC_TYPES = ("plugins", "skills", "mcp")   # what ``--only`` can select; the default is all of them


def normalize_only(only: Iterable[str] | None) -> frozenset[str]:
    """``--only`` values (repeatable or comma separated) as a set of types; empty or None means every type."""
    types: set[str] = set()
    for value in only or ():
        for part in str(value).split(","):
            part = part.strip()
            if not part:
                continue
            if part not in SYNC_TYPES:
                raise core.AgentPackError(f"unknown --only type: {part} (choose from {', '.join(SYNC_TYPES)})")
            types.add(part)
    return frozenset(types or SYNC_TYPES)


def _compose_package(existing: Path, built: Path, only: frozenset[str], scratch: Path) -> Path:
    """The package tree a partial sync installs: what is already installed, with only the selected parts replaced.

    ``skills`` owns ``skills/``; ``mcp`` owns ``mcp.json`` and ``runtime/`` (the launcher and its configs);
    ``plugins`` owns everything else (the manifest). Unselected parts keep exactly what is installed.
    """
    composed = scratch / "composed" / built.name
    composed.parent.mkdir(parents=True, exist_ok=True)
    if existing.is_dir() and not existing.is_symlink():
        shutil.copytree(existing, composed, symlinks=False)
    else:
        composed.mkdir()
    parts = {"skills": ("skills",), "mcp": ("mcp.json", "runtime")}
    owned = {name for names in parts.values() for name in names}

    def replace(name: str) -> None:
        target = composed / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        if (built / name).is_dir():
            shutil.copytree(built / name, target, symlinks=False)
        elif (built / name).is_file():
            shutil.copy2(built / name, target)

    for kind, names in parts.items():
        if kind in only:
            for name in names:
                replace(name)
    if "plugins" in only or not existing.is_dir():
        for child in sorted(built.iterdir()):
            if child.name not in owned:
                replace(child.name)
    return composed


def require_receipt_format(receipt) -> None:
    """Check the outer file before any nested receipt can be used to write it back."""
    if receipt.raw is not None:
        schema = receipt.object().get("schema_version")
        if type(schema) is not int or schema != STATE_SCHEMA:
            raise guard.Changed("invalid-state")


def state_path(home: Path, name: str) -> Path:
    return home / ".claude" / "agent-pack" / "state" / f"{name}.json"


def data_root(home: Path, name: str) -> Path:
    return home / ".claude" / "agent-pack" / "data" / name


# ---------------------------------------------------------------- local overrides

def _placeholder(value: Any) -> bool:
    return value in (None, "") or (isinstance(value, str) and "${" in value)


def merge_overrides(rendered: dict[str, Any], current: Any, *, reset: bool = False) -> tuple[dict[str, Any], list[str]]:
    """Keep the user's local credential values on top of the project's entry.

    A ``headers`` / ``env`` key keeps its local value when the project entry
    lacks it, leaves it as a placeholder, or the key is credential-like. Other
    differences follow the project. Returns the merged entry and the kept key
    names (never their values).
    """
    merged = json.loads(json.dumps(rendered))
    if reset or not isinstance(current, dict):
        return merged, []
    kept: list[str] = []
    for container in OVERRIDE_CONTAINERS:
        local = current.get(container)
        if not isinstance(local, dict):
            continue
        target = dict(merged.get(container) or {}) if isinstance(merged.get(container) or {}, dict) else {}
        for key, value in local.items():
            ours = target.get(key)
            credential = bool(core.SECRET_NAME_RE.search(str(key)))
            if ours != value and (key not in target or _placeholder(ours) or credential):
                target[key] = value
                kept.append(f"{container}.{key}")
        if target:
            merged[container] = target
    return merged, sorted(kept)


def classify_mcp(rendered: dict[str, Any], current: Any, *, reset: bool = False) -> tuple[str, dict[str, Any], list[str]]:
    """(state, entry to write, kept override keys); state is add / keep / keep-override / differ."""
    if current is None:
        return "add", json.loads(json.dumps(rendered)), []
    merged, kept = merge_overrides(rendered, current, reset=reset)
    if merged == current:
        return ("keep-override" if kept else "keep"), merged, kept
    return "differ", merged, kept


# ---------------------------------------------------------------- reading the client

def _read_config(home: Path, client: str | None = None) -> dict[str, Any]:
    path = user_config(home, client)
    if not path.exists():
        return {}
    if path.is_symlink():
        raise core.AgentPackError(f"refusing to edit symlinked Claude config: {path}")
    config = mcp_json.read_config(path)
    if not isinstance(config.get(_root_key(client), {}), dict):
        raise core.AgentPackError(f"{_root_key(client)} must be an object: {path}")
    return config


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)
    elif isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)


def _references(entry: Any, base: Path) -> bool:
    prefix = str(base) + os.sep
    return any(text == str(base) or prefix in text or text.startswith(prefix) for text in _strings(entry))


def _link_target(path: Path) -> Path | None:
    if not path.is_symlink():
        return None
    target = Path(os.readlink(path))
    return target if target.is_absolute() else (path.parent / target)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


# ---------------------------------------------------------------- project-level stores

PROJECT_STORES = ("local", "file")
LOCAL_UNRECOGNIZED = "local-structure-unrecognized"
PROJECT_SKILL_ACTIONS = ("link-project-skill", "copy-project-skill", "relink-project-skill", "refresh-project-skill",
                         "conflict-project-skill", "keep-project-skill")
PROJECT_ACTIONS = ("add-project-mcp", "update-project-mcp", "conflict-project-mcp", "keep-project-mcp",
                   "keep-override-project-mcp")


def normalize_project_store(value: str | None) -> str:
    store = value or "local"
    if store not in PROJECT_STORES:
        raise core.AgentPackError(f"unknown --project-store: {store} (choose from {', '.join(PROJECT_STORES)})")
    return store


def local_section(config: dict[str, Any], root: Path) -> tuple[str | None, dict[str, Any], str | None]:
    """(key, servers, problem) of ``~/.claude.json`` ``projects[<absolute path>].mcpServers`` for this project.

    The documentation says only that the entry lives "under that project's path"; any shape other than
    ``projects`` -> path -> ``mcpServers`` objects is a ``problem`` and nothing is written there.
    """
    projects = config.get("projects")
    if "projects" not in config:
        return str(root), {}, None
    if not isinstance(projects, dict):
        return None, {}, LOCAL_UNRECOGNIZED
    for key in dict.fromkeys((str(root), str(root.resolve()))):
        if key in projects:
            section = projects[key]
            if not isinstance(section, dict):
                return None, {}, LOCAL_UNRECOGNIZED
            servers = section.get(_root_key(), {})
            return (key, servers, None) if isinstance(servers, dict) else (None, {}, LOCAL_UNRECOGNIZED)
    return str(root.resolve()), {}, None


def _entry_strings(entry: dict[str, Any]) -> Iterable[tuple[str, str]]:
    """(field path, text) of the command, arguments, working directory and environment values: field paths only,
    never the text, are ever reported."""
    for field in ("command", "cwd"):
        if isinstance(entry.get(field), str):
            yield field, entry[field]
    for index, text in enumerate(entry.get("args") or []):
        if isinstance(text, str):
            yield f"args[{index}]", text
    for container in ("env", "headers"):
        values = entry.get(container)
        for key, text in (values.items() if isinstance(values, dict) else ()):
            if isinstance(text, str):
                yield f"{container}.{key}", text


def machine_specific(entry: dict[str, Any], home: Path, root: Path) -> list[str]:
    """Fields of a rendered entry that tie it to this machine (absolute or home paths, this project's path).

    A project file (``.mcp.json``) travels with the repository, so such an entry is refused there.
    Returns field names only.
    """
    anchors = [str(home), str(root), str(root.resolve())]
    found: list[str] = []
    for field, text in _entry_strings(entry):
        if text.startswith(("/", "~")) or any(anchor and anchor != "/" and anchor in text for anchor in anchors):
            found.append(field)
    return found


def _sync_service(root: Path) -> dict[str, Any] | None:
    """The cloud-sync folder service the project sits in (by path only), or None. A symbolic link inside a synced
    folder may not survive, so project-level Skills are copied there instead."""
    try:
        import local_only  # noqa: PLC0415 - shipped next to this file

        return local_only.detect_service(root, None)
    except Exception:  # noqa: BLE001 - detection is advisory; never block a sync on it
        return None


def _project_file(root: Path) -> Path:
    return root / ".mcp.json"


def _read_project_file(path: Path) -> tuple[dict[str, Any], str | None]:
    """(servers, problem) of the project's ``.mcp.json``."""
    if not path.exists() and not path.is_symlink():
        return {}, None
    if path.is_symlink():
        return {}, "mcp-json-symlink"
    try:
        data = mcp_json.read_config(path)
    except core.AgentPackError:
        return {}, "mcp-json-unreadable"
    servers = data.get(_root_key(), {})
    return (servers, None) if isinstance(servers, dict) else ({}, "mcp-json-unreadable")


def _writable(path: Path) -> bool:
    target = path if path.exists() else path.parent
    while not target.exists() and target != target.parent:
        target = target.parent
    return os.access(target, os.W_OK)


def _state_scopes(state: dict[str, Any], kind: str) -> dict[str, str]:
    scopes = state.get("scopes")
    value = scopes.get(kind) if isinstance(scopes, dict) else None
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------- plan

def _plugin_skill_links(home: Path, plugin_path: Path) -> list[Path]:
    """User-level Skill links that point into the retired plugin's directory and nowhere else.

    Only symlinks are considered; a real directory (the user's own Skill) and links to any other
    place (project package, other plugins, hand-made links) are never returned.
    """
    skills_root = home / ".claude" / "skills"
    if not skills_root.is_dir() or skills_root.is_symlink():
        return []
    roots = {plugin_path.resolve()}
    found: list[Path] = []
    for child in sorted(skills_root.iterdir(), key=lambda item: item.name):
        target = _link_target(child)
        if target is not None and any(_inside(target, root) for root in roots):
            found.append(child)
    return found


def _installed_plugin_mcps(home: Path, plugin: str, plugin_path: Path, config: dict[str, Any]) -> set[str]:
    """Servers in ``~/.claude.json`` that ``bootstrap`` wrote for this plugin, judged by content.

    Bootstrap leaves no per-server ownership record, so a name counts only when the entry equals what the
    plugin's ``mcp.json`` renders to today; a same-named entry the user changed may be theirs and is not claimed.
    """
    mcp_path = plugin_path / "mcp.json"
    if not mcp_path.is_file():
        return set()
    try:
        declared = core._read_json(mcp_path).get("mcpServers", {})
    except (core.AgentPackError, AttributeError):
        return set()
    owned: set[str] = set()
    for server, raw in declared.items():
        if server not in config:
            continue
        parsed = core._portable_mcp(server, raw)
        if parsed.portable and _entry(home, plugin, parsed.config) == config[server]:
            owned.add(server)
    return owned


def _plugin_residuals(home: Path, plugin: str, plugin_path: Path, config: dict[str, Any],
                      client: str | None = None) -> list[dict[str, str]]:
    """Entries a retirement leaves on purpose: files Claude Code owns or that may hold local credentials."""
    residuals: list[dict[str, str]] = []
    prefixes = {str(plugin_path), str(plugin_path.resolve())}
    config_path = user_config(home, client)
    installed = _installed_plugin_mcps(home, plugin, plugin_path, config)
    for server, entry in sorted(config.items()):
        if any(text.startswith(prefix + os.sep) or text == prefix for text in _strings(entry) for prefix in prefixes):
            residuals.append({
                "client": _client(client), "kind": "mcp", "name": server, "path": str(config_path),
                "manual": f"MCP server {server} still points into the retired plugin; remove it with "
                          f"`claude mcp remove --scope user {server}` (the file may hold local credentials, so it is not edited automatically)"})
        elif server in installed:
            residuals.append({
                "client": _client(client), "kind": "mcp", "name": server, "path": str(config_path),
                "manual": f"MCP server {server} was installed by the retired plugin (identical to what its mcp.json "
                          f"renders to); remove it with `claude mcp remove --scope user {server}` (the file may hold "
                          f"local credentials, so it is not edited automatically)"})
    managed = home / ".claude" / "plugins"
    if _inside(plugin_path, managed):
        residuals.append({
            "client": _client(client), "kind": "installed-record", "name": plugin,
            "path": str(managed / "installed_plugins.json"),
            "manual": f"Claude Code owns this install record; run `claude plugin uninstall {plugin}`"})
    return residuals


def _render_package_mcps(package: Path, home: Path, name: str) -> dict[str, dict[str, Any]]:
    servers: dict[str, dict[str, Any]] = {}
    mcp_path = package / "mcp.json"
    if not mcp_path.is_file():
        return servers
    for server, raw in sorted(core._read_json(mcp_path).get("mcpServers", {}).items()):
        parsed = core._portable_mcp(server, raw)
        if not parsed.portable:
            raise core.AgentPackError(f"MCP {server} is not portable: " + "; ".join(parsed.issues))
        servers[server] = _entry(home, name, parsed.config)
    return servers


def plan_project(project: Path, home: Path, *, built: Path, reset_overrides: bool = False,
                 retire_skills: Iterable[str] = (), retire_plugins: Iterable[str] = (),
                 retire_only: bool = False, only: frozenset[str] = frozenset(SYNC_TYPES),
                 package_tree: Path | None = None, scope: str = "all",
                 project_store: str = "local", client: str | None = None,
                 replace_mcp: bool = False, replace_skills: bool = False, verify_legacy: bool = False,
                 diagnostic: bool = False) -> dict[str, Any]:
    """Every change a Claude sync would make, without writing; conflicts are listed, not raised.

    ``only`` limits the sync to those types (#68): ``plugins`` is the package and its install record,
    ``skills`` the user-level Skill links, ``mcp`` the user-scope MCP entries. ``package_tree`` is the
    tree that will be installed as the package (default: ``built``). Explicit retirements are never filtered.

    ``scope`` (#67) narrows the plan to the user-level entries (``user``), the entries the project declares as
    project-level (``project``) or both (``all``). A project-declared entry is never written to the user level;
    ``project`` MCP entries go to ``project_store``: ``local`` (``~/.claude.json`` under the project's path) or
    ``file`` (the project's ``.mcp.json``, only for entries that do not depend on this machine). A target that is not
    writable, or whose structure is not recognised, makes the entry ``skip-*`` with a warning: never a fallback to
    the user level. Project-declared Skills are still ``skip-skill`` here (``.claude/skills`` arrives with a later change).
    """
    project_store = normalize_project_store(project_store)
    client = _client(client)
    package_tree = package_tree or built
    layout = core.load_project_layout(project)
    authority = core.inventory_project(layout.root)
    name = core._package_name(layout.root)
    package, record = package_root(home, name), record_path(home, name, client)
    try:
        primary = state_path(home, name)
        owner = guard.capture(primary)
        require_receipt_format(owner)
        scoped = False
        # A project-only operation never borrows another project's carrier or changes its state.
        alternate = guard.capture(evidence.project_record(primary, layout.root))
        nested = {}
        if scope == "project" and not (retire_skills or retire_plugins):
            previous = owner.object()
            other = previous.get("project_id")
            if other and other != core.project_id(layout.root):
                nested = evidence.project_receipt(previous, core.project_id(layout.root))
                if nested and alternate.raw is not None:
                    raise guard.Changed("duplicate-state")
            if alternate.raw is not None or (previous.get("package") == name and evidence.valid_id(other)
                                              and other != core.project_id(layout.root) and not nested):
                if other == core.project_id(layout.root):
                    raise guard.Changed("duplicate-state")
                scoped, owner = True, alternate
                require_receipt_format(owner)
        elif alternate.raw is not None:
            raise core.AgentPackError(ownership_message(name, "project-mismatch"))
    except (ValueError, OSError, RuntimeError) as exc:
        raise core.AgentPackError(ownership_message(name, "invalid-state")) from exc
    try:
        state = nested or owner.object()
        ownership_conflict = evidence.state_problem(owner, state, name, layout.root)
    except (ValueError, RuntimeError):
        ownership_conflict = "invalid-state"
    historical = legacy.update_observations(state, layout.root) if ownership_conflict == "legacy-state" else {}
    if ownership_conflict and ownership_conflict != "legacy-state":
        state = {}  # Read-only drift checks do not attribute entries by slug.
    try:
        config_input = guard.capture(user_config(home, client))
        config = config_input.object() if config_input.raw else {}
    except (ValueError, RuntimeError, OSError) as exc:
        raise core.AgentPackError(f"unsafe or invalid JSON: {user_config(home, client)}") from exc
    if not isinstance(config.get(_root_key(client), {}), dict):
        raise core.AgentPackError(f"{_root_key(client)} must be an object: {config_input.path}")
    inputs_used = {"config": config_input, "state": owner}
    existing = config.get(_root_key(client), {})
    old_target = _link_target(record)
    legacy_root = old_target if old_target is not None and not _inside(old_target, package) else None

    installation = evidence.Installation(state)
    installed = installation.capture(package)
    linked = installation.capture(record)
    upgrade = None
    previous = owner.raw is not None and "installation" not in state and state.get("updated_at")
    external = legacy_root if owner.raw is None and installed is None and not scoped else None
    if diagnostic and previous and ownership_conflict in (None, "legacy-state"):
        # Identity review needs an actual historical store. The ordinary write default stays local.
        places = {v for v in _state_scopes(state, "mcps").values() if v in evidence.PROJECT_STORES}
        if places == {"project:file"}:
            project_store = "file"
    if (previous or external) and ownership_conflict in (None, "legacy-state"):
        try:
            upgrade = legacy.inspect(layout, home, name, state, installation, built, config, package,
                                     record, external, scope, project_store, only, replace_mcp, replace_skills,
                                     verify_legacy)
        except (OSError, ValueError, TypeError, RuntimeError, core.AgentPackError):
            ownership_conflict = "legacy-install" if external else ownership_conflict or "installation-drift"
        else:
            ownership_conflict = None
            state = upgrade.state
            installation.before = state["installation"]
            installation.after = dict(installation.before)
            inputs_used.update(upgrade.files)
    elif nested:
        upgrade = legacy.Upgrade(state, "project-update", set(evidence.project_entries(state)), {})
    elif scoped:
        if state.get("skills") or state.get("mcps") or installation.before.keys() & {"package", "record"}:
            ownership_conflict = "invalid-state"
    elif not ownership_conflict:
        if owner.raw is None:
            if legacy_root is not None and installed is None:
                ownership_conflict = "legacy-install"
            elif installed or linked or evidence.references_carrier(home, package, record, config, _references):
                ownership_conflict = "missing-state"
        elif ((installed or "package" in installation.before) and not installation.owned("package", package)
              or (linked or "record" in installation.before) and not installation.owned("record", record)):
            ownership_conflict = "installation-drift"
    if ownership_conflict:
        state = {}
    if not ownership_conflict and only != frozenset(SYNC_TYPES) and not retire_only and scope != "project":
        try:
            package_tree = _compose_package(package, built, only, built.parent)
            installation.check(package)
        except (OSError, ValueError, RuntimeError) as exc:
            raise core.AgentPackError("Cannot verify native package during partial sync") from exc

    desired_skills = {child.name for child in (built / "skills").iterdir()
                      if child.is_dir() and (child / "SKILL.md").is_file()} if (built / "skills").is_dir() else set()
    desired_mcps = _render_package_mcps(built, home, name)
    excluded = sorted(item.name for item in authority.mcps
                      if item.portable and not core._mcp_allowed(layout, item.name, client))
    project_entries = evidence.project_entries(state)
    # Project-level entries are recorded only under ``scopes`` (never in the pre-existing ``skills`` / ``mcps`` keys,
    # which an older runtime reads as user-level ownership), so those two keys are user-level ownership only.
    owned_project_mcps = {server for _, server in project_entries}
    owned_mcps = set(state.get("mcps", {}))
    skill_places = _state_scopes(state, "skills")
    owned_project_skills = {item for item, place in skill_places.items() if place != "user"}
    owned_skills = set(state.get("skills", []))   # the pre-existing key is user-level ownership only
    skill_sources = {item.name: Path(item.path) for item in authority.skills}
    project_skills = {item for item in desired_skills if core.declared_scope(layout, "skill", item) == "project"}
    project_mcps = {item for item in desired_mcps if core.declared_scope(layout, "mcp", item) == "project"}
    # Scope fields appear only once the project declares a scope (or --scope is given); older output is unchanged.
    aware = bool(project_skills or project_mcps or layout.mcp_scope or layout.skill_scope
                 or layout.default_scope != "user" or owned_project_skills or owned_project_mcps) or scope != "all"
    targeted = upgrade is not None and upgrade.mode == "project-update"
    do_user, do_project = scope != "project" and not targeted, scope != "user"

    # Removing a declaration must not break a retained personal link into the old carrier.
    if do_user and installed and "skills" in only and not retire_only:
        for skill, place in state.get("unverified_skills", {}).items():
            path = home / ".claude/skills" / skill
            if place != "user" or skill in desired_skills or not installation.capture(path):
                continue
            source = package / "skills" / skill
            if source.is_dir() and not source.is_symlink() and _link_target(path) == source:
                if package_tree == built:
                    package_tree = _compose_package(package, built, only, built.parent / "retained")
                shutil.copytree(source, package_tree / "skills" / skill, symlinks=True)
                installation.check(package)

    if do_user and installed and "mcp" in only and not retire_only:
        for relative in legacy.retained_runtime(state, config, layout, record, package, built):
            if package_tree == built:
                package_tree = _compose_package(package, built, only, built.parent / "retained")
            target = package_tree / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(package / relative, target)
            installation.check(package)

    carrier_pending = []
    operations: list[dict[str, Any]] = []
    conflicts: list[str] = []
    overrides: list[dict[str, Any]] = []
    residuals: list[dict[str, str]] = []

    sync_skills, sync_mcps = "skills" in only, "mcp" in only
    others = scoping.other_projects(home, name) if aware else []
    narrowing: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    migrations: list[dict[str, Any]] = []
    shadowed: list[dict[str, Any]] = []
    degraded: list[dict[str, Any]] = []
    project_skill_places: dict[str, str] = {}
    retired_project_skills: set[str] = set()
    retired_user_skills: set[str] = set()
    unowned_skills: set[str] = set()
    if not retire_only:
        # The package is the carrier of the other two types, so a partial sync still installs it (composed
        # from what is installed plus the selected parts); the record link follows the package.
        if not do_user:
            pass
        elif installed and not package.is_symlink():
            same = installed.content == guard.tree(package_tree).content
            operations.append({"action": "keep-package" if same else "replace-package", "name": name, "to": str(package)})
        else:
            operations.append({"action": "install-package", "name": name, "to": str(package)})
        if not do_user:
            pass
        elif old_target is not None and package.is_dir() and old_target.resolve() == package.resolve():
            operations.append({"action": "keep-record", "name": name, "to": str(record)})
        elif record.is_symlink() or record.exists():
            detail = {"from": str(old_target)} if old_target is not None else {}
            operations.append({"action": "relink-record", "name": name, "to": str(record), **detail})
        else:
            operations.append({"action": "link-record", "name": name, "to": str(record)})

        skills_root = home / ".claude" / "skills"
        for skill in sorted((desired_skills - project_skills) if sync_skills and do_user else ()):
            if state.get("unverified_skills", {}).get(skill, "user") != "user":
                skipped.append({"kind": "skill", "name": skill, "client": client, "reason": "legacy-other-store"})
                unowned_skills.add(skill)
                continue
            path, target = skills_root / skill, package / "skills" / skill
            link = _link_target(path)
            found = installation.capture(path)
            ours = skill in owned_skills and installation.owned(f"user:{skill}", path)
            if found is None:
                action = "link-skill"
            elif link is not None and link == target:
                action = "keep-skill"
                if not ours:
                    unowned_skills.add(skill)
            elif ours:
                action = "relink-skill"
            else:
                action = "conflict-skill"
                conflicts.append(f"skill {skill}: {path}")
            operations.append({"action": action, "name": skill, "to": str(path)})
        for skill in sorted(owned_skills - desired_skills if sync_skills and do_user else ()):
            path = skills_root / skill
            if installation.capture(path):
                if not installation.owned(f"user:{skill}", path):
                    ownership_conflict = ownership_conflict or "skill-drift"
                operations.append({"action": "remove-skill", "name": skill, "from": str(path)})

        for server, rendered in (desired_mcps.items() if sync_mcps and do_user else ()):
            if server in project_mcps:
                continue
            if state.get("unverified_mcps", {}).get(server, "user") != "user":
                skipped.append({"kind": "mcp", "name": server, "client": client, "reason": "legacy-other-store"})
                continue
            state_name, entry, kept = classify_mcp(rendered, existing.get(server), reset=reset_overrides)
            managed = installation.owns_mcp("user", server, existing.get(server), state.get("mcps", {}).get(server))
            if state_name == "differ" or (state_name == "add" and server in existing):
                if managed:
                    state_name = "update"
                else:
                    state_name = "conflict"
                    conflicts.append(f"mcp {server}: {user_config(home, client)}")
            if kept:
                overrides.append({"name": server, "keys": kept})
            operations.append({"action": f"{state_name}-mcp", "name": server, "keys": kept, "_entry": entry,
                               "_managed": managed})
        for server in sorted(owned_mcps - set(desired_mcps) if sync_mcps and do_user else ()):
            if server in existing:
                operations.append({"action": "remove-mcp", "name": server,
                                   "reason": f"excluded for {client}" if server in excluded else "no longer in project"})

    if not retire_only and do_project:
        skills_dir = layout.root / ".claude" / "skills"
        service = _sync_service(layout.root)
        mode = "copy" if service else "link"
        skills_problem = None
        if (layout.root / ".claude").is_symlink() or skills_dir.is_symlink():
            skills_problem = "project-skills-symlink"
        elif not _writable(skills_dir):
            skills_problem = "target-not-writable"
        for skill in sorted(project_skills if sync_skills else ()):
            if state.get("unverified_skills", {}).get(skill) == "user":
                skipped.append({"kind": "skill", "name": skill, "client": client, "reason": "legacy-other-store"})
                continue
            path, source = skills_dir / skill, skill_sources.get(skill)
            base = {"name": skill, "to": str(path), "scope": "project", "store": scoping.PROJECT_SKILLS}
            reason = skills_problem or (None if source is not None and _inside(source, layout.root)
                                        else "skill-source-outside-project")
            if reason:
                operations.append({"action": "skip-skill", **base})
                skipped.append({"kind": "skill", "name": skill, "client": client, "reason": reason})
                continue
            rel = os.path.relpath(source, skills_dir)
            if mode == "copy":
                installation.capture(source.resolve(strict=True))
            existing_here = installation.capture(path)
            ours_here = skill in owned_project_skills and installation.owned(f"project:{skill}", path)
            if mode == "link":
                if existing_here is None:
                    action = "link-project-skill"
                elif path.is_symlink() and (os.readlink(path) == rel or _link_target(path) == source):
                    action = "keep-project-skill"
                elif ours_here:
                    action = "relink-project-skill"
                else:
                    action = "conflict-project-skill"
            else:
                if existing_here is None:
                    action = "copy-project-skill"
                elif (not path.is_symlink() and path.is_dir()
                      and existing_here.content == guard.tree(built / "skills" / skill).content):
                    action = "keep-project-skill"
                elif ours_here:
                    action = "refresh-project-skill"
                else:
                    action = "conflict-project-skill"
            if action == "conflict-project-skill":
                conflicts.append(f"project-skill {skill}: {path}")
            operations.append({"action": action, **base, "mode": mode, "_source": source,
                               **({"target": rel} if mode == "link" else {
                                   "_resolved": source.resolve(strict=True),
                                   "_content": guard.tree(built / "skills" / skill).content})})
            if action != "keep-project-skill" or ours_here:
                project_skill_places[skill] = f"project:{mode}"
        if sync_skills and service and any(item.get("mode") == "copy" for item in operations):
            degraded.append({"kind": "skill", "mode": "copy", "reason": "sync-folder", "service": service.get("id")})
        for skill in sorted((owned_project_skills - project_skills) if sync_skills else ()):
            path = skills_dir / skill
            if not (path.is_symlink() or path.exists()) or skills_problem:
                continue
            moved_user = skill in desired_skills and do_user   # declared user-level now: the project copy is retired
            if skill in desired_skills and not do_user:
                continue
            if not installation.owned(f"project:{skill}", path):
                ownership_conflict = ownership_conflict or "skill-drift"
            operations.append({"action": "archive-project-skill", "name": skill, "from": str(path),
                               "scope": "project", "store": scoping.PROJECT_SKILLS,
                               "reason": "moved to user level" if moved_user else "no longer in project"})
            retired_project_skills.add(skill)
            if moved_user:
                migrations.append(scoping.migration_entry(
                    "skill", skill, "widen", scoping.PROJECT_SKILLS, scoping.USER_SKILLS,
                    write_new="link-skill", retire={"action": "archive-project-skill", "path": str(path)}))
        # user -> project: the user-level link this package made is archived (personal Skills outrank project ones)
        for skill in sorted(project_skills if sync_skills and do_user else ()):
            user_path = skills_root / skill
            if skill not in project_skill_places or not (user_path.is_symlink() or user_path.exists()):
                continue
            ours_user = installation.owned(f"user:{skill}", user_path)
            if not ours_user and f"user:{skill}" in installation.before:
                ownership_conflict = ownership_conflict or "skill-drift"
            if not ours_user:   # someone else's Skill of that name: not archived, but it outranks the project one
                advisory = scoping.skill_shadow(skill, client)
                if advisory:
                    shadowed.append(advisory)
                continue
            operations.append({"action": "archive-skill", "name": skill, "from": str(user_path),
                               "reason": "moved to project level", "scope": "user", "store": scoping.USER_SKILLS})
            retired_user_skills.add(skill)
            narrowing.append(scoping.narrowing_entry("skill", skill, scoping.USER_SKILLS, scoping.PROJECT_SKILLS, others)
                             | {"status": "planned"})
            migrations.append(scoping.migration_entry(
                "skill", skill, "narrow", scoping.USER_SKILLS, scoping.PROJECT_SKILLS,
                write_new=next((item["action"] for item in operations if item["name"] == skill
                                and item["action"].endswith("-project-skill")), "skip-skill"),
                retire={"action": "archive-skill", "path": str(user_path)}))
        local_key, local_servers, local_problem = local_section(config, layout.root)
        file_path = _project_file(layout.root)
        file_servers, file_problem = {}, None
        if project_store == "file" and sync_mcps:
            if file_path.is_symlink():
                file_problem = "mcp-json-symlink"
            else:
                try:
                    project_input = guard.capture(file_path)
                    data = project_input.object() if project_input.raw else {}
                    file_servers = data.get(_root_key(client), {})
                    if not isinstance(file_servers, dict):
                        raise guard.Changed("invalid-servers")
                    if "project" in inputs_used and inputs_used["project"] != project_input:
                        raise guard.Changed("project-input-changed")
                    inputs_used["project"] = project_input
                except (ValueError, RuntimeError, OSError):
                    file_servers, file_problem = {}, "mcp-json-unreadable"
        target_store = scoping.LOCAL_MCP if project_store == "local" else scoping.FILE_MCP
        target_path = (f"{user_config(home, client)}#projects[{local_key or layout.root}].{_root_key(client)}"
                       if project_store == "local" else str(file_path))
        problem = (local_problem if project_store == "local" else file_problem) or (
            None if _writable(user_config(home, client) if project_store == "local" else file_path)
            else "target-not-writable")
        place = "project:local" if project_store == "local" else "project:file"
        # A legacy mixed selection names services from both stores in one declaration.
        # Route each recorded name only to its own store, including after identity review.
        locations = set(project_entries) | {
            (v, k) for k, v in state.get("unverified_mcps", {}).items() if v in evidence.PROJECT_STORES}
        wanted = project_mcps if sync_mcps else set()
        if diagnostic or targeted or state.get("mixed_stores"):
            wanted = wanted - {k for other, k in locations if other != place and (place, k) not in locations}
        wanted = sorted(wanted)
        if scope == "project" and any(_references(desired_mcps[server], record) for server in wanted) \
                and (scoped or not package.is_dir()):
            raise core.AgentPackError(
                "project-level MCP entries launch through the project package, which is not installed yet: "
                "sync the package first (--scope user, or --only plugins)")
        if project_store == "file":
            bad = {server: machine_specific(desired_mcps[server], home, layout.root) for server in wanted}
            bad = {server: fields for server, fields in bad.items() if fields}
            if bad:
                raise core.AgentPackError(
                    "MCP entries that depend on this machine cannot be written to the project file .mcp.json "
                    "(use --project-store local or declare them user-level): "
                    + "; ".join(f"{server} ({', '.join(fields)})" for server, fields in sorted(bad.items())))
        current_servers = local_servers if project_store == "local" else file_servers
        for server in wanted:
            if not do_user and legacy.carrier_changed(server, desired_mcps[server], record, built, package):
                carrier_pending.append({"kind": "mcp", "name": server, "store": "user:package",
                                        "reason": "carrier-update", "target": "changed"})
                continue
            original_place = state.get("unverified_mcps", {}).get(server)
            if original_place and original_place != place:
                skipped.append({"kind": "mcp", "name": server, "client": client, "reason": "legacy-other-store"})
                continue
            if problem:
                operations.append({"action": "skip-mcp", "name": server, "to": target_path,
                                   "scope": "project", "store": target_store})
                skipped.append({"kind": "mcp", "name": server, "client": client, "reason": problem})
                continue
            state_name, entry, kept = classify_mcp(desired_mcps[server], current_servers.get(server),
                                                   reset=reset_overrides or project_store == "file")
            managed = installation.owns_mcp(
                place, server, current_servers.get(server), project_entries.get((place, server)))
            if state_name == "differ" or (state_name == "add" and server in current_servers):
                if managed:
                    state_name = "update"
                else:
                    state_name = "conflict"
                    conflicts.append(f"project-mcp {server}: {target_path}")
            if kept:
                overrides.append({"name": server, "keys": kept})
            operations.append({"action": f"{state_name}-project-mcp", "name": server, "to": target_path,
                               "keys": kept, "scope": "project", "store": target_store, "_entry": entry})
            if server in existing:
                command = f"claude mcp remove --scope user {server}"
                narrowing.append(scoping.narrowing_entry("mcp", server, scoping.USER_MCP, target_store, others)
                                 | {"manual": command})
                migrations.append(scoping.migration_entry(
                    "mcp", server, "narrow", scoping.USER_MCP, target_store, write_new=f"{state_name}-project-mcp",
                    retire={"action": "manual", "command": command}))
                advisory = scoping.mcp_shadow(server, project_store, client)
                if advisory:
                    shadowed.append(advisory)
        for server in sorted(owned_project_mcps - set(desired_mcps) if sync_mcps else ()):
            if (place, server) in project_entries and server in current_servers and not problem:
                operations.append({"action": "remove-project-mcp", "name": server, "to": target_path,
                                   "scope": "project", "store": target_store, "reason": "no longer in project"})

    client_inventory = core.inventory_client(client, home)
    actual_skills = {item.name: Path(item.path) for item in client_inventory.skills}
    actual_plugins = {str(item.get("name")): Path(str(item.get("path")))
                      for item in client_inventory.plugins if item.get("name") and item.get("path")}
    for skill in sorted(set(retire_skills)):
        if skill in desired_skills:
            raise core.AgentPackError(f"cannot retire Skill provided by the project package: {skill}")
        path = actual_skills.get(skill, home / ".claude" / "skills" / skill)
        if not path.exists() and not path.is_symlink():
            raise core.AgentPackError(f"retire Skill not installed: {skill}")
        operations.append({"action": "archive-skill", "name": skill, "from": str(path)})
    for plugin in sorted(set(retire_plugins)):
        if plugin == name:
            raise core.AgentPackError(f"cannot retire active project package: {plugin}")
        path = actual_plugins.get(plugin)
        if path is None:
            raise core.AgentPackError(f"retire plugin not installed: {plugin}")
        operations.append({"action": "archive-plugin", "name": plugin, "from": str(path)})
        taken = {item["name"] for item in operations if item["action"].endswith("-skill")}
        for link in _plugin_skill_links(home, path):
            if link.name not in taken:
                operations.append({"action": "archive-skill", "name": link.name, "from": str(link),
                                   "reason": f"links into retired plugin {plugin}"})
        residuals.extend(_plugin_residuals(home, plugin, path, existing, client))
    if retire_only and not (retire_skills or retire_plugins):
        raise core.AgentPackError("retire-only reconcile needs at least one --retire-skill or --retire-plugin")

    if sync_mcps and do_user and do_project:   # project -> user: the old project-level entry is not edited, only named
        for (place, server) in sorted(project_entries):
            if server not in desired_mcps or server in project_mcps:
                continue
            command = "claude mcp remove --scope " + ("local" if place == "project:local" else "project") + f" {server}"
            migrations.append(scoping.migration_entry(
                "mcp", server, "widen", scoping.LOCAL_MCP if place == "project:local" else scoping.FILE_MCP,
                scoping.USER_MCP, write_new="add-mcp", retire={"action": "manual", "command": command}))
    try:
        installation.bind_claims(owner, operations, layout.root, upgrade,
                                 recorded=project_entries if diagnostic else ())
    except (ValueError, OSError, RuntimeError):
        ownership_conflict = ownership_conflict or "competing-claim"
    for item in operations:
        if item["action"] in ("remove-mcp", "remove-project-mcp"):
            from agent_pack_mcp_move import inputs, ownership
            store = ("user" if item["action"] == "remove-mcp" else
                     "local" if item["store"] == scoping.LOCAL_MCP else "project")
            server = item["name"]
            raw = (existing if store == "user" else current_servers).get(server)
            try:
                verified = ownership(inputs(home, layout.root, name, [store]), layout.root, name, store, server, raw)
            except (OSError, RuntimeError, ValueError):
                verified = False
            if not verified:
                ownership_conflict = ownership_conflict or "mcp-drift"
    native = sorted(server for server in existing if server not in desired_mcps and server not in owned_mcps)
    # What the state records as owned: what this plan puts at the user level, plus project-declared entries that
    # already sit there under this package's ownership (they stay until a later change moves them).
    state_skills = sorted((desired_skills - project_skills - unowned_skills) | ((project_skills & owned_skills) - retired_user_skills))
    carried_mcps = sorted(server for server in project_mcps & owned_mcps if server in existing)
    undeclared = sorted((set(layout.mcp_scope) - set(desired_mcps) - set(item.name for item in authority.mcps))
                        | (set(layout.skill_scope) - desired_skills - set(item.name for item in authority.skills)))
    for item in operations:
        if item["action"] in ("archive-skill", "archive-plugin"):
            installation.capture(Path(item["from"]))
        # Only creations at the selected, recorded store qualify. A missing legacy
        # target still needs permission, but there is no existing content to replace.
        if (item["action"] in ("add-mcp", "add-project-mcp") and item["name"] in state.get("unverified_mcps", {})
                or item["action"] in ("link-skill", "link-project-skill", "copy-project-skill")
                and item["name"] in state.get("unverified_skills", {})):
            item["reinstall"] = True
    # A targeted receipt is usable for its own store while global review is outstanding.
    # Doctor must still surface pending retirement and drift at that recorded location.
    observed = historical if ownership_conflict or diagnostic and targeted and historical else state
    pending = legacy.pending(observed, layout, config, inputs_used, installation, built, desired_mcps, desired_skills)
    pending.extend(carrier_pending)
    return {"project_entries": project_entries, "rendered": desired_mcps, "built": built, "view": state,
            "pending": pending, "upgrade": upgrade, "installation": installation, "tree": package_tree, "inputs": inputs_used, "owner": owner, "ownership_conflict": ownership_conflict,
            "name": name, "client": client, "aware": aware, "scope": scope, "do_user": do_user, "do_project": do_project,
            "migrations": migrations, "shadowed": shadowed, "degraded": degraded,
            "project_skill_places": project_skill_places, "retired_project_skills": sorted(retired_project_skills), "skipped": skipped, "narrowing": narrowing,
            "others": others, "undeclared": undeclared,
            "state_skills": state_skills, "carried_mcps": carried_mcps,
            "scope_counts": {"user": {"skills": len(desired_skills - project_skills) if sync_skills and do_user else 0,
                                      "mcp": len(set(desired_mcps) - project_mcps) if sync_mcps and do_user else 0},
                             "project": {"skills": len(project_skills) if sync_skills and do_project else 0,
                                         "mcp": len(project_mcps) if sync_mcps and do_project else 0}}, "layout": layout, "operations": operations, "conflicts": conflicts,
            "retire_only": retire_only, "residuals": residuals, "only": sorted(only),
            "overrides": overrides if sync_mcps else [],
            "excluded": [server for server in excluded if server in existing] if sync_mcps else [],
            "native": native, "legacy_root": str(legacy_root) if legacy_root else None,
            "desired_skills": sorted(desired_skills), "desired_mcps": sorted(desired_mcps)}


def _public(operations: list[dict[str, Any]], aware: bool = False, client: str | None = None) -> list[dict[str, Any]]:
    result = [{key: value for key, value in item.items() if not key.startswith("_") and value != []}
              | {"client": _client(client)} for item in operations]
    if aware:   # scope and store only appear once a project declares a scope (older output stays byte-identical)
        for item in result:
            for key, value in _scope_of_operation(item).items():
                item.setdefault(key, value)
    return result


def _scope_of_operation(item: dict[str, Any]) -> dict[str, str]:
    action = item["action"]
    if action.endswith("-project-skill") or (action.endswith("-skill") and action.startswith("skip-")):
        return {"scope": "project", "store": scoping.PROJECT_SKILLS}
    if action.startswith("skip-") and action.endswith("-mcp"):
        return {"scope": "project", "store": scoping.LOCAL_MCP}
    if action.endswith("-project-mcp"):
        return {"scope": "project", "store": scoping.LOCAL_MCP}
    if action.endswith("-mcp"):
        return {"scope": "user", "store": scoping.USER_MCP}
    if action.endswith("-skill"):
        return {"scope": "user", "store": scoping.USER_SKILLS}
    return {"scope": "user"}   # the package and its install record are the user-level carrier


# ---------------------------------------------------------------- apply

def _conflict_summary(conflicts: list[str]) -> dict[str, int]:
    """Conflicts counted per type; a conflict string starts with ``skill`` or ``mcp``."""
    counts = {"skills": sum(1 for item in conflicts if item.startswith("skill ")),
              "mcp": sum(1 for item in conflicts if item.startswith("mcp ")),
              "project_mcp": sum(1 for item in conflicts if item.startswith("project-mcp ")),
              "project_skills": sum(1 for item in conflicts if item.startswith("project-skill "))}
    return {key: number for key, number in counts.items() if number}


def _global_warnings(home: Path, summary: dict[str, int]) -> list[str]:
    """What a replace reaches beyond this project: user-level Skills and MCP entries serve every project."""
    warnings = []
    if summary.get("skills"):
        warnings.append(f"replaces {summary['skills']} user-level Skill(s) in {home / '.claude' / 'skills'}; "
                        "they apply to every project (the replaced originals go to recovery)")
    if summary.get("mcp"):
        warnings.append(f"replaces {summary['mcp']} user-scope MCP entr{'y' if summary['mcp'] == 1 else 'ies'} in "
                        f"{user_config(home)}; they apply to every project (the replaced originals go to recovery)")
    if summary.get("project_mcp"):
        warnings.append(scoping.project_replace_warning(summary["project_mcp"]))
    if summary.get("project_skills"):
        warnings.append(scoping.project_skills_replace_warning(summary["project_skills"]))
    return warnings


def ownership_message(name, reason):
    return _("归属无法核实（{0}）。请先备份并核对 ~/.claude/agent-pack/state/{1}.json 和安装内容，按 control.md 手工恢复。").format(
        reason, name)


def _nested_mcp_reinstalls(plan, items):
    """Check every exception to the project-update allowlist against the saved child receipt."""
    if plan["scope"] != "project" or any(
            op["action"] != "add-project-mcp" or not op.get("reinstall") for op in items):
        return False
    # A first targeted update can project an unbound legacy export. Only a bound
    # parent and the selected project's own stored receipt qualify here.
    parent = plan["owner"].object()
    root = plan["layout"].root
    if not evidence.valid_id(parent.get("project_id")) or parent["project_id"] == core.project_id(root):
        return False
    try:
        receipt = evidence.validate_receipt(parent, root)
    except guard.Changed:
        return False
    stores = {scoping.LOCAL_MCP: "project:local", scoping.FILE_MCP: "project:file"}
    for item in items:
        name, place = item["name"], stores.get(item["store"])
        observed = receipt.get("observations", {}).get("mcp:" + name)
        if (not place or receipt.get("unverified_mcps", {}).get(name) != place
                or (place, name) in plan["project_entries"]
                or not isinstance(observed, str) or not re.fullmatch("[0-9a-f]{64}", observed)):
            return False
    return True


def _build_directory():
    # Resolve only the temporary root before creation. Keep the private child and all guarded paths literal.
    root = Path(tempfile.gettempdir()).resolve(strict=True)
    return tempfile.TemporaryDirectory(prefix="agent-pack-claude-", dir=root)


def sync_project(project: Path, *, home: Path | None = None, apply: bool = False, replace: bool = False,
                 reset_overrides: bool = False, recovery_root: Path | None = None,
                 retire_skills: Iterable[str] = (), retire_plugins: Iterable[str] = (),
                 retire_only: bool = False, only: Iterable[str] | None = None,
                 replace_mcp: bool = False, replace_skills: bool = False, scope: str = "all",
                 project_store: str = "local", client: str | None = None,
                 expect_plan: str | object = core.NO_CONFIRMATION, verify_legacy: bool = False) -> dict[str, Any]:
    core.require_native_interfaces(__file__)
    home = (home or Path.home()).expanduser().resolve()
    client = _client(client)
    try:
        scope = scoping.normalize_scope(scope)
    except ValueError as exc:
        raise core.AgentPackError(str(exc)) from exc
    retire_skills, retire_plugins = list(retire_skills), list(retire_plugins)
    types = normalize_only(only)
    with _build_directory() as temporary:
        layout = core.load_project_layout(project)
        authority = core.inventory_project(layout.root)
        name = core._package_name(layout.root)
        built = core._build_package(authority, name, Path(temporary), client, home)
        plan = plan_project(project, home, built=built, reset_overrides=reset_overrides,
                            retire_skills=retire_skills, retire_plugins=retire_plugins, retire_only=retire_only,
                            only=types, scope=scope, project_store=project_store, client=client,
                            replace_mcp=replace_mcp or replace, replace_skills=replace_skills or replace,
                            verify_legacy=verify_legacy)
        if plan["ownership_conflict"]:
            raise core.AgentPackError(ownership_message(name, plan["ownership_conflict"]))
        reinstalls = [op for op in plan["operations"] if op.get("reinstall") and not verify_legacy]
        for item in reinstalls:
            mcp = item["action"].endswith("-mcp")
            if not (replace or (replace_mcp if mcp else replace_skills)):
                raise core.AgentPackError(_("旧版未核实的目标 {0} 已缺失。若要重装，请明确授权 {1}（MCP 使用 {2}）。").format(
                    item["name"], "--replace-mcp" if mcp else "--replace-skills",
                    "replaceMcp" if mcp else "replaceSkills"))
        blocking = [item for item in plan["conflicts"]
                    if not (replace or (replace_mcp and item.startswith(("mcp ", "project-mcp "))) or
                            (replace_skills and item.startswith(("skill ", "project-skill "))))]
        if blocking and not (verify_legacy and plan["upgrade"]):
            raise core.AgentPackError(_(
                "Claude 客户端已有同名内容，与当前包的内容不同，且并非由此包安装。"
                "请用 --replace 预览，或用 --replace-mcp / --replace-skills 只预览一类替换。"
                "核对后用 --apply --expect-plan DIGEST 应用。被替换的内容会移至恢复目录。{0}"
            ).format("; ".join(blocking)))
        result: dict[str, Any] = {
            "ok": True, "applied": False, "client": client, "package": name,
            "operations": _public(plan["operations"], plan["aware"], client), "overrides": plan["overrides"],
            "excluded": plan["excluded"], "native": plan["native"],
            "notes": ["restart Claude Code to load changed Skills and MCP servers"],
        }
        upgrade = plan["upgrade"]
        if verify_legacy and (not upgrade or upgrade.mode == "external" or replace or replace_mcp or replace_skills
                              or reset_overrides or retire_only or retire_plugins or retire_skills):
            raise core.AgentPackError(ownership_message(name, "legacy-selection"))
        if upgrade:
            result["upgrade"] = upgrade.mode
            result["project_id"] = core.project_id(layout.root)
            result["project_root"] = str(layout.root)
            result["state_file"] = str(plan["owner"].path)
            if upgrade.mode == "external":
                result["migrated_from"] = plan["legacy_root"]
            elif upgrade.mode == "project-update":
                allowed = {"keep-project-mcp", "keep-override-project-mcp", "conflict-project-mcp",
                           "update-project-mcp", "remove-project-mcp", "keep-project-skill",
                           "conflict-project-skill", "refresh-project-skill", "relink-project-skill",
                           "archive-project-skill"}
                extra = [op for op in plan["operations"] if op["action"] not in allowed]
                if (verify_legacy or reset_overrides or retire_only or retire_plugins or retire_skills
                        or (extra and not _nested_mcp_reinstalls(plan, extra))):
                    raise core.AgentPackError(ownership_message(name, "legacy-selection"))
                result["content_matches"] = not plan["pending"] and all(
                    op["action"].startswith("keep-") for op in plan["operations"])
                if scope == "all":
                    result["complete"] = False
                    result["warnings"] = [_("仅处理所选项目目标。全局包未绑定或更新，请单独核实。")]
            else:
                unchanged = all(item["action"].startswith("keep-") for item in plan["operations"])
                result["content_matches"] = unchanged
                if retire_only or retire_skills or retire_plugins or reset_overrides:
                    raise core.AgentPackError(ownership_message(name, "legacy-selection"))
                plan["state_only"] = verify_legacy or unchanged
                if not unchanged and not verify_legacy:
                    # Source changes may update a verified installation. No legacy removal or
                    # scope migration can be smuggled into the first update.
                    allowed = {"replace-package", "update-mcp", "update-project-mcp",
                               "conflict-mcp", "conflict-project-mcp", "conflict-project-skill"}
                    if (upgrade.mode != "verified" or plan["migrations"]
                            or any(not op["action"].startswith("keep-") and op["action"] not in allowed
                                   for op in plan["operations"])):
                        raise core.AgentPackError(ownership_message(name, "legacy-selection"))
                if upgrade.mode == "review" and not verify_legacy:
                    if replace or replace_skills or replace_mcp or reset_overrides:
                        raise core.AgentPackError(ownership_message(name, "legacy-state"))
                    result["ownership_conflict"] = "legacy-state"
                    result["warnings"] = [ownership_message(name, "legacy-state"),
                                          _("仅核对内容，未绑定项目。确认原项目和存储后，使用 --verify-legacy 预览记录升级。")]
                else:
                    if verify_legacy:
                        result["operations"] = []
                    result["operations"].append({"action": "upgrade-state", "name": name, "client": client})
        _report_status(result, plan, plan["view"], plan["pending"])
        digest = evidence.review_digest(plan, home, recovery_root, project_store,
                                        replace, replace_mcp, replace_skills, reset_overrides, verify_legacy)
        result["plan_digest"] = digest
        # The same selected conflicts that needed replacement authority above need review
        # before any part of this transaction can run. Identity review writes only state.
        missing = expect_plan is core.NO_CONFIRMATION
        if apply and missing and plan["conflicts"] and not verify_legacy:
            raise core.AgentPackError(_("替换冲突需要确认。若已核对这份计划，保留原参数，用 --apply --expect-plan DIGEST"
                                        "（MCP 设 apply=true 并传 expectPlan），DIGEST 取自该次预览的 plan_digest。"
                                        "否则先保留替换选项，去掉 --apply（MCP 设 apply=false）预览并核对。"))
        mismatch = not missing and (not isinstance(expect_plan, str) or digest != expect_plan)
        if mismatch or (verify_legacy and apply and missing):
            if verify_legacy:
                raise core.AgentPackError(_("确认与当前计划不符。请重新预览，核对后用 --expect-plan 传入摘要。"))
            raise core.AgentPackError(_("确认与当前计划不符。请重新预览，核对后用 --expect-plan 传入 plan_digest（MCP 使用 expectPlan）。"))
        summary = {} if verify_legacy else _conflict_summary(plan["conflicts"])
        if summary:
            result["conflicts"] = summary
            result.setdefault("warnings", []).extend(_global_warnings(home, summary))
        if summary or reinstalls:
            result["management"] = []
            for item in plan["operations"]:
                if not item["action"].startswith("conflict-") and not item.get("reinstall"):
                    continue
                scope_info = _scope_of_operation(item)
                target = item.get("to") or str(user_config(home, client))
                entry = {"kind": item["action"].split("-")[-1], "name": item["name"], "to": target,
                         "scope": scope_info["scope"], "store": item.get("store", scope_info["store"]),
                         "future_update": True, "future_retirement": True}
                if item.get("reinstall"):
                    entry["reinstall"] = True
                    message = _("重装后将持续管理缺失目标，可自动更新和退役。{0} {1} [{2}] {3}")
                else:
                    message = _("替换后将持续管理新目标，可自动更新和退役。{0} {1} [{2}] {3}")
                result["management"].append(entry)
                result.setdefault("warnings", []).append(message.format(
                    entry["kind"], entry["name"], entry["store"], target))
            if not apply and summary:
                result["warnings"].append(_("核对冲突范围、目标和管理权限后，保留原选项，用 --apply --expect-plan 传入本次 plan_digest"
                                            "（MCP 设 apply=true 并传 expectPlan）。"))
            elif not apply:
                result["warnings"].append(_("本次重装无冲突。保留授权选项，加 --apply（MCP 设 apply=true）即可，无需摘要。"))
        if types != frozenset(SYNC_TYPES):
            result["only"] = sorted(types)
        if plan["aware"]:
            result["scope"] = scope
            result["by_scope"] = plan["scope_counts"]
            result["narrowing"] = plan["narrowing"]
            result["skipped"] = plan["skipped"]
            if plan["migrations"]:
                result["migrations"] = plan["migrations"]
            if plan["shadowed"]:
                result["shadowed"] = plan["shadowed"]
            if plan["degraded"]:
                result["degraded"] = plan["degraded"]
            notes = [scoping.narrowing_note()] if plan["narrowing"] else []
            if plan["undeclared"]:
                notes.append(scoping.undeclared_warning(plan["undeclared"]))
            notes += [scoping.widen_warning(item["kind"], item["name"]) for item in plan["migrations"]
                      if item["direction"] == "widen"]
            notes += [scoping.sync_folder_warning(item["service"]) for item in plan["degraded"]]
            notes += [scoping.shadow_warning(item) for item in plan["shadowed"]]
            if notes:
                result["warnings"] = [*result.get("warnings", []), *notes]
        if plan["residuals"]:
            result["residuals"] = plan["residuals"]
        changes = [item for item in plan["operations"] if not item["action"].startswith(("keep-", "skip-"))]
        if upgrade and upgrade.mode != "external" and (verify_legacy or upgrade.mode == "verified"):
            changes.append({"action": "upgrade-state"})
        if not apply or not changes:
            if plan["pending"]:
                _pending_warnings(result)
            result["applied"] = (apply and not changes and not result.get("ownership_conflict") and not plan["pending"]
                                 and not (upgrade and upgrade.mode == "project-update"))
            return result
        result["recovery"] = str(_apply(plan, plan["tree"], home, recovery_root))
        result["applied"] = True
        if "committed" in plan:
            _report_status(result, plan, plan["committed"], plan["outstanding"])
        if result.get("pending"):
            _pending_warnings(result)
        return result


def _report_status(result, plan, receipt, pending):
    """A matching unverified entry needs no update. It still carries no retirement rights."""
    for key in ("unverified_mcps", "unverified_skills"):
        if plan["upgrade"] or key in receipt or key in result:
            result[key] = receipt.get(key, {})
    if pending or "pending" in result:
        result["pending"] = pending
    partial = (result.get("upgrade") == "project-update" and plan["scope"] == "all")
    if result["applied"] and not plan.get("state_only") and "content_matches" in result:
        result["content_matches"] = not pending and not plan["skipped"]
    if plan["upgrade"] or pending or "pending" in result or plan["skipped"] or any(
            key in result for key in ("unverified_mcps", "unverified_skills")):
        result["complete"] = not (partial or pending or plan["skipped"] or result.get("ownership_conflict")
                                  or plan.get("state_only") and not result.get("content_matches"))


def _pending_warnings(result):
    for item in result["pending"]:
        if item["reason"] == "carrier-update":
            warning = _("项目启动器 {0} 的用户包运行配置待更新。请单独核实并预览包更新，再检查项目。").format(item["name"])
        else:
            warning = _("归属待核实，保留原位置。{0} {1} [{2}] ({3})").format(
                item["kind"], item["name"], item["store"], item["reason"])
        result.setdefault("warnings", []).append(warning)


def _project_hashes(state: dict[str, Any]) -> dict[str, str]:
    scopes = state.get("scopes")
    value = scopes.get("project_hashes") if isinstance(scopes, dict) else None
    return value if isinstance(value, dict) else {}


def _final_mcp_state(plan, before, user, project, removed):
    """Overlay only the targets this transaction actually wrote or retired."""
    users = dict(user) if plan["do_user"] else dict(before.get("mcps", {}))
    projects = evidence.project_entries(before)
    for key in removed:
        projects.pop(key, None)
    projects.update(project)
    return users, projects


def _final_skill_state(plan: dict[str, Any], before: dict[str, Any]) -> dict[str, str]:
    """Owned Skills after an apply and where each sits (name -> ``user`` | ``project:link`` | ``project:copy``).

    A scope the plan did not handle (``--scope``) keeps what the previous state recorded for it.
    """
    old_places = _state_scopes(before, "skills")
    retired = set(plan["retired_project_skills"])
    places: dict[str, str] = {}
    previous = dict.fromkeys(before.get("skills", []), "user") | {n: p for n, p in old_places.items() if p != "user"}
    for name, place in previous.items():
        handled = plan["do_user"] if place == "user" else plan["do_project"]
        if not handled or (place != "user" and name not in retired and name not in plan["project_skill_places"]):
            places[name] = place
    if plan["do_user"]:
        for name in plan["state_skills"]:
            places[name] = "user"
    if plan["do_project"]:
        places.update(plan["project_skill_places"])
    return places


def _scopes_record(plan: dict[str, Any], before: dict[str, Any], skills: dict[str, str] | None,
                   mcps: tuple[dict, dict] | None) -> dict[str, Any]:
    """``scopes``: where each owned entry actually sits, and the hashes of the project-level MCP entries. Written
    only once a project declares a scope; a state without it reads as all ``user``."""
    if not plan["aware"] and "scopes" not in before:
        return {}
    old = before.get("scopes") if isinstance(before.get("scopes"), dict) else {}
    scopes = dict(old)
    if mcps is not None:
        scopes.update(evidence.project_fields(*mcps))
    else:
        scopes.setdefault("mcps", {})
        scopes.setdefault("project_hashes", {})
    scopes["skills"] = dict(skills) if skills is not None else dict(old.get("skills", {}))
    return {"scopes": scopes}


def _restore_bytes(path: Path, data: bytes | None, mode: int) -> None:
    """Put a file back exactly as it was (or remove it when it did not exist)."""
    from agent_pack_guard import before_replace
    if data is None:
        if path.exists() or path.is_symlink():
            before_replace(path)
            path.unlink()
        return
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, mode)
        before_replace(path)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _apply(plan: dict[str, Any], built: Path, home: Path, recovery_root: Path | None) -> Path:
    core.require_native_interfaces(__file__)
    name, client = plan["name"], plan["client"]
    package, record = package_root(home, name), record_path(home, name, client)
    recovery_base = (recovery_root or home / ".agent-pack" / "recovery").expanduser().resolve()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    transaction = recovery_base / f"{stamp}-{client}-{name}"
    inputs = plan["inputs"]
    upgrade = plan["upgrade"]
    before = upgrade.state if upgrade else plan["owner"].object()
    installation = plan["installation"]
    try:
        require_receipt_format(plan["owner"])
        installation.check_claims(plan["owner"])
        for path in installation.paths:
            installation.check(path)
        for original in inputs.values():
            original.check()
    except (OSError, ValueError, RuntimeError) as exc:
        raise core.AgentPackError("Claude sync inputs changed after planning. Refresh before retrying.") from exc
    made_dirs = []
    ext.make_parents(home, made_dirs)
    transaction.mkdir(parents=True, mode=0o700)
    config_bytes = inputs["config"].raw
    config = inputs["config"].object() if config_bytes else {}
    original_config = json.loads(json.dumps(config))
    config_mode = inputs["config"].mode
    project_input = inputs.get("project")
    file_bytes = project_input.raw if project_input else None
    file_mode = project_input.mode if project_input and project_input.key else 0o644
    files = guard.Transaction({})
    moved: list[tuple[Path, Path, guard.Tree]] = []
    created: dict[Path, guard.Tree] = {}
    actions = {(item["action"], item["name"]): item for item in plan["operations"]}

    def archive(path: Path, bucket: str, item_name: str) -> None:
        archived = transaction / bucket / item_name
        archived.parent.mkdir(parents=True, exist_ok=True)
        installation.check(path)
        expected = installation.paths.get(path)
        if expected is None or guard.tree(archived) is not None:
            raise guard.Changed("archive-conflict")
        moved.append((archived, path, expected))
        guard.move_checked(path, archived, expected)

    def publish(path: Path, build) -> None:
        ext.make_parents(path.parent, made_dirs)
        parents = guard.directories(path, True)
        with tempfile.TemporaryDirectory(prefix=".agent-pack-", dir=path.parent) as staging:
            staged = Path(staging) / "entry"
            build(staged)
            expected = guard.tree(staged)
            if guard.directories(path, True) != parents or guard.tree(path) is not None:
                raise guard.Changed("destination-changed")
            created[path] = guard.Tree(parents, expected.content, expected.objects)
            os.rename(staged, path)
            created[path].check(path)

    def link(path: Path, target: Path | str) -> None:
        publish(path, lambda staged: os.symlink(target, staged, target_is_directory=True))

    def copy_project(item, staged):
        source, resolved = item["_source"], item["_resolved"]
        installation.check(resolved)
        if source.resolve(strict=True) != resolved:
            raise guard.Changed("source-changed")
        core._copy_skill(source, staged, allowed_root=plan["layout"].root)
        installation.check(resolved)
        if source.resolve(strict=True) != resolved or guard.tree(staged).content != item["_content"]:
            raise guard.Changed("copy-changed")

    def publish_receipt(receipt):
        root = plan["layout"].root
        committed = evidence.publish(files, receipt, root)
        # Derive observations from the same read-back inputs while rollback is still possible.
        client_file = files.current["config"]
        pending = legacy.pending(committed, plan["layout"], client_file.object() if client_file.raw else {},
                                 dict(files.current), installation, plan["built"], plan["rendered"],
                                 set(plan["desired_skills"]))
        pending.extend(item for item in plan["pending"] if item["reason"] == "carrier-update")
        files.check()
        plan.update(committed=committed, outstanding=pending)

    def verify_trees():
        require_receipt_format(plan["owner"])
        installation.check_claims(plan["owner"])
        for path in installation.paths.keys() - created.keys() - {old for _, old, _ in moved}:
            installation.check(path)
        for path, expected in created.items():
            expected.check(path)
        for archived, _, expected in moved:
            expected.check(archived, moved=True)

    try:
        if upgrade and upgrade.mode != "external":
            backup = transaction / "state.json.before"
            backup.write_bytes(plan["owner"].raw)
            backup.chmod(0o600)
        if plan.get("state_only"):
            # Upgrade only the receipt. Client stores (including unrelated sections and credentials)
            # retain their original bytes, mode and file identity.
            inputs = dict(inputs)
            inputs["state"] = guard.capture(plan["owner"].path, True)
            plan["owner"].check()
            files = guard.Transaction(inputs, validate=verify_trees)
            publish_receipt(before | {"updated_at": stamp})
            return transaction
        if ("install-package", name) in actions or ("replace-package", name) in actions:
            if package.exists():
                archive(package, "replaced-package", name)
            publish(package, lambda staged: shutil.copytree(built, staged, symlinks=False))
        if ("relink-record", name) in actions or ("link-record", name) in actions:
            if record.is_symlink() or record.exists():
                previous = _link_target(record)
                core._write_json_atomic(transaction / "record.json",
                                        {"record": str(record), "target": str(previous) if previous else None}, mode=0o600)
                archive(record, "replaced-records", name)
            link(record, package)
        for item in plan["operations"]:
            action, item_name = item["action"], item["name"]
            if action in ("relink-skill", "conflict-skill", "remove-skill", "archive-skill"):
                path = Path(item.get("to") or item["from"])
                if path.is_symlink() or path.exists():
                    archive(path, "replaced-skills" if action != "archive-skill" else "skills", item_name)
            if action in ("link-skill", "relink-skill", "conflict-skill"):
                link(Path(item["to"]), package / "skills" / item_name)
            if action in ("relink-project-skill", "refresh-project-skill", "conflict-project-skill"):
                path = Path(item["to"])
                if path.is_symlink() or path.exists():
                    archive(path, "replaced-project-skills", item_name)
            if action == "archive-project-skill":
                archive(Path(item["from"]), "project-skills", item_name)
            if action in PROJECT_SKILL_ACTIONS and not action.startswith("keep-"):
                path = Path(item["to"])
                if item["mode"] == "link":
                    link(path, item["target"])
                else:
                    publish(path, lambda staged: copy_project(item, staged))
            if action == "archive-plugin":
                archive(Path(item["from"]), "plugins", item_name)
        # A sync that does not include mcp never opens ~/.claude.json for writing (#68).
        user_mcp_ops = any(item["action"].endswith("-mcp") and not item["action"].endswith("-project-mcp")
                           and not item["action"].startswith("skip-") for item in plan["operations"])
        # (a scope-aware plan with no user-level MCP operation leaves ~/.claude.json's user section alone)
        servers = (config.setdefault(_root_key(client), {})
                   if "mcp" in plan["only"] and plan["do_user"] and (user_mcp_ops or not plan["aware"]) else {})
        replaced: dict[str, Any] = {}
        mcp_state: dict[str, str] = {}
        for item in plan["operations"]:
            action, server = item["action"], item["name"]
            if action in ("add-mcp", "update-mcp", "conflict-mcp", "keep-mcp", "keep-override-mcp"):
                if action in ("update-mcp", "conflict-mcp") and server in servers:
                    replaced[server] = servers[server]
                servers[server] = item["_entry"]
                if action.startswith("keep-"):
                    if item["_managed"]:
                        mcp_state[server] = before["mcps"][server]
                else:
                    mcp_state[server] = guard.digest(item["_entry"])
                    installation.record_mcp("user", server, item["_entry"])
            elif action == "remove-mcp":
                replaced[server] = servers.pop(server)
        if replaced:
            core._write_json_atomic(transaction / "replaced-mcp.json", {"mcpServers": replaced}, mode=0o600)
        # Project-level entries: Claude local (inside ~/.claude.json, written with the user-level change in one
        # atomic replace) and the project file .mcp.json.
        project_state: dict[tuple[str, str], str] = {}
        removed_project: set[tuple[str, str]] = set()
        local_set: dict[str, Any] = {}
        file_set: dict[str, Any] = {}
        local_drop: set[str] = set()
        file_drop: set[str] = set()
        for item in plan["operations"]:
            action, server = item["action"], item["name"]
            if action in PROJECT_ACTIONS:
                local = item["store"] == scoping.LOCAL_MCP
                if not action.startswith("keep-"):
                    place = "project:local" if local else "project:file"
                    project_state[place, server] = guard.digest(item["_entry"])
                    installation.record_mcp(place, server, item["_entry"])
                    (local_set if local else file_set)[server] = item["_entry"]
            elif action == "remove-project-mcp":
                removed_project.add(("project:local" if item["store"] == scoping.LOCAL_MCP else "project:file", server))
                (local_drop if item["store"] == scoping.LOCAL_MCP else file_drop).add(server)
        if local_set or local_drop:
            key = local_section(config, plan["layout"].root)[0]
            if key is None:
                raise core.AgentPackError("claude local MCP store changed shape since the preview")
            if config_bytes is not None:   # the original file, before any write (it may hold the user's own values)
                backup = transaction / "claude.json.before"
                backup.write_bytes(config_bytes)
                os.chmod(backup, 0o600)
            section = config.setdefault("projects", {}).setdefault(key, {})
            local_servers = section.setdefault(_root_key(client), {})
            local_servers.update(local_set)
            for server in local_drop:
                local_servers.pop(server, None)
        # Package creation can create previously missing parents of the state file.
        # Compare existing ancestors, file identity and bytes before binding the new chain.
        watched = {}
        writes = {"config": config != original_config, "project": bool(file_set or file_drop),
                  "state": not plan["retire_only"]}
        for key, original in inputs.items():
            current = guard.capture(original.path, writes[key])
            if (current.raw != original.raw or current.key != original.key
                    or current.parents[:len(original.parents)] != original.parents
                    or current.parents != original.parents and current.parents not in {
                        chain for directory, chain in made_dirs if directory in original.path.parents}):
                raise guard.Changed("sync-input-changed")
            watched[key] = current
        verify_trees()
        files = guard.Transaction(watched, validate=verify_trees)
        if config != original_config:
            files.json("config", config, mode=config_mode)
        if file_set or file_drop:
            if file_bytes is not None:
                backup = transaction / "project-mcp.json.before"
                backup.write_bytes(file_bytes)
                os.chmod(backup, 0o600)
            data = project_input.object() if file_bytes else {}
            file_servers = data.setdefault(_root_key(client), {})
            file_servers.update(file_set)
            for server in file_drop:
                file_servers.pop(server, None)
            files.json("project", data, mode=file_mode)
        for server in plan["carried_mcps"]:   # project-declared, already owned at the user level: keep owning it
            if "mcp" in plan["only"]:
                mcp_state.setdefault(server, before["mcps"][server])
        if not plan["retire_only"]:
            # A partial sync records only the types it handled; the others keep their recorded ownership.
            only = set(plan["only"])
            final = _final_mcp_state(plan, before, mcp_state, project_state, removed_project) if "mcp" in only else None
            skill_places_final = _final_skill_state(plan, before) if "skills" in only else None
            skills_final = (sorted(name for name, place in skill_places_final.items() if place == "user")
                            if skill_places_final is not None else before.get("skills", []))
            installation.record("package", package, created)
            installation.record("record", record, created)
            for item in plan["operations"]:
                action, label = item["action"], item["name"]
                if action.endswith("-skill") and not action.startswith("skip-"):
                    scope = "project" if action.endswith("-project-skill") else "user"
                    key = f"{scope}:{label}"
                    if "from" in item:
                        installation.after.pop(key, None)
                    else:
                        installation.record(key, Path(item["to"]), created)
                if action in ("remove-mcp", "remove-project-mcp"):
                    place = ("user" if action == "remove-mcp" else
                             "project:local" if item["store"] == scoping.LOCAL_MCP else "project:file")
                    installation.after.pop(f"mcp:{place}:{label}", None)
            receipt = {
                "installation": installation.after,
                **legacy.remaining(before, plan["operations"]),
                "declared_mcps": (plan["desired_mcps"] if "mcp" in only else before.get("declared_mcps", [])),
                "schema_version": STATE_SCHEMA, "package": name, "project_id": core.project_id(plan["layout"].root),
                "skills": skills_final, "mcps": final[0] if final else before.get("mcps", {}),
                "updated_at": stamp} | _scopes_record(plan, before, skill_places_final, final)
            if before.get("mixed_stores"):
                receipt["mixed_stores"] = True
            if before.get("project_receipts"):
                receipt["project_receipts"] = before["project_receipts"]
            if upgrade and upgrade.mode == "project-update":
                receipt = evidence.with_project_receipt(plan["owner"].object(), receipt)
            publish_receipt(receipt)
    except Exception as exc:
        missing = files.rollback()["unrestored"]
        originals = {path: (archived, expected) for archived, path, expected in moved}
        for i, (path, token) in enumerate(reversed(created.items())):
            try:
                if path in originals:
                    archived, expected = originals[path]
                    expected.check(archived, moved=True)
                if path.exists() or path.is_symlink():
                    guard.move_checked(path, transaction / f"rollback-{i}", token)
            except Exception:
                missing.append(ext.display(path, home, plan["layout"].root))
        for archived, original, expected in reversed(moved):
            try:
                if archived.exists() or archived.is_symlink():
                    guard.move_checked(archived, original, expected, restoring=True)
                else:
                    expected.check(original)
            except Exception:
                missing.append(ext.display(original, home, plan["layout"].root))
        missing.extend(ext.display(path, home, plan["layout"].root) for path in ext.remove_empty_parents(made_dirs))
        if missing:
            raise core.AgentPackError("claude sync partial, unrestored: " + ", ".join(dict.fromkeys(missing))
                                      + f" (recovery: {transaction})") from exc
        raise core.AgentPackError(f"claude sync rolled back: {type(exc).__name__}") from exc
    return transaction


# ---------------------------------------------------------------- drift (doctor)

def _version_only(package, built):
    """Compare every other byte and mode in scratch before describing a manifest-only difference."""
    installed = guard.capture(package / "plugin.json")
    current = guard.capture(built / "plugin.json")
    if not installed.raw or not current.raw or installed.mode != current.mode:
        return False
    old, new = installed.object(), current.object()
    if old.get("version") == new.get("version") or old != new | {"version": old.get("version")}:
        return False
    equivalent = built.parent / "manifest-check"
    shutil.copytree(built, equivalent, symlinks=True)
    (equivalent / "plugin.json").write_bytes(installed.raw)
    installed.check()
    return guard.tree(equivalent).content == guard.tree(package).content


def drift(project: Path, home: Path | None = None, client: str | None = None) -> dict[str, Any]:
    home = (home or Path.home()).expanduser().resolve()
    client = _client(client)
    with _build_directory() as temporary:
        layout = core.load_project_layout(project)
        name = core._package_name(layout.root)
        built = core._build_package(core.inventory_project(layout.root), name, Path(temporary), client, home)
        plan = plan_project(project, home, built=built, client=client, diagnostic=True)
        version_only = False
        if not plan["ownership_conflict"] and any(op["action"] == "replace-package" for op in plan["operations"]):
            try:
                version_only = _version_only(package_root(home, name), built)
            except (OSError, ValueError, RuntimeError):
                pass  # Keep the full difference if a narrower classification cannot be verified.
    report: dict[str, Any] = {"client": client, "package": name, "missing": [], "different": [],
                              "overrides": plan["overrides"], "stale": [], "native": plan["native"],
                              "excluded": plan["excluded"], "dangling": [], "coupled": plan["legacy_root"]}
    # Planning defaults to local. Inspect every recorded project file separately, without
    # interpreting the absence of a second, local installation as a missing entry.
    files = {key for store, key in plan["project_entries"] if store == "project:file"}
    if files:
        try:
            raw = guard.capture(_project_file(layout.root)).object().get(_root_key(client), {})
        except (ValueError, OSError, RuntimeError):
            raw = None
        for server in sorted(files):
            item = f"mcp {server} [project:file]"
            expected = plan["rendered"].get(server)
            if not isinstance(raw, dict):
                report["different"].append(item)
            elif server not in raw:
                report["missing"].append(item)
            elif expected is None:
                report["stale"].append(item)
            elif classify_mcp(expected, raw[server], reset=True)[0] != "keep":
                report["different"].append(item)
    if plan["pending"]:
        report["pending"] = plan["pending"]
        for item in plan["pending"]:
            field = "stale" if item["reason"] == "retire" else "different"
            report[field].append(f'{item["kind"]} {item["name"]} [{item["store"]}] ({item["reason"]})')
    if plan["upgrade"] and plan["upgrade"].mode in ("review", "project-update"):
        plan["ownership_conflict"] = plan["ownership_conflict"] or "legacy-state"
    if plan["ownership_conflict"]:
        report["ownership_conflict"] = plan["ownership_conflict"]
        report["different"].append(ownership_message(name, plan["ownership_conflict"]))
    for item in plan["operations"]:
        action, item_name = item["action"], item["name"]
        if (action.endswith("-project-mcp") and item_name in files
                and ("project:local", item_name) not in plan["project_entries"]):
            continue
        if action in ("install-package", "link-record", "link-skill", "add-mcp", "add-project-mcp",
                      "link-project-skill", "copy-project-skill"):
            report["missing"].append(f"{action.split('-')[1]} {item_name}")
        elif action == "replace-package" and version_only:
            report["package_difference"] = "version-only"
            report["different"].append(_("包 {0} 仅 plugin.json 版本指纹不同，包内运行内容一致。").format(item_name))
        elif action in ("replace-package", "relink-skill", "conflict-skill", "update-mcp", "conflict-mcp",
                        "update-project-mcp", "conflict-project-mcp", "relink-project-skill",
                        "refresh-project-skill", "conflict-project-skill"):
            report["different"].append(f"{action.split('-')[-1]} {item_name}")
        elif action in ("remove-skill", "remove-mcp", "remove-project-mcp", "archive-project-skill"):
            report["stale"].append(f"{action.split('-')[1]} {item_name}")
    skills_root = home / ".claude" / "skills"
    if skills_root.is_dir():
        report["dangling"] += [f"skill {path.name}" for path in sorted(skills_root.iterdir())
                               if path.is_symlink() and not path.exists()]
    record = record_path(home, name, client)
    config = _read_config(home, client).get(_root_key(client), {})
    for server, entry in sorted(config.items()):
        for text in _strings(entry):
            if text.startswith(str(record) + os.sep) and not Path(text).exists():
                report["dangling"].append(f"mcp {server}: {text}")
                break
    if plan["shadowed"]:   # advisory only: never part of in_sync
        report["advisories"] = plan["shadowed"]
    report["in_sync"] = not (report["missing"] or report["different"] or report["stale"]
                             or report["dangling"] or report["coupled"])
    return report
