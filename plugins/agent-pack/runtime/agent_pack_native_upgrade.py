"""Check historical 6.17 receipts separately from explicit, store-specific updates.

A launcher may identify the carrier's project. Even an exact launcher hash
can describe a pre-existing personal entry that the old writer kept.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import agent_pack_config as core
import agent_pack_guard as guard
import agent_pack_native_ownership as evidence
import agent_pack_sync_scope as scoping
from i18n_agent_pack import _


INTERFACE_REQUIRES = (("agent-pack.native-state", "read", 2, 2),
                      ("agent-pack.native-state", "write", 2, 2))

@dataclass
class Upgrade:
    state: dict
    mode: str
    targets: set
    files: dict


def require(condition):
    if not condition:
        raise guard.Changed("unverified-installation")


def retained_runtime(state, config, layout, record, package, built):
    """Keep launcher dependencies still referenced by unresolved clients after withdrawal."""
    import agent_pack_native_package as native

    for name, place in state.get("unverified_mcps", {}).items():
        if place == "project:file":
            continue  # A machine-specific launcher cannot be installed here.
        if place == "user":
            servers = config.get(native._root_key(), {})
        else:
            _key, servers, error = native.local_section(config, layout.root)
            if error:
                raise core.AgentPackError(_(scoping.REASONS[error]))
        entry = servers.get(name)
        filename = hashlib.sha256(name.encode()).hexdigest()[:16] + ".json"
        if not isinstance(entry, dict) or not native._references(entry, record / "runtime" / filename):
            continue
        for item in (filename, "mcp_env_launcher.py"):
            path = Path("runtime") / item
            if (package / path).is_file() and not (built / path).exists():
                yield path


def carrier_changed(name, entry, record, built, package):
    """The client command can stay constant while the launcher's private input changes."""
    args = entry.get("args")
    if not args or args[0] != str(record / "runtime/mcp_env_launcher.py"):
        return False
    config = hashlib.sha256(name.encode()).hexdigest()[:16] + ".json"
    for filename in (config, "mcp_env_launcher.py"):
        installed = guard.tree(package / "runtime" / filename)
        proposed = guard.tree(built / "runtime" / filename)
        if not installed or not proposed or installed.content != proposed.content:
            return True
    return False


def _launcher(entry, layout, record, built, name):
    env = layout.credential_env_file
    if not env or not env.resolve().is_relative_to(layout.root):
        return False
    file = hashlib.sha256(name.encode()).hexdigest()[:16] + ".json"
    if not (built / "runtime" / file).is_file() or not (built / "runtime/mcp_env_launcher.py").is_file():
        return False
    args = entry.get("args")
    return (isinstance(args, list) and len(args) >= 5 and args[:4] == [
        str(record / "runtime/mcp_env_launcher.py"), "--env-file", str(env.resolve()), "--config"]
        and args[4] == str(record / "runtime" / file))


def _unique_root(layout, name):
    candidates = []
    for parent in layout.credential_env_file.resolve().parents:
        if parent.name and core._package_name(parent) == name:
            candidates.append(parent)
    return candidates == [layout.root]


def _expanded_root(source, expected, root):
    """Require the original placeholder and its exact expansion in both the package and live entry."""
    for key in ("command", "args"):
        originals, rendered = source.get(key), expected.get(key)
        if key == "command":
            originals, rendered = [originals], [rendered]
        if not isinstance(originals, list) or not isinstance(rendered, list):
            continue
        for before, after in zip(originals, rendered):
            if (isinstance(before, str) and before.startswith("__REPO_ROOT__/")
                    and before.replace("__REPO_ROOT__", str(root)) == after
                    and ".." not in Path(after).parts):
                return True
    return False


def _original_package(package, built, observed, only):
    """Check the 6.17 export fingerprint in private scratch. It proves no project identity."""
    snapshot = built.parent / "receipt-package"
    shutil.copytree(package, snapshot, symlinks=True)
    require(guard.tree(snapshot).content == observed.content)
    require(all(not item.is_symlink() and item.name not in core.COPY_IGNORE for item in snapshot.rglob("*")))
    require({item.name for item in snapshot.iterdir()} <= {"plugin.json", "mcp.json", "skills", "runtime"})
    require((snapshot / "skills").is_dir())
    # A skills-only export still fingerprints the full build. Supply the unselected
    # pieces in private scratch for the checksum only, never in the installed tree.
    partial = not (snapshot / "mcp.json").is_file()
    if partial:
        require(only == {"skills"} and not (snapshot / "runtime").exists())
        shutil.copy2(built / "mcp.json", snapshot / "mcp.json")
        if (built / "runtime").is_dir():
            shutil.copytree(built / "runtime", snapshot / "runtime")
    manifest = core._read_json(built / "plugin.json")
    path = snapshot / "plugin.json"
    # Export computes its fingerprint before filling in the version suffix.
    core._write_json_atomic(path, manifest | {"version": "1.0.0"})
    fingerprint = core._tree_fingerprint(snapshot)[:12]
    core._write_json_atomic(path, manifest | {"version": "1.0.0+project." + fingerprint})
    if partial:
        (snapshot / "mcp.json").unlink()
        if (snapshot / "runtime").is_dir():
            shutil.rmtree(snapshot / "runtime")
    require(guard.tree(snapshot).content == observed.content)
    return snapshot


def _match_carrier(native, layout, home, name, package, built, external, installation, only):
    """Require a real generated package, including the companion files of its actual driver."""
    observed = installation.capture(package)
    require(observed and not package.is_symlink())
    if external:
        drivers = [driver for driver in core._registry().ids_with_sync("plugin-dir")
                   if core.package_parent(driver, home) / name == package]
        require(len(drivers) == 1)
        expected = core._build_package(core.inventory_project(layout.root), name, built.parent / "original",
                                       drivers[0], home)
    elif only != frozenset(native.SYNC_TYPES) and observed.content != guard.tree(built).content:
        expected = native._compose_package(built.parent / "empty", built, only, built.parent / "partial")
    else:
        expected = built
    baseline = built
    if observed.content != guard.tree(expected).content:
        require(not external)
        baseline = _original_package(package, built, observed, only)
    installation.check(package)
    return observed, baseline


def inspect(layout, home, name, state, installation, built, config, package, record, external,
            scope, project_store, only, replace_mcp, replace_skills, verify_legacy):
    """Return a proposed state and the evidence to recheck. Never infer identity from a slug."""
    import agent_pack_native_package as native

    original = external or package
    baseline = built
    record_tree = installation.capture(record)
    has_carrier = bool(record_tree or installation.capture(package))
    pid = core.project_id(layout.root)
    anchored = state.get("project_id") == pid
    require(not state.get("project_id") or anchored)
    users = state.get("mcps", {})
    places = native._state_scopes(state, "mcps")
    hashes = native._project_hashes(state)
    skills = set(state.get("skills", []))
    locations = native._state_scopes(state, "skills")
    if external:
        require(not state and not installation.capture(package) and scope == "all"
                and only == frozenset(native.SYNC_TYPES))
    else:
        require(state.get("updated_at") and isinstance(state.get("skills"), list)
                and isinstance(state.get("mcps"), dict) and "installation" not in state)
    updates = state.get("project_updates", {})
    require(isinstance(updates, dict))
    for other_id, previous in updates.items():
        require(evidence.valid_id(other_id) and isinstance(previous, dict) and previous.keys() <= hashes.keys())
    receipts = state.get("project_receipts", {})
    prior = evidence.project_receipt(state, pid)
    # Select the project independently of any carrier. A reviewed global upgrade follows
    # the full verification path below, even after a successful targeted replacement.
    if not external and not anchored and not verify_legacy and scope != "user":
        selected = project_update(native, layout, home, state, built, config, project_store, only,
                                  scope, replace_mcp, replace_skills, installation, prior)
        if selected:
            return selected
    require(updates.keys() <= {pid})
    proof, copies, observations = {}, {}, {}
    if has_carrier:
        require(record_tree and record.is_symlink() and os.readlink(record) == str(original))
        if external:
            require(any(core.package_parent(d, home) / name == original
                        for d in core._registry().ids_with_sync("plugin-dir")))
        tree, baseline = _match_carrier(native, layout, home, name, original, built, external, installation, only)
        if not external:
            proof.update(package=evidence.tree_proof(package, tree), record=evidence.tree_proof(record, record_tree))
    else:
        require(scope == "project" and not skills and not users and (locations or places))
    inventory = core.inventory_project(layout.root)
    sources = {s.name: Path(s.path) for s in inventory.skills}
    definitions = {item.name: item.config for item in inventory.mcps if item.portable}
    entries = native._render_package_mcps(baseline, home, name)
    if baseline != built:
        # An older export must still agree with the receipt, the linked targets and any path anchor.
        require(set(entries) == users.keys() | hashes.keys())
        require({p.name for p in (baseline / "skills").iterdir()} == skills | locations.keys())
        for server, entry in entries.items():
            if native._references(entry, record):
                require(_launcher(entry, layout, record, baseline, server))
            source = definitions.get(server, {})
            if "__REPO_ROOT__/" in str(source) and not native._references(entry, record):
                require(_expanded_root(source, entry, layout.root))
    if external:
        skills = set(sources)
        users = dict.fromkeys(entries)
        require(set(native._render_package_mcps(original, home, name)) == set(users))
    released = prior.get("released", {})
    if released.get("skills"):
        locations = dict(locations)
        for skill in released["skills"]:
            require(skill in locations and locations.pop(skill) != "user" and skill not in sources)
            require(installation.capture(layout.root / ".claude/skills" / skill) is None)
    require(all(v in ("user", "project:copy", "project:link") for v in locations.values()))
    require(all(k in skills for k, v in locations.items() if v == "user"))
    for skill in skills | locations.keys():
        require(skill in sources and sources[skill].resolve().is_relative_to(layout.root))
        place = locations.get(skill, "user")
        user = place == "user"
        require(user == (skill in skills))
        require(core.declared_scope(layout, "skill", skill) == ("user" if user else "project"))
        path = (home if user else layout.root) / ".claude/skills" / skill
        token = installation.capture(path)
        require(token)
        if not user and evidence.Installation(prior).owned("project:" + skill, path):
            proof["project:" + skill] = evidence.tree_proof(path, token)
            continue
        if place == "project:copy":
            require(path.is_dir() and not path.is_symlink()
                    and token.content == guard.tree(baseline / "skills" / skill).content)
        else:
            link = original / "skills" / skill if user else os.path.relpath(sources[skill], path.parent)
            require(path.is_symlink() and os.readlink(path) == str(link) and path.is_dir())
        # A 6.17 keep and a newly created link or directory share the same receipt.
        # An external bootstrap, in contrast, is being rewired to a new dedicated package.
        if external:
            proof["user:" + skill] = evidence.tree_proof(path, token)
        else:
            copies[skill] = place
            observations["skill:" + skill] = evidence.tree_proof(path, token)

    require(set(hashes) == {k for k, v in places.items() if v != "user"})
    require(all(v in ("user", "project:local", "project:file") for v in places.values()))
    require(all(k in users for k, v in places.items() if v == "user"))
    require(not users.keys() & hashes.keys())
    # The export above is historical. For identity review, replay only verified
    # project transitions and recheck the vacated stores as well as the destinations.
    managed_entries = evidence.project_entries(prior)
    vacated = {(store, key) for store in evidence.PROJECT_STORES for key in released.get(store, {})}
    if vacated:
        require(not vacated.intersection(managed_entries))
        places, hashes = dict(places), dict(hashes)
        live = native._render_package_mcps(built, home, name)
        for store, key in vacated:
            if places.get(key) == store:
                del places[key], hashes[key]
            if not any(server == key for _, server in managed_entries):
                require(key not in live and key not in definitions)
        for (store, key), digest in managed_entries.items():
            require(key not in users and key in live)
            places[key], hashes[key] = store, digest
    targets = {("user", k) for k in users} | {(places[k], k) for k in hashes}
    files, personal = {}, {}
    if hashes and "mcp" in only and scope != "user":
        require("project:" + project_store in places.values())
    current = {"user": config.get(native._root_key(), {})}
    if "project:local" in places.values() or released.get("project:local"):
        key, local, error = native.local_section(config, layout.root)
        require(not error and key == str(layout.root))
        if released.get("project:local"):
            require(native._root_key() in config.get("projects", {}).get(key, {}))
        current["project:local"] = local
    if "project:file" in places.values() or released.get("project:file"):
        file = guard.capture(native._project_file(layout.root))
        files["project"] = file
        current["project:file"] = file.object().get(native._root_key())
    for store, key in vacated:
        require(isinstance(current[store], dict) and key not in current[store])
    owned, project_hashes, stores = {}, {}, {}
    for place, server in sorted(targets):
        require(server in entries and isinstance(current[place], dict))
        require(core.declared_scope(layout, "mcp", server) == ("user" if place == "user" else "project"))
        raw, expected = current[place].get(server), entries[server]
        require(isinstance(raw, dict))
        managed = managed_entries.get((place, server))
        if managed:
            require(evidence.Installation(prior).owns_mcp(place, server, raw, managed))
            key = f"mcp:{place}:{server}"
            proof[key] = prior["installation"][key]
            project_hashes[server], stores[server] = managed, place
            continue
        update = state.get("project_updates", {}).get(pid, {}).get(server)
        if update is not None:
            require(isinstance(update, dict) and place != "user" and update.get("store") == place
                    and _matches_snapshot(raw, update.get("entry"), place))
            personal[server] = place
            observations["mcp:" + server] = guard.digest(raw)
            continue
        action, _, _ = native.classify_mcp(expected, raw, reset=place == "project:file")
        require(action in ("keep", "keep-override"))
        previous = users.get(server) if place == "user" else hashes[server]
        require(external or previous in (guard.digest(raw), guard.digest(expected)))
        # The generated launcher is independent of command expansion. Even its env path
        # cannot identify one project when two possible roots have the same package slug.
        if _launcher(expected, layout, record, baseline, server) and _unique_root(layout, name):
            require(has_carrier)
            anchored = True
        personal[server] = place
        observations["mcp:" + server] = guard.digest(raw)

    if external:
        require(anchored)
    if scope == "project" and has_carrier:
        # A launcher depends on a verified package. Use the same project-only view,
        # without granting the project operation authority to publish the carrier.
        require(not verify_legacy and anchored)
        selected = project_update(native, layout, home, state, built, config, project_store, only,
                                  scope, replace_mcp, replace_skills, installation, prior, carrier=baseline)
        require(selected)
        return selected
    if scope == "user":
        require(not hashes and not any(v != "user" for v in locations.values()))
    # A full export may be upgraded on a partial selection. The unselected targets were
    # verified against the installed export above and are preserved by the scope merger.
    if not has_carrier:
        require("mcp" in only or not targets)
        require("skills" in only or not (skills or locations))
    projected = {"schema_version": 1, "package": name, "project_id": pid, "installation": proof,
                 "skills": sorted(skills - copies.keys()), "mcps": owned, "declared_mcps": sorted(users)}
    if len({v for v in native._state_scopes(state, "mcps").values() if v in evidence.PROJECT_STORES}) > 1:
        projected["mixed_stores"] = True
    if state.get("scopes"):
        projected["scopes"] = {"skills": {k: v for k, v in locations.items() if k not in copies},
                               "mcps": stores, "project_hashes": project_hashes}
    others = {key: value for key, value in receipts.items() if key != pid}
    if others:
        projected["project_receipts"] = others
    if copies:
        projected["unverified_skills"] = copies
    if observations:
        projected["observations"] = observations
    if personal:
        projected["unverified_mcps"] = personal
    return Upgrade(projected, "external" if external else "verified" if anchored else "review",
                   targets, files)


def update_observations(state, root):
    """A global ownership error should not hide an earlier store-specific update from doctor."""
    try:
        receipt = evidence.project_receipt(state, core.project_id(root))
    except guard.Changed:
        return {}
    if receipt:
        result = dict(receipt)
        places = dict(receipt.get("unverified_mcps", {}))
        observed = dict(receipt.get("observations", {}))
        for (place, key), digest in evidence.project_entries(receipt).items():
            places[key], observed["mcp:" + key] = place, digest
        return result | {"unverified_mcps": places, "observations": observed}
    updates = state.get("project_updates")
    if not isinstance(updates, dict):
        return {}
    local = updates.get(core.project_id(root))
    if not isinstance(local, dict):
        return {}
    places = {name: item["store"] for name, item in local.items()
              if isinstance(item, dict) and item.get("store") in ("project:file", "project:local")}
    return {"unverified_mcps": places, "observations": {"mcp:" + k: local[k].get("entry") for k in places}}


def pending(state, layout, config, inputs, installation, built, entries, skills):
    """Observe unresolved targets in their original stores, even outside this sync's selection."""
    import agent_pack_native_package as native

    findings = []
    observations = state.get("observations", {})

    def report(kind, name, place, reason, observed):
        prior = observations.get(kind + ":" + name)
        findings.append({"kind": kind, "name": name, "store": place, "reason": reason,
                         "target": "unknown" if prior is None else "unchanged" if prior == observed else "changed"})

    for server, place in sorted(state.get("unverified_mcps", {}).items()):
        try:
            if place == "project:file":
                if "project" not in inputs:
                    inputs["project"] = guard.capture(native._project_file(layout.root))
                project = inputs["project"]
                servers = project.object().get(native._root_key(), {}) if project.raw else {}
            elif place == "project:local":
                _, servers, error = native.local_section(config, layout.root)
                require(not error)
            else:
                servers = config.get(native._root_key(), {})
            require(isinstance(servers, dict))
        except (OSError, ValueError, RuntimeError):
            report("mcp", server, place, "unreadable", None)
            continue
        raw = servers.get(server)
        if server not in servers:
            if server in entries:
                report("mcp", server, place, "missing", None)
            continue
        if server not in entries:
            reason = "retire"
        elif (core.declared_scope(layout, "mcp", server) == "user") != (place == "user"):
            reason = "scope-changed"
        elif native.classify_mcp(entries[server], raw, reset=place == "project:file")[0].startswith("keep"):
            continue
        else:
            reason = "update"
        report("mcp", server, place, reason, guard.digest(raw))
    for skill, place in sorted(state.get("unverified_skills", {}).items()):
        user = place == "user"
        path = (inputs["config"].path.parent if user else layout.root) / ".claude/skills" / skill
        token = installation.capture(path)
        if not token:
            if skill in skills:
                report("skill", skill, place, "missing", None)
            continue
        if skill not in skills:
            reason = "retire"
        elif (core.declared_scope(layout, "skill", skill) == "user") != user:
            reason = "scope-changed"
        elif place in ("user", "project:link"):
            original = observations.get("skill:" + skill)
            if path.is_symlink() and evidence.tree_proof(path, token) == original:
                continue
            if original is None and not user and path.is_symlink() and any(
                    s.name == skill and os.readlink(path) == os.path.relpath(s.path, path.parent)
                    for s in core.inventory_project(layout.root).skills):
                continue
            reason = "update"
        elif token.content == guard.tree(built / "skills" / skill).content:
            continue
        else:
            reason = "update"
        report("skill", skill, place, reason, evidence.tree_proof(path, token))
    return findings


def remaining(state, operations):
    """Only a write to the original entry can resolve an observation."""
    servers = dict(state.get("unverified_mcps", {}))
    copies = dict(state.get("unverified_skills", {}))
    observed = dict(state.get("observations", {}))
    for item in operations:
        action, name = item["action"], item["name"]
        if action in ("conflict-mcp", "conflict-project-mcp", "add-mcp", "add-project-mcp"):
            place = ("user" if "project" not in action else
                     "project:local" if item["store"] == scoping.LOCAL_MCP else "project:file")
            if servers.get(name) == place:
                del servers[name]
                observed.pop("mcp:" + name, None)
        if action in ("conflict-project-skill", "copy-project-skill", "link-project-skill",
                      "conflict-skill", "link-skill") and (copies.get(name) == "user") == ("project" not in action):
            copies.pop(name, None)
            observed.pop("skill:" + name, None)
    return {k: v for k, v in (("unverified_mcps", servers), ("unverified_skills", copies),
                              ("observations", observed)) if v}


def _matches_snapshot(raw, previous, place):
    if not isinstance(raw, dict):
        return False
    if guard.digest(raw) == previous:
        return True
    # A secret added locally after sync may be absent from the original hash.
    return place != "project:file" and evidence.definition(raw) == previous


def project_update(native, layout, home, state, built, config, store, only, scope,
                   replace_mcp, replace_skills, installation, prior, carrier=None):
    """Project only. Read a legacy snapshot as an observation, never as a write receipt."""
    pid, name = core.project_id(layout.root), state["package"]
    place = "project:" + store
    places = native._state_scopes(state, "mcps")
    hashes = native._project_hashes(state)
    locations = {k: v for k, v in native._state_scopes(state, "skills").items() if v != "user"}
    if not prior and scope == "all" and not (replace_mcp or replace_skills):
        return None
    if not (locations and "skills" in only or hashes and "mcp" in only):
        return None
    require(set(hashes) == {k for k, v in places.items() if v != "user"})
    require(all(places[k] in evidence.PROJECT_STORES for k in hashes))
    require(all(v in ("project:copy", "project:link") for v in locations.values()))
    require(not hashes.keys() & state["mcps"].keys())
    updates = state.get("project_updates", {}).get(pid, {})
    observed = {"mcp:" + k: v for k, v in hashes.items()}
    for key, item in updates.items():
        require(isinstance(item, dict) and item.get("store") == places[key])
        observed["mcp:" + key] = item.get("entry")
    projected = prior or {
        "schema_version": 1, "project_id": pid, "package": name,
        "skills": [], "mcps": {}, "installation": {}, "observations": observed,
        "unverified_mcps": {k: places[k] for k in hashes}, "unverified_skills": locations,
    }
    claims = evidence.project_entries(projected)
    locations = native._state_scopes(projected, "skills") | projected.get("unverified_skills", {})
    files, targets = {}, set()
    independent = False
    if "mcp" in only:
        unresolved = projected.get("unverified_mcps", {})
        selected = {k for k, value in unresolved.items() if value == place}
        selected.update(k for location, k in claims if location == place)
        proposed = native._render_package_mcps(built, home, name)
        wanted = {k for k in proposed if core.declared_scope(layout, "mcp", k) == "project"}
        known = set(unresolved) | {k for _, k in claims}
        if not wanted <= known or (known and not selected):
            return None
        if selected:
            if store == "file":
                file = guard.capture(native._project_file(layout.root))
                files["project"] = file
                current = file.object().get(native._root_key(), {})
            else:
                key, current, error = native.local_section(config, layout.root)
                require(not error and key == str(layout.root))
                # Inspect keys only. Never visit another project to infer ownership.
                for key, section in config.get("projects", {}).items():
                    if key == str(layout.root) or not isinstance(section, dict):
                        continue
                    other = section.get(native._root_key(), {})
                    if isinstance(other, dict) and selected.intersection(unresolved, other):
                        require(core._package_name(Path(key)) != name)
            require(isinstance(current, dict))
            for key in selected:
                raw = current.get(key)
                if key in proposed and key not in wanted:
                    return None
                record = native.record_path(home, name)
                if key in wanted and native._references(proposed[key], record):
                    if not carrier:
                        return None
                    require(_launcher(proposed[key], layout, record, carrier, key))
                if (place, key) in claims:
                    require(evidence.Installation(prior).owns_mcp(place, key, raw, claims[place, key]))
                elif key in wanted:
                    require(_matches_snapshot(raw, projected.get("observations", {}).get("mcp:" + key), place))
                targets.add((place, key))
                independent |= (key not in wanted or native.classify_mcp(
                    proposed[key], raw, reset=store == "file")[0] == "differ")
    if "skills" in only:
        wanted = {s.name for s in core.inventory_project(layout.root).skills
                  if core.declared_scope(layout, "skill", s.name) == "project"}
        if not wanted <= locations.keys():
            return None
        for key in sorted(wanted):
            path = layout.root / ".claude/skills" / key
            token = installation.capture(path)
            require(token)
            if key in native._state_scopes(projected, "skills"):
                require(evidence.Installation(projected).owned("project:" + key, path))
            else:
                require(path.is_symlink() if locations[key] == "project:link" else
                        path.is_dir() and not path.is_symlink())
                projected.setdefault("observations", {}).setdefault("skill:" + key, evidence.tree_proof(path, token))
            independent |= replace_skills
    if not independent and not prior and not updates and scope != "project":
        return None
    return Upgrade(projected, "project-update", targets, files)
