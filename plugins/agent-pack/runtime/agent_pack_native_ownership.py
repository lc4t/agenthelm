"""Private native sync evidence. Names locate entries, they do not grant ownership."""
from __future__ import annotations

import os
import re
from pathlib import Path

import agent_pack_config as core
import agent_pack_guard as guard
import agent_pack_sync_scope as scoping


INTERFACE_REQUIRES = (("agent-pack.native-state", "read", 2, 2),
                      ("agent-pack.native-state", "write", 2, 2))


def project_record(base, root):
    return base.with_suffix("." + core.project_id(root) + ".json")


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"p-[0-9a-f]{32}", value))


PROJECT_STORES = ("project:file", "project:local")


def project_entries(state):
    """Index only actual claims, never declarations, observations or stale installation keys."""
    scopes = state.get("scopes", {})
    places = scopes.get("mcps", {})
    hashes = scopes.get("project_hashes", {})
    if "project_entries" not in scopes:
        return {(store, key): hashes[key] for key, store in places.items()
                if store in PROJECT_STORES and key in hashes}
    groups = scopes["project_entries"]
    if (not isinstance(groups, dict) or any(store not in PROJECT_STORES or not isinstance(entries, dict)
                                           for store, entries in groups.items())):
        raise guard.Changed("invalid-state")
    result = {(store, key): value for store, entries in groups.items() for key, value in entries.items()}
    if (any(not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
            for value in result.values()) or project_fields(state.get("mcps", {}), result) != {
                "mcps": places, "project_hashes": hashes, "project_entries": groups}):
        raise guard.Changed("invalid-state")
    return result


def project_fields(users, entries):
    """Publish a deterministic single-store view for old readers, plus every actual store."""
    places = dict.fromkeys(users, "user")
    hashes, groups = {}, {}
    for (place, name), digest in sorted(entries.items()):
        groups.setdefault(place, {})[name] = digest
        places[name], hashes[name] = place, digest
    return {"mcps": places, "project_hashes": hashes, "project_entries": groups}


def project_receipt(state, pid):
    """An independent project's writes grant no authority over the surrounding carrier."""
    receipts = state.get("project_receipts", {})
    if not isinstance(receipts, dict):
        raise guard.Changed("invalid-state")
    if pid not in receipts:
        return {}
    item = receipts[pid]
    if (not isinstance(item, dict) or item.get("project_id") != pid or not valid_id(pid)
            or not state.get("package") or item.get("package") != state["package"] or item.get("schema_version") != 1
            or item.get("mcps") != {} or item.get("skills") != [] or "project_receipts" in item
            or not isinstance(item.get("installation"), dict)
            or not all(key.startswith(("project:", "mcp:project:")) for key in item["installation"])
            or state_problem(None, item, state["package"], None)):
        raise guard.Changed("invalid-state")
    scopes = item.get("scopes", {})
    if (any(place not in PROJECT_STORES for group in (scopes.get("mcps", {}), item.get("unverified_mcps", {}))
            for place in group.values())
            or any(place not in ("project:link", "project:copy")
                   for group in (scopes.get("skills", {}), item.get("unverified_skills", {}))
                   for place in group.values())):
        raise guard.Changed("invalid-state")
    for (store, name), digest in project_entries(item).items():
        proof = item["installation"].get(f"mcp:{store}:{name}")
        if not isinstance(proof, dict) or proof.get("entry") != digest:
            raise guard.Changed("invalid-state")
    if "legacy_basis" in item and not state.get("project_id") and item["legacy_basis"] != legacy_basis(state, item):
        raise guard.Changed("legacy-state-changed")
    released = item.get("released", {})
    if (not isinstance(released, dict) or ("released" in item and "legacy_basis" not in item)
            or any(location not in (*PROJECT_STORES, "skills") or not isinstance(entries, dict)
                   or any(not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
                          for value in entries.values()) for location, entries in released.items())):
        raise guard.Changed("invalid-state")
    return item


def legacy_basis(state, item):
    """Detect split revisions of the old export and this project's transition evidence."""
    return guard.digest([{k: v for k, v in state.items() if k != "project_receipts"},
                         {k: v for k, v in item.items() if k != "legacy_basis"}])


def with_project_receipt(original, item):
    """Preserve the original export. Only a managed transition can discharge a historical target."""
    pid = item["project_id"]
    prior = project_receipt(original, pid)
    if not original.get("project_id"):
        released = {k: dict(v) for k, v in prior.get("released", {}).items()}

        def targets(receipt):
            entries = project_entries(receipt)
            for skill in receipt.get("scopes", {}).get("skills", {}):
                proof = receipt["installation"].get("project:" + skill)
                if proof:
                    entries["skills", skill] = guard.digest(proof)
            return entries

        before, after = targets(prior), targets(item)
        for location, name in before.keys() - after.keys():
            released.setdefault(location, {})[name] = before[location, name]
        for location, name in after:
            released.get(location, {}).pop(name, None)
        item.pop("released", None)
        if any(released.values()):
            item["released"] = {k: v for k, v in released.items() if v}
        item["legacy_basis"] = legacy_basis(original, item)
    return original | {"project_receipts": original.get("project_receipts", {}) | {pid: item}}


def validate_receipt(state, root):
    """Resolve exactly one authority using the same rules before writing and after reading."""
    pid = core.project_id(root)
    problem = state_problem(None, state, core._package_name(root), None)
    if problem not in (None, "legacy-state") or (not problem and not valid_id(state.get("project_id"))):
        raise guard.Changed("invalid-state")
    for key in state.get("project_receipts", {}):
        project_receipt(state, key)
    if state.get("project_id") == pid:
        return state
    scoped = project_receipt(state, pid)
    if not scoped:
        raise guard.Changed("project-mismatch")
    return scoped


def publish(tx, state, root, *, writer=None):
    core.require_native_interfaces(__file__)
    expected = validate_receipt(state, root)
    tx.json("state", state, writer=writer)
    # Transaction.json captured and checked the bytes, permissions and identity after rename.
    actual = validate_receipt(tx.current["state"].object(), root)
    if actual != expected:
        raise guard.Changed("receipt-mismatch")
    tx.check()
    return actual


def competes(state, path, pid, place, name):
    """A local section and a project file have separate namespaces. User entries share one."""
    if (place, name) in project_entries(project_receipt(state, pid)):
        return True
    scopes = state.get("scopes", {})
    if not isinstance(scopes, dict):
        return True
    users = state.get("mcps", {})
    places, hashes = scopes.get("mcps", {}), scopes.get("project_hashes", {})
    if not all(isinstance(group, dict) for group in (users, places, hashes)):
        return True
    if not any(name in group for group in (users, places, hashes)):
        return False
    other = state.get("project_id")
    if (not valid_id(other) or state.get("schema_version") != 1
            or path.stem not in (state.get("package"), f"{state.get('package')}.{other}")):
        return True
    location = places.get(name, "user")
    if location == "user":
        if name not in users or name in hashes:
            return True
    elif location not in ("project:local", "project:file") or name not in hashes:
        return True
    if place == "user":
        return name in users
    return other == pid and (place, name) in project_entries(state)


def separate_legacy_project(state, path, pid, name):
    """An independent slug may still have an unbound 6.17 project-only entry of this name."""
    scopes = state.get("scopes", {})
    if (not isinstance(scopes, dict) or state.get("schema_version") != 1 or state.get("package") != path.stem
            or "project_id" in state or "installation" in state or not state.get("updated_at")
            or not isinstance(state.get("mcps"), dict) or name in state["mcps"]
            or not isinstance(state.get("project_updates", {}), dict) or pid in state.get("project_updates", {})
            or project_receipt(state, pid)):
        return False
    places, hashes = scopes.get("mcps"), scopes.get("project_hashes")
    return (isinstance(places, dict) and isinstance(hashes, dict)
            and places.get(name) in ("project:local", "project:file")
            and isinstance(hashes.get(name), str) and bool(re.fullmatch(r"[0-9a-f]{64}", hashes[name])))


def state_problem(owner, state, name, root):
    if owner is not None and owner.raw is None:
        return None
    if state.get("schema_version") != 1 or state.get("package") != name:
        return "invalid-state"
    if root is not None and state.get("project_id") and state["project_id"] != core.project_id(root):
        return "project-mismatch"
    scopes = state.get("scopes", {})
    if (not isinstance(state.get("skills", []), list) or not isinstance(state.get("mcps", {}), dict)
            or not isinstance(state.get("installation", {}), dict) or not isinstance(scopes, dict)
            or not isinstance(state.get("unverified_mcps", {}), dict)
            or not isinstance(state.get("unverified_skills", {}), dict)
            or not isinstance(state.get("observations", {}), dict)
            or not isinstance(state.get("project_receipts", {}), dict)
            or state.get("project_id") in state.get("project_receipts", {})
            or any(place not in ("user", "project:local", "project:file")
                   for place in state.get("unverified_mcps", {}).values())
            or any(place not in ("project:copy", "project:link", "user") for place in state.get("unverified_skills", {}).values())
            or not all(isinstance(scopes.get(key, {}), dict) for key in ("skills", "mcps", "project_hashes"))):
        return "invalid-state"
    try:
        project_entries(state)
    except guard.Changed:
        return "invalid-state"
    for skill in [*state.get("skills", []), *scopes.get("skills", {}), *state.get("unverified_skills", {})]:
        if not isinstance(skill, str) or Path(skill).name != skill or skill in ("", ".", ".."):
            return "invalid-state"
    return None if state.get("project_id") else "legacy-state"


def references_carrier(home, package, record, config, references):
    """Include dangling links, even if the corresponding declaration disappeared."""
    for base in (package, record):
        if references(config, base):
            return True
    folder = home / ".claude/skills"
    if folder.is_dir():
        for path in folder.iterdir():
            if path.is_symlink():
                target = path.parent / os.readlink(path)
                for base in (package, record):
                    if Path(os.path.abspath(target)).is_relative_to(base) or target.resolve().is_relative_to(base):
                        return True
    return False


def definition(entry):
    """Keep non-credential settings (including non-secret env and headers) in the update guard."""
    data = dict(entry)
    for key in ("env", "headers"):
        if isinstance(data.get(key), dict):
            values = {k: v for k, v in data.pop(key).items() if not core.SECRET_NAME_RE.search(k)}
            if values:
                data[key] = values
    return guard.digest(data)


def tree_proof(path, tree):
    # Includes the literal symlink target, without following it into mutable project sources.
    return {"content": tree.content, "identity": guard.digest([path, tree.objects])}


class Installation:
    """Track planned inputs separately from the evidence written for newly installed entries."""

    def __init__(self, state):
        self.before = state.get("installation", {})
        self.observed = state.get("unverified_mcps", {})
        self.after = dict(self.before)
        self.paths = {}
        self.claims = None

    def capture(self, path):
        if path not in self.paths:
            try:
                self.paths[path] = guard.tree(path)
            except (OSError, ValueError, RuntimeError) as exc:
                raise core.AgentPackError(f"Cannot verify native installation: {path}") from exc
        return self.paths[path]

    def owned(self, key, path):
        token = self.capture(path)
        return token is not None and self.before.get(key) == tree_proof(path, token)

    def record(self, key, path, created):
        if path in created:
            self.after[key] = tree_proof(path, created[path])

    def owns_mcp(self, place, name, raw, previous, *, exact=False):
        if not previous or not isinstance(raw, dict):
            return False
        proof = self.before.get(f"mcp:{place}:{name}")
        if not isinstance(proof, dict) or proof.get("entry") != previous:
            return False
        if guard.digest(raw) == previous:
            return True
        # Local credentials may be carried through updates, never silently discarded on retirement.
        return not exact and place != "project:file" and proof.get("definition") == definition(raw)

    def record_mcp(self, place, name, entry):
        self.after[f"mcp:{place}:{name}"] = {"entry": guard.digest(entry), "definition": definition(entry)}

    def check(self, path):
        if path in self.paths and guard.tree(path) != self.paths[path]:
            raise guard.Changed("installation-changed")

    def bind_claims(self, owner, operations, root, upgrade=None, *, recorded=()):
        """Hold competing records and their absence through the final write."""
        targets = set(recorded)
        if upgrade:
            targets.update(upgrade.targets)
        for item in operations:
            action = item["action"]
            if action.endswith("-mcp") and action.startswith(("update-", "conflict-", "remove-", "add-")):
                place = "user"
                if action.endswith("-project-mcp"):
                    place = "project:local" if item["store"] == scoping.LOCAL_MCP else "project:file"
                targets.add((place, item["name"]))
        inherited = set(upgrade.state["skills"]) if upgrade else set()
        changes = {item["name"]: item for item in operations
                   if item["action"] in ("link-skill", "relink-skill", "conflict-skill", "remove-skill")}
        links = inherited | changes.keys()
        live_links = set()
        if not targets and not links:
            return
        self.claims = {}
        pid = core.project_id(root)
        for path in owner.path.parent.glob("*.json"):
            if path == owner.path:
                continue
            claim = guard.capture(path)
            state = claim.object()
            if links and not isinstance(state.get("skills", []), list):
                raise guard.Changed("competing-skill")
            for skill in links:
                if skill not in state.get("skills", []):
                    continue
                # A previous package may still list a link that an explicit replacement
                # already displaced. Never extend that receipt to the new link.
                proofs = state.get("installation")
                proof = proofs.get("user:" + skill) if isinstance(proofs, dict) else None
                if (skill in inherited or not valid_id(state.get("project_id")) or state["project_id"] == pid
                        or state_problem(claim, state, path.stem, None)
                        or not isinstance(proof, dict) or set(proof) != {"content", "identity"}
                        or any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v) for v in proof.values())):
                    raise guard.Changed("competing-skill")
                item = changes[skill]
                link = Path(item.get("to") or item["from"])
                token = self.capture(link)
                if token and proof == tree_proof(link, token):
                    # Only an explicitly approved conflict can replace this exact link.
                    # Neither automatic retirement nor a second active owner is valid.
                    if item["action"] != "conflict-skill" or not link.is_symlink() or skill in live_links:
                        raise guard.Changed("competing-skill")
                    live_links.add(skill)
            for place, name in targets:
                if not competes(state, path, pid, place, name):
                    continue
                # Keep the same boundary before and after identity review. Observations
                # still require replacement approval. Removal separately requires exact proof.
                if (place in PROJECT_STORES and (upgrade and (place, name) in upgrade.targets
                        or f"mcp:{place}:{name}" in self.before or self.observed.get(name) == place)
                        and separate_legacy_project(state, path, pid, name)):
                    continue
                raise guard.Changed("competing-claim")
            self.claims[path] = claim

    def check_claims(self, owner):
        if self.claims is not None:
            paths = set(owner.path.parent.glob("*.json")) - {owner.path}
            if paths != self.claims.keys():
                raise guard.Changed("claims-changed")
            for claim in self.claims.values():
                claim.check()


def review_digest(plan, home, recovery, project_store, *options):
    """Stable across processes and locales. Hash private inputs without emitting their values."""
    installation = plan["installation"]
    return guard.digest({
        "management_contract": 1, "client": plan["client"], "home": home, "project": core.project_id(plan["layout"].root),
        "package": plan["name"], "scope": plan["scope"], "store": project_store,
        "only": plan["only"], "retire_only": plan["retire_only"], "options": options,
        "recovery": (recovery or home / ".agent-pack/recovery").expanduser().resolve(),
        "operations": plan["operations"], "pending": plan["pending"], "built": guard.tree(plan["tree"]).content,
        "inputs": {label: value.token for label, value in plan["inputs"].items()},
        "targets": sorted(installation.paths.items()),
        "upgrade": (plan["upgrade"].mode, plan["upgrade"].state) if plan["upgrade"] else None,
        "claims": sorted(claim.token for claim in (installation.claims or {}).values()),
    })
