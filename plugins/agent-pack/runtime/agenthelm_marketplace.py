"""Read-only evidence for versioned marketplace caches. See references/marketplace-pin.md."""
from __future__ import annotations

import json
import os
import re
import stat
import tomllib
from contextlib import ExitStack
from pathlib import Path

import agent_pack_clients as registry
from i18n_agent_pack import _


REPOSITORY = "https://github.com/lc4t/agenthelm"
SNAPSHOT = ".tmp/marketplaces/agenthelm/.codex-marketplace-install.json"
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"


def stable(value: object, *, tag: bool = False) -> tuple[int, ...] | None:
    prefix = "v" if tag else ""
    if isinstance(value, str) and re.fullmatch(prefix + VERSION, value):
        return tuple(map(int, value.removeprefix(prefix).split(".")))
    return None


def _read(root: Path, relative: str, limit: int) -> str:
    """Walk from the filesystem root without following links, including an overridden home."""
    path = root / relative
    if (not root.is_absolute() or not path.is_relative_to(root) or ".." in path.parts
            or os.open not in os.supports_dir_fd):
        raise ValueError
    with ExitStack() as stack:
        parent = None
        for part in path.parts[:-1]:
            parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                raise ValueError
            raw = stream.read(limit + 1)
            if len(raw) > limit:
                raise ValueError
            return raw.decode("utf-8")


def _unique(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def pinned_ref(root: Path) -> str | None:
    """rust-v0.135.0 upgrades from user config. An installed snapshot alone can be stale."""
    try:
        meta = json.loads(_read(root, SNAPSHOT, 16384), object_pairs_hook=_unique)
        if not isinstance(meta, dict) or not stable(meta.get("ref_name"), tag=True):
            return None
        revision = meta.get("revision")
        if not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{40}", revision) or revision == "0" * 40:
            return None
        if (meta.get("source_type") != "git" or meta.get("source") != REPOSITORY + ".git"
                or meta.get("sparse_paths") != []):
            return None
        config = tomllib.loads(_read(root, "config.toml", 1024 * 1024))
        market = config["marketplaces"]["agenthelm"]
        if (isinstance(market, dict) and market.get("ref") == meta["ref_name"]
                and market.get("last_revision") == revision and market.get("source_type") == "git"
                and market.get("source") == meta["source"] and market.get("sparse_paths", []) == []):
            return meta["ref_name"]
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        pass
    return None


def uses_marketplace_snapshot(client: str) -> bool:
    driver = registry.get(client or "")
    layout = registry.distribution(driver) if driver else {}
    return (layout.get("installed_state") == "cache-dir-versioned"
            and layout.get("config_dir", {}).get("env") == "CODEX_HOME")


def confirmed_install(root: Path, name: str, version: str | None) -> bool:
    if not (re.fullmatch("[a-z][a-z0-9-]{0,63}", name) and stable(version)):
        return False
    try:
        relative = f"plugins/cache/agenthelm/{name}/{version}/plugin.json"
        manifest = json.loads(_read(root, relative, 1024 * 1024), object_pairs_hook=_unique)
        return isinstance(manifest, dict) and manifest.get("name") == name and manifest.get("version") == version
    except (OSError, ValueError, RecursionError):
        return False


def add_pin(env, report: dict, sources: tuple[str, ...]) -> None:
    """Explicit checks and update plans only. Never infer a release from a plugin version."""
    latest, origin = report["_latest"], report["latest"]["source"]
    release = latest.get("release")
    if (origin.get("stale") or origin.get("source") not in sources or latest.get("repository") != REPOSITORY
            or latest.get("schema") != 1 or latest.get("marketplace") != "agenthelm" or not isinstance(release, dict)):
        return
    target = release.get("tag")
    goal = stable(target, tag=True)
    if not goal:
        return
    for client, state in report["install_state"]["clients"].items():
        if not uses_marketplace_snapshot(client) or state["sub_status"] != "behind" or state["conflicts"]:
            continue
        root = registry.config_dir(registry.get(client), env.home, env.get)
        ref = pinned_ref(root) if root else None
        if not ref or stable(ref, tag=True) >= goal:
            continue
        plugins = []
        for item in report["plugins"]:
            if item["client"] != client or item["status"] != "behind":
                continue
            name, current, wanted = item["plugin"], item["version"], item["latest"]
            if (stable(wanted) and confirmed_install(root, name, current)
                    and Path(item["path"]) == root / "plugins/cache/agenthelm" / name / current):
                plugins.append({"plugin": name, "installed": current, "target": wanted})
        if plugins:
            state["market_pin"] = {
                "scope": "user", "file": "config.toml", "ref": ref, "target": target, "at_target": False,
                "reason": "marketplace-tag-behind", "plugins": plugins,
                "next": _("先用 codex plugin marketplace list 和 codex plugin list 核对来源及版本。"
                          "若要换绑，先备份并核对本机帮助，手动调整后再运行 agenthelm check --client codex --refresh。"),
            }


def describe(pin: dict) -> str:
    versions = ", ".join(f"{p['plugin']} {p['installed']} → {p['target']}" for p in pin["plugins"])
    return _("Codex 用户级 agenthelm 市场固定在 {0}，目标发布标签为 {1}。升级只刷新配置的引用，可能拿不到目标插件。插件版本（已装 → 目标）：{2}。").format(
        pin["ref"], pin["target"], versions)


def verify_targets(record: dict, root: Path) -> bool:
    """Keep command failures. A version change alone cannot attest a marketplace upgrade."""
    pin = record.get("market_pin")
    changes = record["changes"]
    if pin:
        record["note"] = _("更新前：{0}").format(describe(pin))
        record["ref_after"] = pinned_ref(root)
        record["note"] += _(" 更新后核对的市场引用：{0}。").format(record["ref_after"] or _("未知"))
    if record["status"] == "failed":
        if pin:
            record.setdefault("next", pin["next"])
        return True
    reached = []
    for change in changes:
        actual, target = stable(change["after"]), stable(change["target"])
        reached.append(bool(change["target"] and change["after"] == change["target"])
                       or bool(actual and target and actual > target))
    if all(reached):
        return True
    if not any(c["changed"] for c in changes):
        if not pin:
            return False  # existing generic unchanged guidance
        record["status"] = "unchanged"
        record["reason"] = _("插件版本没有变化，未达到目标。升级沿用市场配置的引用。")
    else:
        record["status"] = "failed"
        record["reason"] = (_("仅部分插件达到目标，请核对逐项读回结果。") if any(reached)
                            else _("读回结果无法确认插件已达到目标版本。"))
    record["next"] = pin["next"] if pin else _("用 codex plugin list 核对插件版本，再检查市场来源。")
    return True
