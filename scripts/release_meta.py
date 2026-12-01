#!/usr/bin/env python3
"""Generate and verify the release metadata derived from each plugin.json.

Each plugin's own ``plugin.json`` is the only hand-written version, and each
content pack declared in ``content.json`` carries its own version. Everything a
client reads to decide "is there something newer" is derived from them:

* ``.claude-plugin/marketplace.json`` - read by Claude Code, Codex and Cursor.
  Claude Code decides updates from the entry ``version`` alone, so the entry
  must be generated.
* ``latest.json`` - the cloud version source consumed by ``check``/``update``.
* the ``files`` digests in every ``content.json``.

Usage::

    python3 scripts/release_meta.py                 # verify; exit 1 on drift
    python3 scripts/release_meta.py --write         # regenerate the derived files
    python3 scripts/release_meta.py --since v6.4.0  # legacy release gate
    python3 scripts/release_meta.py check-changes --base origin/dev
    python3 scripts/release_meta.py release plan --explain
    python3 scripts/release_meta.py release --candidate --apply
    python3 scripts/release_meta.py check-release --since v6.8.0

``--since`` fails when a plugin or a content pack changed without a version
bump, when a bumped plugin has no matching ``release/migrations.json`` entry,
and when that entry does not tell users what the release means for them (the
declaration below) or ``CHANGELOG.md`` does not mention the new version. ``latest.json`` carries no commit or tarball digest: those exist only
once a tag is cut, so the release step adds them.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_workflow  # noqa: E402
MARKETPLACE_NAME = "agenthelm"
MARKETPLACE_FILE = ".claude-plugin/marketplace.json"
LATEST_FILE = "latest.json"
MIGRATIONS_FILE = "release/migrations.json"
CONTENT_FILE = "content.json"
CLI_PACKAGE = "packages/cli/package.json"
CATEGORY = "Developer Tools"
POLICY = {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
OWNER = {"name": "lc4t"}
DESCRIPTION = "Cross-agent project management plugins: project contract, lifecycle, extension capabilities and behavior rules."
# Installing agents-init alone must bring its companions (Claude Code installs
# marketplace-entry dependencies; other clients ignore the field).
# English catalogs the runtime loads; they must exist in every checkout that is released (#24).
LOCALE_CATALOGS = (
    "plugins/agent-pack/runtime/locale/en.json",
    "plugins/opinion-manager/runtime/locale/en.json",
    "plugins/project-orchestrator/runtime/locale/en.json",
    "plugins/agents-init/skills/agents-init/scripts/locale/en.json",
)
DEPENDENCIES = {"agents-init": ["project-orchestrator", "agent-pack", "opinion-manager"]}
BARE_PLUGIN_ROOT = re.compile(r"\$\{PLUGIN_ROOT\}")
CHANGE_KINDS = {"code", "content", "both"}
VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Every release entry from here on declares what it means for projects that already use the tool.
DECLARATION = 2
DEFAULT_FOR_EXISTING = {"off", "advisory", "on"}
TEMPLATE_CLASSES = {"cosmetic", "semantic"}
SESSIONS = {"current", "new"}
CHANGELOG_FILE = "CHANGELOG.md"
# Changing what a project is expected to contain must be declared in the entry's "touches".
EXPECTATION_FILES = ("skills/agents-init/skeleton.json", "skills/agents-init/project.schema.json")
# Files that ship in a plugin directory but never reach users' behaviour.
UNSHIPPED_PARTS = {"tests", "__pycache__"}
IGNORED_NAMES = {".DS_Store"}
# agents-init keeps its tests next to the scripts (scripts/test_*.py), outside any tests/ directory.
UNSHIPPED_FILE_PATTERN = "test_*.py"


def is_unshipped(parts: tuple[str, ...]) -> bool:
    """True for a relative path (as parts) that never reaches users: tests, caches, test_*.py files."""
    return bool(UNSHIPPED_PARTS & set(parts)) or fnmatch.fnmatchcase(parts[-1], UNSHIPPED_FILE_PATTERN)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(data) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def plugin_roots() -> list[Path]:
    return sorted(path.parent for path in (ROOT / "plugins").glob("*/plugin.json"))


def source_of(root: Path) -> str:
    return "./" + root.relative_to(ROOT).as_posix()


def load_plugins() -> list[dict]:
    plugins = []
    for root in plugin_roots():
        content_path = root / CONTENT_FILE
        plugins.append({
            "root": root,
            "manifest": read_json(root / "plugin.json"),
            "source": source_of(root),
            "content": read_json(content_path) if content_path.is_file() else None,
        })
    return plugins


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pack_files(root: Path, sources: list[str]) -> dict[str, str]:
    files: dict[str, str] = {}
    for source in sources:
        target = root / source
        candidates = [target] if target.is_file() else sorted(target.rglob("*"))
        for path in candidates:
            if not path.is_file() or path.name in IGNORED_NAMES or path.suffix == ".pyc":
                continue
            if is_unshipped(path.relative_to(root).parts):
                continue
            files[path.relative_to(root).as_posix()] = sha256_file(path)
    return dict(sorted(files.items()))


def refreshed_content(item: dict) -> dict | None:
    """The plugin's content.json with every pack's file digests recomputed."""
    content = item["content"]
    if content is None:
        return None
    packs = [{**pack, "files": pack_files(item["root"], pack["sources"])} for pack in content["packs"]]
    return {**content, "packs": packs}


def build_marketplace(plugins: list[dict]) -> dict:
    entries = []
    for item in plugins:
        manifest = item["manifest"]
        entries.append({
            "name": manifest["name"],
            "source": item["source"],
            "description": manifest["description"],
            "version": manifest["version"],
            "author": manifest["author"],
            "repository": manifest["repository"],
            "license": manifest.get("license"),
            "keywords": manifest.get("keywords", []),
            "category": CATEGORY,
            "policy": POLICY,
            **({"dependencies": DEPENDENCIES[manifest["name"]]} if manifest["name"] in DEPENDENCIES else {}),
        })
    return {
        "name": MARKETPLACE_NAME,
        "owner": OWNER,
        "metadata": {"description": DESCRIPTION},
        "plugins": entries,
    }


def read_migrations() -> list[dict]:
    generated = release_workflow.history_migrations(types.SimpleNamespace(**globals()))
    if generated is not None:
        return generated
    path = ROOT / MIGRATIONS_FILE
    return read_json(path) if path.is_file() else []


def windowed_latest_migrations() -> tuple[list[dict], dict | None]:
    """The migrations latest.json carries: the full history outside, full text only inside the window (release_workflow)."""
    return release_workflow.windowed_migrations(types.SimpleNamespace(**globals()), read_migrations())


def build_latest(plugins: list[dict]) -> dict:
    index = read_json(ROOT / "index.json")
    entries = {}
    for item in plugins:
        entry = {"version": item["manifest"]["version"], "source": item["source"]}
        if item["content"] is not None:
            entry["content"] = {
                pack["id"]: {"version": pack["version"], "kind": pack["kind"]}
                for pack in item["content"]["packs"]
            }
        entries[item["manifest"]["name"]] = entry
    migrations, window = windowed_latest_migrations()
    return {
        "schema": 1,
        "marketplace": MARKETPLACE_NAME,
        "repository": plugins[0]["manifest"]["repository"],
        "released_at": index["site"]["updated_at"],
        "plugins": entries,
        "migrations": migrations,
        **({"migrations_window": window} if window else {}),
    }


def migration_problems(plugins: list[dict]) -> list[str]:
    names = {item["manifest"]["name"] for item in plugins}
    # Removed plugins keep published migration history; unknown new entries still fail.
    for path in (ROOT / "release/history").glob("**/migrations.json"):
        names.update(entry.get("plugin") for entry in read_json(path))
    problems = []
    for position, entry in enumerate(read_migrations()):
        label = f"{MIGRATIONS_FILE}[{position}]"
        if entry.get("plugin") not in names:
            problems.append(f"{label}: unknown plugin {entry.get('plugin')!r}")
        for key in ("from", "to"):
            if not VERSION_RE.fullmatch(str(entry.get(key, ""))):
                problems.append(f"{label}: {key} must be MAJOR.MINOR.PATCH")
        if entry.get("change_kind") not in CHANGE_KINDS:
            problems.append(f"{label}: change_kind must be one of {sorted(CHANGE_KINDS)}")
        if not isinstance(entry.get("breaking"), bool):
            problems.append(f"{label}: breaking must be true or false")
        if not DATE_RE.fullmatch(str(entry.get("date", ""))):
            problems.append(f"{label}: date must be YYYY-MM-DD")
        if not str(entry.get("summary", "")).strip():
            problems.append(f"{label}: summary is required")
        if entry.get("declaration") == DECLARATION:
            problems += declaration_problems(label, entry)
    return problems


def declaration_problems(label: str, entry: dict) -> list[str]:
    """What a release means for existing projects: who must do what, what it touches, what the default is."""
    problems = []
    actions = entry.get("actions")
    if not isinstance(actions, list) or not all(isinstance(item, str) and item.strip() for item in actions):
        problems.append(f"{label}: actions must be a list of non-empty strings")
        actions = []
    if entry.get("breaking") is True and not actions:
        problems.append(f"{label}: a breaking release must list what to do in actions")
    required = entry.get("user_action_required")
    if not isinstance(required, list):
        problems.append(f"{label}: user_action_required must be a list (empty when installing needs nothing from the user)")
        required = []
    for position, item in enumerate(required):
        if not isinstance(item, dict) or not str(item.get("what", "")).strip():
            problems.append(f"{label}: user_action_required[{position}] needs a non-empty 'what'")
        elif item.get("session", "current") not in SESSIONS:
            problems.append(f"{label}: user_action_required[{position}].session must be one of {sorted(SESSIONS)}")
    touches = entry.get("touches")
    if not isinstance(touches, list) or not all(isinstance(item, str) and item.strip() for item in touches):
        problems.append(f"{label}: touches must be a list of paths or Profile fields in the user's project")
    if entry.get("default_for_existing") not in DEFAULT_FOR_EXISTING:
        problems.append(f"{label}: default_for_existing must be one of {sorted(DEFAULT_FOR_EXISTING)}")
    changes = entry.get("template_changes")
    if not isinstance(changes, list):
        problems.append(f"{label}: template_changes must be a list (empty when no template changed)")
        changes = []
    for position, item in enumerate(changes):
        if not isinstance(item, dict) or not str(item.get("path", "")).strip() or item.get("class") not in TEMPLATE_CLASSES:
            problems.append(f"{label}: template_changes[{position}] needs 'path' and a 'class' of {sorted(TEMPLATE_CLASSES)}")
    if changes and not entry.get("touches"):
        problems.append(f"{label}: template_changes lists files, so touches must name the paths or Profile fields they affect")
    semantic = any(isinstance(item, dict) and item.get("class") == "semantic" for item in changes)
    if semantic and entry.get("default_for_existing") != "off" and not required:
        problems.append(f"{label}: a semantic template change that applies to existing projects needs user_action_required")
    return problems


def consistency_problems(plugins: list[dict], check_latest: bool = True) -> list[str]:
    """Drift between hand-written files that must agree with plugin.json."""
    problems: list[str] = []
    index = read_json(ROOT / "index.json")
    indexed = {item["id"]: item["version"] for item in index["skills"]}
    for item in plugins:
        name, version = item["manifest"]["name"], item["manifest"]["version"]
        root = item["root"]
        adapter = root / ".codex-plugin/plugin.json"
        if adapter.is_file() and read_json(adapter).get("version") != version:
            problems.append(f"{name}: .codex-plugin/plugin.json version differs from plugin.json")
        if indexed.get(name) != version:
            problems.append(f"{name}: index.json version differs from plugin.json")
        for skill in root.glob("skills/*/skill.json"):
            if read_json(skill).get("version") != version:
                problems.append(f"{name}: {skill.relative_to(root)} version differs from plugin.json")
        mcp = root / ".mcp.json"
        if mcp.is_file() and BARE_PLUGIN_ROOT.search(mcp.read_text(encoding="utf-8")):
            problems.append(
                f"{name}: .mcp.json uses ${{PLUGIN_ROOT}}, which Claude Code and Cursor do not "
                "expand; use ${CLAUDE_PLUGIN_ROOT}"
            )
        for pack in (item["content"] or {}).get("packs", []):
            if not pack["id"].startswith(f"{name}/"):
                problems.append(f"{name}: content pack {pack['id']} must be named {name}/<pack>")
            if not VERSION_RE.fullmatch(pack["version"]):
                problems.append(f"{pack['id']}: version must be MAJOR.MINOR.PATCH")
    # One number per release: the git tag, the site and the npm CLI all carry it.
    # It moves on its own; plugins keep independent versions.
    suite = index["plugin"]["version"]
    if not VERSION_RE.fullmatch(suite):
        problems.append("index.json plugin.version (the release version) must be MAJOR.MINOR.PATCH")
    html = ROOT / "index.html"
    if html.is_file():
        badges = re.findall(r"Release ([0-9]+\.[0-9]+\.[0-9]+)", html.read_text(encoding="utf-8"))
        if not badges or any(badge != suite for badge in badges):
            problems.append("index.html: Release badges differ from the suite version")
    cli = read_json(ROOT / CLI_PACKAGE)["version"]
    if cli != suite:
        problems.append(f"{CLI_PACKAGE} version {cli} must equal the release version {suite}")
    return problems + locale_problems() + migration_problems(plugins) + (latest_window_problems() if check_latest else [])


def locale_problems() -> list[str]:
    """Each runtime English catalog is present and a non-empty JSON object (a package without it would print Chinese)."""
    problems = []
    for relative in LOCALE_CATALOGS:
        if not (ROOT / "plugins" / relative.split("/")[1] / "plugin.json").is_file():
            continue  # a tree without that plugin has nothing to ship
        path = ROOT / relative
        try:
            catalog = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            problems.append(f"{relative}: missing or not valid JSON")
            continue
        if not isinstance(catalog, dict) or not catalog:
            problems.append(f"{relative}: must be a non-empty JSON object")
    return problems


def latest_window_problems() -> list[str]:
    """latest.json must carry exactly the windowed form of the full history (a hand edit cannot drop or alter an entry)."""
    path = ROOT / LATEST_FILE
    if not path.is_file():
        return []
    migrations, window = windowed_latest_migrations()
    latest = read_json(path)
    problems = []
    if latest.get("migrations") != migrations:
        problems.append(f"{LATEST_FILE}: migrations differ from the windowed {MIGRATIONS_FILE}; run scripts/release_meta.py --write")
    if latest.get("migrations_window") != window:
        problems.append(f"{LATEST_FILE}: migrations_window differs from the generated window; run scripts/release_meta.py --write")
    return problems


def git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else None


def json_at(ref: str, relative: str) -> dict | None:
    text = git("show", f"{ref}:{relative}")
    return json.loads(text) if text is not None else None


def shipped_changes(ref: str, root: Path) -> list[str]:
    relative = root.relative_to(ROOT).as_posix()
    changed = (git("diff", "--name-only", ref, "--", relative) or "").splitlines()
    untracked = (git("ls-files", "--others", "--exclude-standard", "--", relative) or "").splitlines()
    return sorted(
        path for path in {*changed, *untracked}
        if not is_unshipped(Path(path).parts) and Path(path).name not in IGNORED_NAMES
    )


def since_problems(ref: str, plugins: list[dict]) -> list[str]:
    if git("rev-parse", "--verify", f"{ref}^{{commit}}") is None:
        return [f"--since {ref}: not a git revision"]
    problems: list[str] = []
    migrations = {(entry.get("plugin"), entry.get("from"), entry.get("to")) for entry in read_migrations()}
    for item in plugins:
        name, version = item["manifest"]["name"], item["manifest"]["version"]
        relative = item["root"].relative_to(ROOT).as_posix()
        previous = json_at(ref, f"{relative}/plugin.json")
        if previous is None:
            # agents-init lived at the repository root before it moved under plugins/.
            legacy = json_at(ref, "plugin.json")
            previous = legacy if legacy and legacy.get("name") == name else None
        if previous is None:
            continue  # a new plugin; nothing to compare against
        if previous["version"] == version:
            changed = shipped_changes(ref, item["root"])
            if changed:
                problems.append(
                    f"{name}: shipped files changed since {ref} without a version bump: "
                    + ", ".join(changed[:5]) + (" ..." if len(changed) > 5 else "")
                )
        elif (name, previous["version"], version) not in migrations:
            problems.append(
                f"{name}: {previous['version']} -> {version} has no {MIGRATIONS_FILE} entry"
            )
        else:
            entry = next(e for e in read_migrations() if (e.get("plugin"), e.get("from"), e.get("to")) == (name, previous["version"], version))
            problems += release_declaration_problems(ref, item, relative, entry)
        old_packs = {pack["id"]: pack for pack in (json_at(ref, f"{relative}/{CONTENT_FILE}") or {}).get("packs", [])}
        for pack in (refreshed_content(item) or {}).get("packs", []):
            old = old_packs.get(pack["id"])
            if old and old["version"] == pack["version"] and old["files"] != pack["files"]:
                problems.append(f"{pack['id']}: content changed since {ref} without a pack version bump")
    return problems


def changelog_mentions(name: str, version: str) -> bool:
    path = ROOT / CHANGELOG_FILE
    if not path.is_file():
        return False
    words = re.escape(name).replace(r"\-", "[ -]")
    return re.search(rf"(?i){words}\s+{re.escape(version)}", path.read_text(encoding="utf-8")) is not None


def release_declaration_problems(ref: str, item: dict, relative: str, entry: dict) -> list[str]:
    """A bumped plugin's entry must carry the declaration, match what actually changed, and be in the CHANGELOG."""
    name, version = item["manifest"]["name"], item["manifest"]["version"]
    label = f"{name} {entry.get('from')} -> {version}"
    problems = []
    if entry.get("declaration") != DECLARATION:
        return [f"{label}: {MIGRATIONS_FILE} entry needs \"declaration\": {DECLARATION} with user_action_required, "
                "touches, default_for_existing and template_changes"]
    if not changelog_mentions(name, version):
        problems.append(f"{label}: {CHANGELOG_FILE} does not mention {name} {version}")
    old_packs = {pack["id"]: pack for pack in (json_at(ref, f"{relative}/{CONTENT_FILE}") or {}).get("packs", [])}
    changed_packs = [pack["id"] for pack in (refreshed_content(item) or {}).get("packs", [])
                     if pack["id"] in old_packs and old_packs[pack["id"]]["files"] != pack["files"]]
    if changed_packs and not entry.get("template_changes"):
        problems.append(f"{label}: content pack(s) {', '.join(changed_packs)} changed; list the files in template_changes "
                        "with a class of cosmetic or semantic")
    for expectation in EXPECTATION_FILES:
        current = item["root"] / expectation
        before = git("show", f"{ref}:{relative}/{expectation}")
        if current.is_file() and before is not None and current.read_text(encoding="utf-8") != before and not entry.get("touches"):
            problems.append(f"{label}: {expectation} changed (what projects are expected to contain); list what it touches in touches")
    return problems


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in {"check-changes", "check-release", "release"}:
        return release_workflow.main(types.SimpleNamespace(**globals()), argv)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write", action="store_true", help="regenerate the derived files")
    parser.add_argument("--since", metavar="REF", help="also gate version bumps against a release ref")
    args = parser.parse_args(argv)

    plugins = load_plugins()
    generated = {}
    history = release_workflow.history_migrations(types.SimpleNamespace(**globals()))
    if history is not None:
        generated[MIGRATIONS_FILE] = dump(history)
    for item in plugins:
        content = refreshed_content(item)
        if content is not None:
            generated[(item["root"] / CONTENT_FILE).relative_to(ROOT).as_posix()] = dump(content)
            item["content"] = content
    generated[MARKETPLACE_FILE] = dump(build_marketplace(plugins))
    generated[LATEST_FILE] = dump(build_latest(plugins))
    # --write regenerates latest.json, so its current bytes are only judged when checking.
    problems = consistency_problems(plugins, check_latest=not args.write)
    for relative, content in generated.items():
        path = ROOT / relative
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        elif not path.is_file() or path.read_text(encoding="utf-8") != content:
            problems.append(f"{relative}: out of date; run scripts/release_meta.py --write")
    if args.since:
        problems += since_problems(args.since, plugins)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
