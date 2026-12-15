#!/usr/bin/env python3
"""agenthelm：在 Claude Code、Codex、Cursor 间安装、检查与更新 agenthelm 插件。

``project`` 打开不需要 AI Agent 的项目自助入口（由 project-orchestrator 实现）；``runtime``
管理用户级运行时；``nudge`` 是各客户端 hook 调用的观点候选采集与未决事项提示（见 references/nudge.md）。``check`` 只读：比较各客户端已安装的插件版本、项目里由模板渲染的文件，
以及 Opinion 来源与云端 ``latest.json``。``install``、``update``、``migrate``
默认只预览，``--apply`` 才执行。通过 ``npx @sakanano-moe/agenthelm <命令>`` 或
``python3 <agent-pack>/runtime/agenthelm.py <命令>`` 运行。``--hook`` 供会话开始时静默调用：
每天至多联网一次、离线不报错、只在有更新时输出一行，可用环境变量
``AGENTHELM_NO_UPDATE_CHECK=1`` 或用户配置 ``{"update_check": false}`` 关闭。
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from i18n_agent_pack import _, N_, resolve_language  # noqa: E402
import agent_pack_clients as client_registry  # noqa: E402

INTERFACE_REQUIRES = (("agent-pack.runtime-use", "call", 2, 2),)
RUNTIME_DIR = Path(__file__).resolve().parent

MARKETPLACE = "agenthelm"
NPX = "npx @sakanano-moe/agenthelm"


def checked_runtime():
    """Only dispatch to the same installation's checked switch implementation."""
    import agenthelm_project as bridge
    try:
        import agent_pack_interfaces as contracts
        if Path(contracts.__file__).resolve() != RUNTIME_DIR / "agent_pack_interfaces.py":
            raise ValueError("different runtime copy")

        def verify():
            provided, required = contracts.inspect_runtime(
                RUNTIME_DIR, modules={"agenthelm", "agenthelm_runtime"}, active=True)
            problems = contracts.range_problems(provided, required)
            if problems:
                raise ValueError(problems[0])

        if "agenthelm_runtime" not in sys.modules:
            verify()
        import agenthelm_runtime
        verify()
        return agenthelm_runtime
    except (ImportError, AttributeError, OSError, TypeError, ValueError, SyntaxError, RuntimeError) as exc:
        raise bridge.IncompatibleRuntime(
            _("无法核实 agent-pack.runtime-use。请保留当前版本和收据，从可信完整包重新启动后再预览。{0}").format(exc),
            [bridge.upgrade()]) from exc


def runtime_for_report():
    """An incompatible runtime only disables the runtime finding in an independent check."""
    import agenthelm_project as bridge
    try:
        return checked_runtime()
    except bridge.IncompatibleRuntime:
        return None


def cli_command(root: Path | None = None) -> str:
    """The command printed in hints. A stable runtime keeps the plain ``npx`` form, which resolves to npm's
    ``latest``. A pre-release runtime (``6.11.0-rc.2``) pins ``@<that version>``: an untagged npx would fetch the
    older stable release, and ``@next`` may already point at a newer candidate. The npm package version equals the
    suite version (release.yml sets it from the tag), so the pinned command runs exactly this runtime's code."""
    try:
        label = checked_runtime().running_label(root if root is not None else Path(__file__).resolve().parents[3])
    except Exception:  # noqa: BLE001 - a hint must never break the command
        return NPX
    return f"{NPX}@{label}" if label and "-" in label else NPX


CLI = cli_command()
DEFAULT_LATEST_URLS = (
    "https://agenthelm.sakanano.moe/latest.json",
    "https://raw.githubusercontent.com/lc4t/agenthelm/main/latest.json",
)
ENV_LATEST = "AGENTHELM_LATEST_URL"
ENV_DISABLE = "AGENTHELM_NO_UPDATE_CHECK"
CACHE_TTL_SECONDS = 24 * 3600
# Interactive commands wait longer: some networks reach the site slowly.
FETCH_TIMEOUT_SECONDS = 10
HOOK_FETCH_TIMEOUT_SECONDS = 2
FAILURE_BACKOFF_SECONDS = 6 * 3600
CONTENT_LOCK = Path(".agents/moe.sakanano.agent-pack/content.lock.json")
OPINION_LOCK = Path("opinion.lock.json")
PLUGIN_ROOT = RUNTIME_DIR.parent


class CheckError(Exception):
    pass


class Unavailable(CheckError):
    """A client cannot be handled on this run for a reason outside the update itself (not a failed update)."""


def version_key(value: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", value or "")
    return tuple(int(part) for part in match.groups()) if match else None


def is_newer(candidate: str, current: str) -> bool:
    new, old = version_key(candidate), version_key(current)
    return new is not None and old is not None and new > old


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, data: Any) -> None:
    # A symlinked dotfile (hooks.json, settings.json) keeps being a symlink: write to its target, temp file beside it.
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- environment

@dataclass
class Env:
    home: Path
    variables: dict[str, str] = field(default_factory=dict)
    # The clients this run was told about with ``--client``: a client outside the default set is only asked (its command
    # line is only run) when it is named here.
    named_clients: frozenset = frozenset()
    # Set by the commands that report or change install state (check, install, update, fix, doctor), never by a hook or any
    # other silent path: a default-set client whose state is the output of its own command (``installed_state:
    # cli-list-json``) may then be asked too. Without it only a client named with ``--client`` is.
    read_default_cli_state: bool = False
    # The answer of each client's ``plugin list --json`` this run already asked for (client id -> ``agent_pack_probe`` result),
    # so one run asks a client at most once; ``forget_cli_lists`` empties it when a step may have changed the client.
    cli_list_cache: dict = field(default_factory=dict, repr=False, compare=False)
    # Clients whose list could not be read in this run (client id -> one of ``agent_pack_probe.REASONS``): their install
    # state is unknown, which is not the same as "no plugin installed". Filled by ``cached_plugin_list``; read by ``check``.
    cli_read_failures: dict = field(default_factory=dict, repr=False, compare=False)

    def forget_cli_lists(self, client: str | None = None) -> None:
        """Drop the remembered lists of ``client`` (all of them when None): called after a step that may have changed what
        a client reports."""
        for name in ([client] if client else list(self.cli_list_cache)):
            self.cli_list_cache.pop(name, None)
            self.cli_read_failures.pop(name, None)

    def child_environment(self) -> dict[str, str]:
        """Environment for client CLIs: they must see the same home this run inspects."""
        child = dict(self.variables)
        child["HOME"] = str(self.home)
        return child

    def get(self, name: str) -> str | None:
        value = self.variables.get(name)
        return value if value else None

    @property
    def cache_dir(self) -> Path:
        base = self.get("XDG_CACHE_HOME")
        return (Path(base) if base else self.home / ".cache") / "agenthelm"

    @property
    def state_dir(self) -> Path:
        base = self.get("XDG_STATE_HOME")
        return Path(base) if base else self.home / ".local" / "state"

    @property
    def config_file(self) -> Path:
        base = self.get("XDG_CONFIG_HOME")
        return (Path(base) if base else self.home / ".config") / "agenthelm" / "config.json"

    @property
    def claude_dir(self) -> Path:
        configured = self.get("CLAUDE_CONFIG_DIR")
        return Path(configured) if configured else self.home / ".claude"

    @property
    def codex_dir(self) -> Path:
        configured = self.get("CODEX_HOME")
        return Path(configured) if configured else self.home / ".codex"


def current_env(home: Path | None = None) -> Env:
    variables = dict(os.environ)
    if home is not None:
        # An explicit home must not inherit locations that point back at the real one.
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
            variables.pop(name, None)
    return Env(home=(home or Path.home()), variables=variables)


def update_check_enabled(env: Env) -> bool:
    if env.get(ENV_DISABLE) not in (None, "0", "false"):
        return False
    try:
        return read_json(env.config_file).get("update_check", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


# ---------------------------------------------------------------- cloud source

def _fetch_json(url: str, timeout: float = FETCH_TIMEOUT_SECONDS) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "agenthelm-check"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def _fetch(url: str, timeout: float = FETCH_TIMEOUT_SECONDS) -> dict:
    data = _fetch_json(url, timeout)
    if not isinstance(data, dict) or data.get("marketplace") != MARKETPLACE:
        raise CheckError(f"{url} is not an agenthelm latest.json")
    return data


MIGRATIONS_FULL_MAX_BYTES = 4 * 1024 * 1024  # the full file is ~80 KB and grows ~10 KB per release
MIGRATIONS_FULL_CACHE = "migrations_full.json"
MIGRATIONS_FULL_FAILURE = "migrations_full_failure.json"
FULL_PATH_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")


def _fetch_bounded_json(url: str, timeout: float, limit: int | None = None) -> Any:
    limit = MIGRATIONS_FULL_MAX_BYTES if limit is None else limit
    request = urllib.request.Request(url, headers={"User-Agent": "agenthelm-check"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise CheckError(f"{url} is larger than {limit} bytes")
    return json.loads(raw.decode("utf-8"))


def _full_migrations(data: Any) -> list[dict]:
    """The full migrations file is a JSON array of entries (``release/migrations.json``); an object carrying such an
    array under ``migrations`` is accepted too. Anything else, or an array with a non-object entry, is invalid."""
    if isinstance(data, dict):
        data = data.get("migrations")
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise CheckError("not a list of migration entries")
    return data


def migrations_window(latest: dict) -> dict | None:
    """The ``migrations_window`` block of a ``latest.json`` (schema 1) with a usable ``floor`` and relative ``full``
    path; ``None`` when absent, malformed or from a newer schema, which keeps the pre-window behaviour."""
    window = latest.get("migrations_window")
    if not isinstance(window, dict) or window.get("schema") != 1 or not isinstance(window.get("floor"), dict):
        return None
    full = window.get("full")
    if not isinstance(full, str) or not FULL_PATH_RE.fullmatch(full) or ".." in full.split("/"):
        return None  # only a plain relative path under the latest.json source: never another host or an absolute path
    return window


def load_full_migrations(env: Env, latest: dict, origin: dict | None, source: str | None, *, offline: bool = False,
                         timeout: float = FETCH_TIMEOUT_SECONDS, backoff: bool = False) -> list[dict] | None:
    """The full migration list a windowed ``latest.json`` points at, or ``None`` when it cannot be had.

    It is fetched from the same prefix as the ``latest.json`` that was read (then from the other default source when no
    explicit one was given), cached for a day, and a cache is used offline or after a failed fetch. Never raises."""
    try:
        window = migrations_window(latest)
        if window is None:
            return None
        origin_source = (origin or {}).get("source") or source
        if origin_source and not re.match(r"https?://", str(origin_source)):  # a local latest.json: its sibling file
            try:
                return _full_migrations(read_json(Path(str(origin_source)).expanduser().parent / window["full"]))
            except (OSError, ValueError, CheckError):
                return None
        explicit = source or env.get(ENV_LATEST)
        bases = [origin_source] if origin_source else []
        bases += [url for url in ((explicit,) if explicit else DEFAULT_LATEST_URLS) if url not in bases]
        urls = [urllib.parse.urljoin(base, window["full"]) for base in bases]
        stamp = {name: (item or {}).get("version") for name, item in (latest.get("plugins") or {}).items()
                 if isinstance(item, dict)}
        cache_file = env.cache_dir / MIGRATIONS_FULL_CACHE
        cached = None
        try:
            cached = read_json(cache_file)
            cached = (_full_migrations(cached["migrations"]), cached) if cached.get("url") in urls else None
        except (OSError, ValueError, KeyError, AttributeError, TypeError, CheckError):
            cached = None
        if cached and (offline or (cached[1].get("stamp") == stamp
                                   and time.time() - cached[1].get("fetched_at", 0) < CACHE_TTL_SECONDS)):
            return cached[0]
        if offline:
            return None
        failure_file = env.cache_dir / MIGRATIONS_FULL_FAILURE
        if backoff:
            try:
                if time.time() - read_json(failure_file).get("at", 0) < FAILURE_BACKOFF_SECONDS:
                    return cached[0] if cached else None
            except (OSError, ValueError, AttributeError):
                pass
        for url in urls:
            try:
                entries = _full_migrations(_fetch_bounded_json(url, timeout))
            except (OSError, ValueError, CheckError, urllib.error.URLError):
                continue
            try:
                write_json_atomic(cache_file, {"url": url, "fetched_at": time.time(), "stamp": stamp, "migrations": entries})
            except OSError:
                pass
            return entries
        try:
            write_json_atomic(failure_file, {"at": time.time()})
        except OSError:
            pass
        return cached[0] if cached else None
    except Exception:  # noqa: BLE001 - a missing migration note degrades to an explicit gap, it never breaks check
        return None


def load_latest(env: Env, source: str | None = None, *, offline: bool = False,
                max_age: int = CACHE_TTL_SECONDS, timeout: float = FETCH_TIMEOUT_SECONDS,
                backoff: bool = False) -> tuple[dict, dict]:
    """Return (latest, origin). A local path is read directly; URLs go through a daily cache.

    The cache is used only when it came from one of the sources this call would fetch: an explicit
    ``--latest`` / ``AGENTHELM_LATEST_URL`` that differs from the cached source ignores the cache (and the
    origin says so), it is never answered with another source's content.
    """
    source = source or env.get(ENV_LATEST)
    if source and not re.match(r"https?://", source):
        return read_json(Path(source).expanduser()), {"source": source, "cached": False}
    urls = (source,) if source else DEFAULT_LATEST_URLS
    cache_file = env.cache_dir / "latest.json"
    cached = None
    ignored_cache = None
    try:
        cached = read_json(cache_file)
    except (OSError, ValueError):
        pass
    if not isinstance(cached, dict) or "latest" not in cached:
        cached = None
    if cached and cached.get("url") not in urls:
        ignored_cache, cached = cached.get("url"), None
    extra = {"ignored_cache": ignored_cache} if ignored_cache else {}
    if cached and (offline or time.time() - cached.get("fetched_at", 0) < max_age):
        return cached["latest"], {"source": cached.get("url"), "cached": True, "fetched_at": cached.get("fetched_at")}
    if offline:
        if ignored_cache:
            raise CheckError(_("离线，且缓存来自另一个来源（{0}），不能代替 {1}").format(ignored_cache, urls[0]))
        raise CheckError(_("离线且没有缓存的 latest.json"))
    failure_file = env.cache_dir / "last_failure.json"
    if backoff:
        try:
            if time.time() - read_json(failure_file).get("at", 0) < FAILURE_BACKOFF_SECONDS:
                if cached:
                    return cached["latest"], {"source": cached.get("url"), "cached": True, "stale": True,
                                              "fetched_at": cached.get("fetched_at")}
                raise CheckError(_("最近联网失败，稍后再试"))
        except (OSError, ValueError, AttributeError):
            pass
    errors = []
    for url in urls:
        try:
            latest = _fetch(url, timeout)
        except (OSError, ValueError, CheckError, urllib.error.URLError) as exc:
            errors.append(f"{url}: {exc}")
            continue
        try:
            write_json_atomic(cache_file, {"url": url, "fetched_at": time.time(), "latest": latest})
        except OSError:
            pass
        return latest, {"source": url, "cached": False, **extra}
    try:
        write_json_atomic(failure_file, {"at": time.time()})
    except OSError:
        pass
    if cached:
        return cached["latest"], {"source": cached.get("url"), "cached": True, "stale": True,
                                  "fetched_at": cached.get("fetched_at")}
    raise CheckError(_("无法获取 latest.json：") + "; ".join(errors))


def origin_line(origin: dict) -> str:
    """The version source a run actually used, and whether it came from the cache."""
    line = _("云端版本源：{0}").format(origin.get("source"))
    if origin.get("cached"):
        when = ""
        if origin.get("fetched_at"):
            when = _("，获取于 {0}").format(datetime.fromtimestamp(origin["fetched_at"], UTC).strftime("%Y-%m-%d %H:%M UTC"))
        line += (_("（缓存，已过期，联网失败{0}）") if origin.get("stale") else _("（缓存{0}）")).format(when)
    if origin.get("ignored_cache"):
        line += _("（已忽略来自 {0} 的缓存）").format(origin["ignored_cache"])
    return line


# ---------------------------------------------------------------- installed plugins

def _manifest_version(path: Path) -> str | None:
    try:
        return str(read_json(path / "plugin.json").get("version"))
    except (OSError, ValueError, AttributeError):
        return None


def _records_json(env: Env, driver: dict) -> dict:
    """The ``plugins`` mapping of a client's ``installed_plugins.json`` (key ``plugin@market`` -> list of install records)."""
    try:
        record = read_json(client_registry.config_dir(driver, env.home, env.get) / "plugins" / "installed_plugins.json").get("plugins", {})
    except (OSError, ValueError, AttributeError):
        return {}
    return record if isinstance(record, dict) else {}


def _local_directory_marketplace(env: Env, driver: dict) -> bool:
    """True when the client's own record says the ``agenthelm`` marketplace comes from a local directory or file.

    Unverified against a real client: this relies on ``plugins/known_marketplaces.json`` keeping a ``source`` object
    whose ``source`` field is ``directory`` or ``file`` for such marketplaces."""
    try:
        record = read_json(client_registry.config_dir(driver, env.home, env.get) / "plugins" / "known_marketplaces.json")[MARKETPLACE]
        return str(record["source"]["source"]) in {"directory", "file"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _dev_reason(path: Path, *, local_marketplace: bool = False) -> str | None:
    """Why an install under the ``agenthelm`` marketplace is a development install (None: it is a normal one)."""
    if path.is_symlink():
        return "symlink"
    if local_marketplace:
        return "local-directory-marketplace"
    return None


def _newest_version_dir(directory: Path) -> Path | None:
    """The version directory (one holding ``plugin.json``) with the highest version name under ``directory``."""
    versions = [path for path in directory.glob("*") if (path / "plugin.json").is_file()]
    return max(versions, key=lambda path: version_key(path.name) or (0,)) if versions else None


# Installed-state readers, one per layout a client keeps its plugin copies in (``distribution.installed_state``). Each
# returns the installs the ``agenthelm`` marketplace manages and, apart, those of another marketplace. They are named for
# the layout, never for a client.

def _installed_records_json(env: Env, driver: dict, names: set[str]) -> list[dict]:
    """Layout ``records-json``: an ``installed_plugins.json`` record per ``plugin@market`` pointing at the install path."""
    found: list[dict] = []
    local_marketplace = _local_directory_marketplace(env, driver)
    for key, entries in sorted(_records_json(env, driver).items()):
        plugin, _sep, market = key.partition("@")
        if market != MARKETPLACE or plugin not in names or not isinstance(entries, list):
            continue
        for entry in entries:
            path = Path(str(entry.get("installPath", "")))
            # A git-SHA version means the entry had no version; fall back to the manifest.
            version = entry.get("version") if version_key(str(entry.get("version"))) else _manifest_version(path)
            item = {"client": driver["id"], "plugin": plugin, "version": version, "path": str(path),
                    "scope": entry.get("scope")}
            dev = _dev_reason(path, local_marketplace=local_marketplace)
            if dev:
                item["dev"] = dev
            found.append(item)
    return found


def _others_records_json(env: Env, driver: dict, names: set[str]) -> list[dict]:
    found: list[dict] = []
    for key, entries in sorted(_records_json(env, driver).items()):
        plugin, _sep, market = key.partition("@")
        if not market or market == MARKETPLACE or plugin not in names or not isinstance(entries, list):
            continue
        for entry in entries:
            path = Path(str(entry.get("installPath", "")))
            version = entry.get("version") if version_key(str(entry.get("version"))) else _manifest_version(path)
            found.append({"client": driver["id"], "plugin": plugin, "version": version, "path": str(path),
                          "scope": entry.get("scope"), "marketplace": market, "dev": "other-marketplace"})
    return found


def _installed_cache_dir_versioned(env: Env, driver: dict, names: set[str]) -> list[dict]:
    """Layout ``cache-dir-versioned``: ``plugins/cache/<market>/<plugin>/<version>/plugin.json`` under the client's directory."""
    found: list[dict] = []
    cache = client_registry.config_dir(driver, env.home, env.get) / "plugins" / "cache" / MARKETPLACE
    for plugin in sorted(names):
        newest = _newest_version_dir(cache / plugin)
        if newest is not None:
            item = {"client": driver["id"], "plugin": plugin, "version": _manifest_version(newest), "path": str(newest)}
            if _dev_reason(newest) or _dev_reason(cache / plugin):
                item["dev"] = "symlink"
            found.append(item)
    return found


def _others_cache_dir_versioned(env: Env, driver: dict, names: set[str]) -> list[dict]:
    found: list[dict] = []
    cache = client_registry.config_dir(driver, env.home, env.get) / "plugins" / "cache"
    for market_dir in sorted(path for path in cache.glob("*") if path.is_dir()) if cache.is_dir() else []:
        if market_dir.name in {MARKETPLACE, "personal"}:  # "personal" is the legacy bootstrap, handled as legacy
            continue
        for plugin in sorted(names):
            newest = _newest_version_dir(market_dir / plugin)
            if newest is not None:
                found.append({"client": driver["id"], "plugin": plugin, "version": _manifest_version(newest),
                              "path": str(newest), "marketplace": market_dir.name, "dev": "other-marketplace"})
    return found


def _installed_dropin_dir(env: Env, driver: dict, names: set[str]) -> list[dict]:
    """Layout ``dropin-dir``: ``plugins/local/<plugin>/plugin.json`` (what a directory unpack writes). A symlink points at
    a working copy, a real directory is what ``install`` writes."""
    found: list[dict] = []
    base = client_registry.config_dir(driver, env.home, env.get) / "plugins" / "local"
    for plugin in sorted(names):
        path = base / plugin
        if (path / "plugin.json").is_file():
            item = {"client": driver["id"], "plugin": plugin, "version": _manifest_version(path), "path": str(path)}
            if path.is_symlink():
                item["dev"] = "symlink"
            found.append(item)
    return found


def cli_plugin_list(env: Env, driver: dict) -> dict:
    """Run the driver's read-only ``detect.cli`` probe (a plugin list in JSON) with the client's own program, with this run's
    home and an empty standard input. The result is ``agent_pack_probe.run_probe``'s: ``ok`` false with a reason when the
    program is missing or its answer is unreadable (a failed probe is no evidence)."""
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_probe  # noqa: PLC0415 - shipped next to this file

    return agent_pack_probe.run_driver_probe(driver, env.home, env.variables)


def cached_plugin_list(env: Env, driver: dict) -> dict:
    """``cli_plugin_list`` once per client per run (``Env.cli_list_cache``); a list that could not be read is remembered in
    ``Env.cli_read_failures`` with its reason. Only the install-state reader uses this: ``doctor`` and ``inventory`` probe
    afresh, and the post-install check (``installed_entry``) is never cached."""
    name = driver["id"]
    if name not in env.cli_list_cache:
        result = cli_plugin_list(env, driver)
        if result.get("ok"):
            sys.path.insert(0, str(RUNTIME_DIR))
            import agent_pack_probe  # noqa: PLC0415 - shipped next to this file

            if not agent_pack_probe.plugin_list_shape_known(result):  # only ``[]`` means "no plugins"; any other shape is unknown
                result = {"ok": False, "evidence": "unknown", "reason": "unexpected-shape"}
        env.cli_list_cache[name] = result
        if result.get("ok"):
            env.cli_read_failures.pop(name, None)
        else:
            env.cli_read_failures[name] = result.get("reason") or "unreadable"
    return env.cli_list_cache[name]


def _installed_cli_list_json(env: Env, driver: dict, names: set[str]) -> list[dict]:
    """Layout ``cli-list-json``: what the client's own ``plugin list --json`` reports (``cli`` evidence). The program runs
    only for a client the run named with ``--client``, or for a default-set client when the command reports install state
    (``env.read_default_cli_state``; a hook never sets it) and the client's program exists: an absent program starts nothing."""
    asked = driver["id"] in env.named_clients or (
        env.read_default_cli_state and driver["capabilities"]["default_set"] and bool(find_cli(env, driver["detect"]["executables"][0])))
    if not asked or "cli" not in driver["detect"]:
        return []
    found: list[dict] = []
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_probe  # noqa: PLC0415 - shipped next to this file

    for item in agent_pack_probe.plugin_entries(cached_plugin_list(env, driver)):
        if item["name"] not in names:
            continue
        entry = {"client": driver["id"], "plugin": item["name"], "version": str(item["version"]) if item.get("version") else None,
                 "path": str(item.get("path", "")), "enabled": item.get("enabled") is not False}
        if entry["path"] and Path(entry["path"]).is_symlink():
            entry["dev"] = "symlink"
        found.append(entry)
    return found


def _installed_extensions_dir(env: Env, driver: dict, names: set[str]) -> list[dict]:
    """Layout ``extensions-dir``: ``extensions/<plugin>/<manifest>`` under the client's directory, the manifest being the
    driver's declared companion with role ``manifest``. Read only: the client signs what it installs there, so nothing
    here ever writes to it. A symlink is a development install (the client's own ``link``)."""
    found: list[dict] = []
    manifest = client_registry.manifest_file(driver)
    base = client_registry.config_dir(driver, env.home, env.get)
    if manifest is None or base is None:
        return found
    for plugin in sorted(names):
        path = base / "extensions" / plugin
        if not (path / manifest).is_file():
            continue
        try:
            version = read_json(path / manifest).get("version")
        except (OSError, ValueError, AttributeError):
            version = None
        item = {"client": driver["id"], "plugin": plugin, "version": str(version) if version is not None else None,
                "path": str(path)}
        if path.is_symlink():
            item["dev"] = "symlink"
        found.append(item)
    return found


def _no_others(env: Env, driver: dict, names: set[str]) -> list[dict]:
    return []


STATE_READERS = {"records-json": (_installed_records_json, _others_records_json),
                 "cache-dir-versioned": (_installed_cache_dir_versioned, _others_cache_dir_versioned),
                 "dropin-dir": (_installed_dropin_dir, _no_others),
                 "cli-list-json": (_installed_cli_list_json, _no_others),
                 "extensions-dir": (_installed_extensions_dir, _no_others)}


def _state_reader(driver: dict, position: int):
    state = client_registry.distribution(driver).get("installed_state")
    return STATE_READERS[state][position] if state else None


def installed_plugins(env: Env, names: set[str]) -> list[dict]:
    """Installs the ``agenthelm`` marketplace manages. A symlinked install, or one from a local-directory marketplace,
    carries ``dev`` (the reason): it is reported and left alone. Installs from other marketplaces: see ``other_installs``."""
    found: list[dict] = []
    for driver in client_registry.BUILTIN:
        reader = _state_reader(driver, 0)
        if reader:
            found += reader(env, driver, names)
    for base in _legacy_roots(env):
        for plugin in sorted(names):
            path = base / plugin
            if (path / "plugin.json").is_file():
                found.append({"client": "legacy", "plugin": plugin, "version": _manifest_version(path), "path": str(path)})
    return found


def legacy_owner(env: Env, item: dict) -> str | None:
    """The client a legacy (pre-marketplace) entry belongs to, judged from its recorded path; None when unknown.

    A path inside a directory a driver declares as its own (``distribution.owned_dirs``) belongs to that driver: the
    client's configuration directory, or the personal marketplace directory the old bootstrap wrote for it. Anything
    else, or a path that cannot be read, has no owner.
    """
    try:
        path = Path(str(item.get("path", ""))).expanduser().resolve()
        for driver in client_registry.BUILTIN:
            candidates = client_registry.owned_dirs(driver, env.home, env.get)
            if any(path == root.resolve() or root.resolve() in path.parents for root in candidates):
                return driver["id"]
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def other_installs(env: Env, names: set[str]) -> list[dict]:
    """Installs of agenthelm plugins that no ``agenthelm`` marketplace manages: another marketplace name (a fork, a
    local-directory marketplace under its own name). Not found here: a Claude Code ``--plugin-dir`` session (it
    leaves no record we know of — unverified) and how Codex / Cursor record local development installs (unverified)."""
    found: list[dict] = []
    for driver in client_registry.BUILTIN:
        reader = _state_reader(driver, 1)
        if reader:
            found += reader(env, driver, names)
    return found


def declared_marketplaces(env: Env, project: Path | None) -> list[dict]:
    """The ``extraKnownMarketplaces.agenthelm`` declarations in Claude Code's user and project settings files.
    The tool only reads them; it never edits a settings file."""
    files = [("user", env.claude_dir / "settings.json")]
    if project is not None:
        files += [("project", project / ".claude" / "settings.json"), ("local", project / ".claude" / "settings.local.json")]
    found = []
    for scope, path in files:
        try:
            declared = read_json(path).get("extraKnownMarketplaces", {}).get(MARKETPLACE)
        except (OSError, ValueError, AttributeError):
            continue
        if declared is not None:
            found.append({"scope": scope, "file": str(path),
                          "source": declared.get("source") if isinstance(declared, dict) and "source" in declared and isinstance(declared.get("source"), dict) else declared})
    return found


def market_sync_problem(env: Env, declared: list[dict]) -> dict | None:
    """Why Claude Code cannot update right now: ``settings.json`` declares the agenthelm market, but the market Claude
    Code has registered (``plugins/known_marketplaces.json``) is missing or came from another source / ref. Claude Code
    only registers a declared market at start-up, so the update fails with "Marketplace 'agenthelm' not found" until it
    restarts. None: no declaration, or both agree. Unverified against a real client: the record layout is assumed."""
    if not declared:
        return None
    path = env.claude_dir / "plugins" / "known_marketplaces.json"
    wanted = declared_source_text(declared[0]["source"])
    registered = None
    try:
        record = read_json(path).get(MARKETPLACE)
        registered = declared_source_text(record["source"]) if isinstance(record, dict) and "source" in record else None
        code = None if registered is not None and all(
            registered == declared_source_text(item["source"]) for item in declared) else (
            "not-registered" if registered is None else "source-differs")
    except FileNotFoundError:
        code = "not-registered"
    except (OSError, ValueError, AttributeError):
        code = "unreadable"
    if code is None:
        return None
    if code == "source-differs":
        wanted = next(declared_source_text(item["source"]) for item in declared
                      if declared_source_text(item["source"]) != registered)
    reason = {"not-registered": _("Claude Code 还没有登记 agenthelm 市场（{0} 里没有它），而 settings.json 已声明 {1}").format(path, wanted),
              "unreadable": _("读不到 Claude Code 的已登记市场（{0} 无法解析），而 settings.json 已声明 {1}").format(path, wanted),
              "source-differs": _("settings.json 声明的市场是 {0}，Claude Code 已登记的是 {1}").format(wanted, registered)}[code]
    return {"status": "blocked", "reason_code": code, "reason": reason, "declared": wanted, "registered": registered,
            "next": _("重启 Claude Code 让它按 settings.json 登记市场；或手动执行：claude plugin marketplace add {0}").format(wanted)}


def migrations_between(latest: dict, plugin: str, current: str, target: str) -> list[dict]:
    """The steps from ``current`` to ``target``; when two entries end at the same version (a span kept for the
    release gate and the single steps inside it) the narrower one, with the newer ``from``, is shown."""
    steps: dict[str, dict] = {}
    for entry in latest.get("migrations", []):
        if entry.get("plugin") != plugin:
            continue
        to = str(entry.get("to"))
        if is_newer(to, current) and not is_newer(to, target):
            kept = steps.get(to)
            if kept is None or is_newer(str(entry.get("from")), str(kept.get("from"))):
                steps[to] = entry
    return sorted(steps.values(), key=lambda entry: version_key(str(entry.get("to"))) or (0,))


def window_gap_step(target: str) -> dict:
    """What a caller sees when the migration notes outside the ``latest.json`` window cannot be fetched: an explicit,
    breaking-by-default gap, never the empty "no migration" answer."""
    return {"to": target, "change_kind": None, "breaking": True, "gap": True,
            "summary": _("窗口外的迁移说明暂不可用，请查看 CHANGELOG.md 或联网重试"), "actions": []}


def window_steps(latest: dict, plugin: str, current: str, target: str, full: Any) -> list[dict]:
    """``migrations_between`` for a windowed ``latest.json``: below the plugin's ``floor`` the full list (``full()``,
    ``None`` when unavailable) decides, and an unavailable list becomes a gap step on top of whatever the window holds."""
    steps = migrations_between(latest, plugin, current, target)
    window = migrations_window(latest)
    floor = window["floor"].get(plugin) if window else None
    if not isinstance(floor, str) or not is_newer(floor, current):
        return steps
    entries = full()
    if entries is None:
        return steps + [window_gap_step(target)]
    return migrations_between({"migrations": entries}, plugin, current, target)


def plugin_findings(latest: dict, installed: list[dict], load_full: Any = None) -> list[dict]:
    """``load_full`` is a zero-argument callable returning the full migration list or ``None``; without it a windowed
    ``latest.json`` below its floor reports the gap."""
    findings = []
    full_cache: list = []

    def full() -> list[dict] | None:
        if not full_cache:
            full_cache.append(load_full() if load_full else None)
        return full_cache[0]

    for item in installed:
        target = latest.get("plugins", {}).get(item["plugin"], {}).get("version")
        current = item.get("version") or ""
        if item["client"] == "legacy":
            status = "legacy"  # a pre-marketplace copy: it gets migrated, not updated
        elif item.get("dev"):
            status = "dev"  # a development / local install: reported, never updated or migrated
        elif target is None:
            status = "unknown"
        elif is_newer(target, current):
            status = "behind"
        elif is_newer(current, target):
            status = "ahead"
        elif version_key(current) is None:
            status = "unknown"
        else:
            status = "current"
        steps = window_steps(latest, item["plugin"], current, target, full) if status == "behind" else []
        kinds = sorted({step.get("change_kind") for step in steps if step.get("change_kind")})
        findings.append({
            **item,
            "latest": target,
            "status": status,
            "change_kinds": kinds,
            "breaking": any(step.get("breaking") for step in steps),
            "steps": [{"to": step.get("to"), "change_kind": step.get("change_kind"),
                       "breaking": step.get("breaking"), "summary": step.get("summary"),
                       "actions": step.get("actions") or [], **({"gap": True} if step.get("gap") else {})}
                      for step in steps],
        })
    return findings


# ---------------------------------------------------------------- install state (#31)

INSTALL_STATES = ("none", "partial", "marketplace", "dev", "legacy", "mixed", "market-conflict")
STATE_LABELS = {"none": N_("未安装"), "partial": N_("部分安装"), "marketplace": N_("市场安装"), "dev": N_("开发版/本地安装"),
                "legacy": N_("旧方式安装"), "mixed": N_("多处安装"), "market-conflict": N_("市场冲突")}
ORIGIN_LABELS = {"symlink": N_("指向别处的软链"), "local-directory-marketplace": N_("本地目录市场"),
                 "other-marketplace": N_("其他市场")}
# Where the client keeps what a replacement moves away ("" = nothing is replaced).
# Keys are the message keys a driver's ``distribution.messages`` names (plus ``legacy``, which belongs to no client); the
# texts stay here and in ``locale`` so a declaration never carries prose.
RECOVERY_HINTS = {
    "reinstall-no-backup": N_("由 Antigravity 管理，agenthelm 不备份；更新是卸载后重装（客户端没有 plugin update）"),
    "versioned-cache-keeps-old": N_("Claude Code 升级后把旧版本目录留在 ~/.claude/plugins/cache/agenthelm/<插件>/<旧版本>/（客户端行为，agenthelm 不清理）"),
    "managed-by-client-no-backup": N_("由 Codex 管理，agenthelm 不备份；需要回退时用 codex 重新安装指定版本"),
    "dropin-backup-folder": N_("被替换的目录备份在 ~/.agent-pack/recovery/<时间>-cursor-<插件>/replaced-plugin/<插件>/"),
    "legacy": N_("旧安装移入 ~/.agent-pack/recovery/<时间>-agenthelm-migrate/（含 migration.json 清单，可按清单恢复）"),
}
STEP_TEXTS = {
    "refresh-own-market": N_("刷新 Claude Code 的 agenthelm 市场"),
    "update-plugin-to-version": N_("Claude Code 更新 {0} → {1}"),
    "upgrade-market-and-plugins": N_("Codex 升级 agenthelm 市场与已装插件"),
    "dropin-into-local-plugins": N_("Cursor {0} {1} 到 ~/.cursor/plugins/local（重启 Cursor 生效）"),
    "use-source-or-ignore-client": N_("用 --source <本地仓库> 指向本地检出；不使用 Cursor 时用 --client 只选其他客户端，"
                                      "或长期忽略：{0} config ignore-client cursor --apply"),
}


DEPRECATION_ADVICE = {
    "migrate-to-agy": N_("建议迁移到 Antigravity CLI：运行 agenthelm install --client agy 预览（确认后加 --apply）；已装在 Gemini 里的其他扩展可用官方的 agy plugin import gemini 导入（对 agenthelm 自身扩展的效果未确认）。"),
}


def driver_text(client: str | None, slot: str, table: dict) -> str | None:
    """The untranslated text a driver's message ``slot`` points at in ``table`` (None: no driver, no slot, or no such text)."""
    driver = client_registry.get(client or "")
    key = client_registry.message_key(driver, slot) if driver else None
    return table.get(key) if key else None


def step_description(client: str, slot: str, fallback: str, *values: Any) -> str:
    """The description of a step: the text the driver's message ``slot`` names, else the generic ``fallback`` (which takes
    the display name first, then ``values``)."""
    text = driver_text(client, slot, STEP_TEXTS)
    return _(text).format(*values) if text else _(fallback).format(display_name(client), *values)


def display_name(client: str) -> str:
    """The display name of a registered client (the id itself for one the registry does not know)."""
    driver = client_registry.get(client)
    return driver["display"] if driver else client


def declared_source_text(source: Any) -> str:
    """A declared marketplace source in the form ``--marketplace-source`` takes: ``owner/repo[#ref]``, a URL or a path."""
    if not isinstance(source, dict):
        return str(source)
    kind = source.get("source")
    target = source.get("repo") or source.get("url") or source.get("path") or ""
    ref = source.get("ref")
    return f"{target}#{ref}" if ref and kind in {"github", "git", "url"} else str(target)


def release_tag(latest: dict) -> str | None:
    """The tag of the release ``latest`` describes (None: latest.json carries no release block)."""
    release = latest.get("release")
    tag = release.get("tag") if isinstance(release, dict) else None
    return str(tag) if tag else None


def market_pin(latest: dict, declared: list[dict]) -> dict | None:
    """A declaration of the agenthelm repository pinned to a ref, with whether that ref is the release ``latest`` describes."""
    tag = release_tag(latest)
    for item in declared:
        source = item["source"]
        if isinstance(source, dict) and source.get("ref") and not market_conflict(latest, [{**item, "source": {k: v for k, v in source.items() if k != "ref"}}]):
            return {"scope": item["scope"], "file": item["file"], "ref": source["ref"], "target": tag,
                    "at_target": bool(tag) and source["ref"] == tag}
    return None


def market_conflict(latest: dict, declared: list[dict]) -> dict | None:
    """Claude Code refuses ``marketplace add`` for a name whose declared source differs (issue #31 comment, measured on
    macOS): flag a declaration that points elsewhere, or that pins a ref (a later `marketplace add` without it is refused)."""
    try:
        slug = github_slug(latest)
    except CheckError:
        slug = ""
    for item in declared:
        source = item["source"]
        if not isinstance(source, dict):
            return {**item, "reason": "points-elsewhere", "declared": declared_source_text(source), "ref": None}
        target = str(source.get("repo") or source.get("url") or source.get("path") or "")
        same = source.get("source") == "github" and target == slug or (
            source.get("source") in {"git", "url"} and slug and slug in target)
        if not same:
            return {**item, "reason": "points-elsewhere", "declared": declared_source_text(source), "ref": source.get("ref")}
        if source.get("ref"):
            if release_tag(latest) == source.get("ref"):
                continue  # pinned to the very release being checked: nothing to resolve
            return {**item, "reason": "pinned", "declared": declared_source_text(source), "ref": source.get("ref")}
    return None


def _install_record(item: dict) -> dict:
    kind = "legacy" if item["client"] == "legacy" else "dev" if item.get("dev") else "marketplace"
    origin = (f"other-marketplace:{item['marketplace']}" if item.get("dev") == "other-marketplace"
              else item.get("dev") or MARKETPLACE)
    return {"plugin": item["plugin"], "version": item.get("version"), "path": item["path"], "kind": kind,
            "origin": origin, "scope": item.get("scope"), "status": item.get("status")}


def _origin_text(record: dict) -> str:
    base, _sep, extra = record["origin"].partition(":")
    text = _(ORIGIN_LABELS[base]) if base in ORIGIN_LABELS else _("市场安装")
    return f"{text} {extra}" if extra else text


def diagnose_client(client: str, latest: dict, findings: list[dict], others: list[dict], conflict: dict | None,
                    pin: dict | None = None) -> dict:
    names = sorted(latest.get("plugins", {}))
    legacy = [item for item in findings if item["client"] == "legacy"] if client_registry.supports(client, "legacy_cleanup") else []
    records = [_install_record(item) for item in findings if item["client"] == client]
    records += [_install_record({**item, "status": "dev"}) for item in others if item["client"] == client]
    records += [_install_record(item) for item in legacy]
    present = sorted({item["plugin"] for item in records if item["kind"] != "legacy"})
    missing = [name for name in names if name not in present]
    managed = [item for item in records if item["kind"] == "marketplace"]
    dev = [item for item in records if item["kind"] == "dev"]
    old = [item for item in records if item["kind"] == "legacy"]
    # Several places for one plugin only clash when they come from different sources (two scopes of the same market are fine).
    clashes = []
    for plugin in sorted({item["plugin"] for item in records}):
        mine = [item for item in records if item["plugin"] == plugin]
        if len({(item["kind"], item["origin"]) for item in mine}) > 1:
            clashes.append({"plugin": plugin, "installs": mine,
                            "versions_differ": len({item["version"] for item in mine}) > 1})
    sub = None
    if managed:
        statuses = {item["status"] for item in managed}
        sub = "behind" if "behind" in statuses else "ahead" if "ahead" in statuses else \
            "current" if statuses == {"current"} else "unknown"
    if clashes:
        base = "mixed"
    elif dev:
        base = "dev"
    elif old and not managed:
        base = "legacy"
    elif not records:
        base = "none"
    elif missing:
        base = "partial"
    else:
        base = "marketplace"
    state = "market-conflict" if conflict and base in {"none", "partial", "marketplace", "legacy"} else base
    diag = {"client": client, "state": state, "base_state": base, "sub_status": sub, "installed": present,
            "missing": missing, "installs": records,
            "conflicts": [{"plugin": c["plugin"], "versions_differ": c["versions_differ"],
                           "effective": None} for c in clashes],
            "market_conflict": {k: conflict[k] for k in ("scope", "file", "reason", "declared", "ref")} if conflict else None,
            "untouched": [{"plugin": item["plugin"], "path": item["path"], "origin": item["origin"]} for item in dev],
            "market_pin": pin}
    diag.update(_advice(diag, client))
    if pin and pin["at_target"]:
        diag["summary"] = _join_sentences(diag["summary"], _("settings 把 agenthelm 市场固定在目标版本 {0}，无需改动。").format(pin["ref"]))
    return diag


def _join_sentences(head: str, tail: str) -> str:
    """Append a sentence; English sentences end in an ASCII stop and need a space, Chinese ones end in ``。`` and need none."""
    return head + (" " if head.endswith((".", "!", "?")) else "") + tail


def _advice(diag: dict, client: str) -> dict:
    """The one-sentence conclusion, the next command (a preview), whether it changes an existing install, and where originals go."""
    name = display_name(client)
    state, base = diag["state"], diag["base_state"]
    missing = _("、").join(diag["missing"])
    install = f"{CLI} install --client {client}"
    update = f"{CLI} update --client {client}"
    recovery = None
    changes = False
    command: str | None
    if state == "none":
        summary, command = _("{0} 里没有任何 agenthelm 插件。").format(name), install
    elif state == "partial":
        summary = _("{0} 只装了一部分，缺 {1}。").format(name, missing)
        if "agents-init" in diag["installed"]:
            summary = _join_sentences(summary, _("agents-init 依赖其余插件，缺失时它无法完整工作。"))
        command = install
        if client_registry.supports(client, "reinstall_rewrites_all"):  # its install rewrites every plugin it installs
            text = driver_text(client, "recovery", RECOVERY_HINTS)
            changes, recovery = True, (_(text) if text else None)
    elif state == "marketplace":
        sub = diag["sub_status"]
        if sub == "behind":
            summary, command, changes = _("{0} 通过 agenthelm 市场安装，有插件落后于云端。").format(name), update, True
            text = driver_text(client, "recovery", RECOVERY_HINTS)
            recovery = _(text) if text else None
        elif sub == "ahead":
            summary, command = _("{0} 通过 agenthelm 市场安装，版本高于云端（可能是预发布）。").format(name), None
        elif sub == "current":
            summary, command = _("{0} 通过 agenthelm 市场安装，已是最新。").format(name), None
        else:
            summary, command = _("{0} 通过 agenthelm 市场安装，但读不到版本，无法比较。").format(name), None
    elif state == "dev":
        where = _("；").join(_("{0}（{1}：{2}）").format(item['plugin'], _origin_text(item), item['path']) for item in diag["untouched"])
        summary = _("{0} 有开发版/本地安装：{1}。update / migrate 默认不改动它们，由你决定是否纳入市场管理。").format(name, where)
        command = update  # the preview names the untouched installs
        changes = any(item["status"] == "behind" for item in diag["installs"] if item["kind"] == "marketplace")
        if missing:
            summary = _join_sentences(summary, _("还缺 {0}，可用 install 补装（不会改动已有的安装）。").format(missing))
    elif state == "legacy":
        summary = _("{0} 只有旧方式安装（复制 + 软链），不会自动更新。").format(name)
        command, changes, recovery = f"{CLI} migrate --install", True, _(RECOVERY_HINTS["legacy"])
    elif state == "mixed":
        plugins = _("、").join(c["plugin"] for c in diag["conflicts"])
        skew = any(c["versions_differ"] for c in diag["conflicts"])
        summary = _("{0} 里 {1} 有多处安装{2}；哪一处生效由客户端决定（未确认），建议保留一处。").format(
            name, plugins, _("，版本不一致") if skew else "")
        legacy_involved = any(item["kind"] == "legacy" for item in diag["installs"])
        command = f"{CLI} migrate" if legacy_involved else f"{CLI} check"
        if legacy_involved:
            changes, recovery = True, _(RECOVERY_HINTS["legacy"])
    else:  # market-conflict
        conflict = diag["market_conflict"]
        if conflict["reason"] == "pinned":
            summary = _("{0} 的 settings 把 agenthelm 市场固定在 {1}（{2}）：不带它的 marketplace add 会被拒绝，update 也只会跟随这个 ref。").format(
                name, conflict["ref"], conflict["file"])
            if not (diag.get("market_pin") or {}).get("target"):
                summary = _join_sentences(summary, _("目标版本未知：latest.json 没有 release.tag，无法判断这个 ref 是否已经是目标版本。"))
        else:
            summary = _("{0} 的 settings 声明 agenthelm 市场指向 {1}（{2}），与 agenthelm 默认来源不同：用默认来源 marketplace add 会被拒绝。").format(
                name, conflict["declared"], conflict["file"])
        target = (diag.get("market_pin") or {}).get("target")
        if conflict["reason"] == "pinned" and target and target != conflict["ref"]:
            # A pinned declaration that is older than the target: `install --marketplace-source <new tag>` is refused by
            # Claude Code (it must equal the declaration), so there is no single command to run; say the three steps.
            slug = conflict["declared"].removesuffix(f"#{conflict['ref']}")
            summary = _join_sentences(summary, _("agenthelm 不会修改 settings.json，固定在旧 tag 时没有可直接执行的单条命令，请依次：1) 手动把 {0} 里 extraKnownMarketplaces 中该市场的 ref 改成 {1}；"
                         "2) 执行 claude plugin marketplace add {2}#{1}；3) 再运行 {3} --apply。").format(
                conflict["file"], target, slug, update))
            command = None
        else:
            summary = _join_sentences(summary, _("agenthelm 不会修改 settings.json：要么改那处声明，要么让 --marketplace-source 与它一致。"))
            command = f'{install} --marketplace-source "{conflict["declared"]}"'
        if base == "legacy":
            changes, recovery = True, _(RECOVERY_HINTS["legacy"])
    result = {"summary": summary, "next_command": command, "modifies_existing": changes,
              "modifies_note": (_("会改动已有的安装") if changes else _("不会改动已有的安装")) if command else None,
              "recovery": recovery}
    if diag["untouched"] and result["modifies_note"]:
        result["modifies_note"] += _("；开发版/本地安装不会改动")
    return result


# Why a client's own list could not be read: the words of ``agent_pack_probe.REASONS`` only. The program's own output (its
# stderr may name an account) is never shown.
READ_FAILURE_REASONS = {
    "invalid-probe": N_("读取命令的声明无效"), "not-found": N_("找不到客户端命令"), "timeout": N_("命令超时"),
    "unreadable": N_("命令无法运行"), "nonzero-exit": N_("命令以非零退出码结束"), "too-large": N_("命令输出过大"),
    "unexpected-format": N_("命令输出不是预期的 JSON"), "unexpected-shape": N_("命令输出的 JSON 不是插件列表（数组）")}
UNKNOWN_STATE_LABEL = N_("状态未知")


def read_failure_text(reason: str) -> str:
    return _(READ_FAILURE_REASONS[reason]) if reason in READ_FAILURE_REASONS else _("原因未知")


def unknown_install_note(client: str, reason: str) -> str:
    """Said beside an ``install`` step of a client whose own list could not be read: the step stays as asked for, and the
    current install state is not known."""
    return _("{0} 当前安装状态未读到（{1}），不知道是否已装；这一步按你的要求列出。").format(display_name(client), read_failure_text(reason))


def unreadable_diagnosis(client: str, reason: str) -> dict:
    """The install-state entry of a client whose own plugin list could not be read: unknown, not "nothing installed". It
    names no next command, so nothing in it suggests installing or removing a plugin. ``state`` is None on purpose: it is
    none of ``INSTALL_STATES``."""
    return {"client": client, "state": None, "base_state": None, "sub_status": None, "installed": [], "missing": [],
            "installs": [], "conflicts": [], "market_conflict": None, "untouched": [], "market_pin": None,
            "read_failure": {"reason": reason},
            "summary": _("{0} 的安装状态读取失败（{1}），状态未知；这次没有据此判断是否已装 agenthelm 插件。").format(
                display_name(client), read_failure_text(reason)),
            "next_command": None, "modifies_note": "", "recovery": None}


def install_state(env: Env, latest: dict, findings: list[dict], others: list[dict], declared: list[dict],
                  clients: list[str]) -> dict:
    """Per selected client: none / partial / marketplace(current|behind|ahead) / dev / legacy / mixed / market-conflict."""
    detected = set(detect_clients(env, named=True))
    conflict = market_conflict(latest, declared)
    pin = market_pin(latest, declared)
    result: dict = {"clients": {}, "unconfirmed": [
        "claude marketplace add on a same-named marketplace beyond the measured declared-source mismatch",
        "claude --plugin-dir leaves no record in installed_plugins.json",
        "codex and cursor local development install forms, and a Codex-side marketplace declaration"]}
    for client in clients:
        mine = [item for item in [*findings, *others] if item["client"] in {client, "legacy"}]
        if client not in detected and not any(item["client"] == client for item in mine):
            continue
        # A legacy entry belongs to the client its path says (same rule as the summary count); unknown owner: both.
        scoped = [item for item in findings
                  if item["client"] != "legacy" or legacy_owner(env, item) in {client, None}]
        if client in env.cli_read_failures:  # its own list was unreadable: nothing is known, whatever the other evidence says
            result["clients"][client] = unreadable_diagnosis(client, env.cli_read_failures[client])
            continue
        result["clients"][client] = diagnose_client(client, latest, scoped, others,
                                                    conflict if client_registry.supports(client, "market_pin") else None,
                                                    pin if client_registry.supports(client, "market_pin") else None)
    return result


# ---------------------------------------------------------------- project content

def content_findings(project: Path, latest: dict) -> list[dict]:
    lock_path = project / CONTENT_LOCK
    if not lock_path.is_file():
        return []
    try:
        lock = read_json(lock_path)
    except (OSError, ValueError) as exc:
        return [{"pack": None, "status": "error", "error": _("{0} 无法解析：{1}").format(CONTENT_LOCK, exc)}]
    findings = []
    for pack_id, entry in sorted(lock.get("packs", {}).items()):
        plugin = entry.get("plugin") or pack_id.split("/", 1)[0]
        target = latest.get("plugins", {}).get(plugin, {}).get("content", {}).get(pack_id, {}).get("version")
        files = []
        for relative, digest in sorted(entry.get("files", {}).items()):
            path = project / relative
            if not path.is_file():
                state = "missing"
            elif sha256_file(path) == digest:
                state = "clean"
            else:
                state = "modified"
            files.append({"path": relative, "state": state})
        changed = [item["path"] for item in files if item["state"] != "clean"]
        if target is None:
            status = "unknown"
        elif is_newer(target, entry.get("version", "")):
            status = "conflict" if changed else "update-available"
        else:
            status = "current"
        findings.append({"pack": pack_id, "plugin": plugin, "version": entry.get("version"),
                         "latest": target, "status": status, "locally_changed": changed, "files": files})
    return findings


def language_drift(project: Path) -> list[dict]:
    """Packs whose files were last rendered in a different language than the Profile's ``language`` now says.

    ``config project-language`` changes only the Profile, and the content lock keeps the language each pack was rendered with
    (``render_inputs.language``; ``zh`` when a pre-6.9 lock has ``render_inputs`` without it). Packs with no
    ``render_inputs`` cannot be judged and are skipped, so an old lock or an undeclared language never raises a false alarm.
    """
    try:
        profile = read_json(project / PROFILE_FILE)
        lock = read_json(project / CONTENT_LOCK)
    except (OSError, ValueError, AttributeError):
        return []
    wanted = profile.get("language") if isinstance(profile, dict) else None
    wanted = wanted if wanted in ("zh", "en") else "zh"
    packs = lock.get("packs") if isinstance(lock, dict) else None
    result = []
    for pack_id, entry in sorted((packs or {}).items()):
        inputs = entry.get("render_inputs") if isinstance(entry, dict) else None
        if not isinstance(inputs, dict):
            continue
        rendered = inputs.get("language") if inputs.get("language") in ("zh", "en") else "zh"
        if rendered != wanted:
            result.append({"pack": pack_id, "profile": wanted, "rendered": rendered})
    return result


@dataclass(frozen=True)
class Resolution:
    """Where a sibling plugin was found. ``path`` is ``None`` and ``layer`` is ``not-found`` when no copy qualifies."""
    path: Path | None
    layer: str  # sibling | runtime | client-cache | not-found

    @property
    def found(self) -> bool:
        return self.path is not None


def _newest(paths: list[Path]) -> Path:
    return max(paths, key=lambda path: version_key(_manifest_version(path) or "") or (0,))


def resolve_plugin(name: str, env: Env | None = None, *, installed: list[dict] | None = None,
                   excluded: set[Path] | None = None, accept: Any = None, minimum: str | None = None,
                   clients: Any = None) -> Resolution:
    """The one place that decides which copy of a sibling plugin to use.

    Order: (1) the sibling next to this plugin when it runs from a release (checkout, npm package, tarball),
    (2) the user-level runtime ``<data>/agenthelm/current/plugins/<name>``, (3) the newest copy in a client's private
    cache (the ``runtime_cache`` of every driver, plus ``installed``, the installs already read from client records).
    A copy counts only when it has ``plugin.json`` and passes ``accept`` (a predicate on the directory). Within the
    last layer the highest manifest version wins. Nothing found: ``Resolution(None, "not-found")``, never an exception.
    ``installed`` may carry entries of other plugins; they are filtered by name.

    Layers are strictly ordered: a usable copy in an earlier layer wins even when a later layer holds a higher
    version. Versions are compared only inside a layer (several client caches, several cached versions).

    ``clients`` limits the client-cache layer to those client ids (the caller's client selection).

    ``minimum`` (a version) is for callers that cannot run anything older: a copy below it does not count, so a stale
    copy in an early layer does not veto a current one in a later layer. When no copy reaches it, the highest-version
    copy of all layers is returned anyway, so the caller can still name what it found and say it is too old."""
    env = env or current_env()
    skip = excluded or set()

    floor = version_key(minimum or "")

    def usable(path: Path, *, enforce_minimum: bool = True) -> bool:
        if path in skip or not (path / "plugin.json").is_file() or not (accept is None or accept(path)):
            return False
        return not (enforce_minimum and floor is not None) \
            or (version_key(_manifest_version(path) or "") or (0,)) >= floor

    layers: list[tuple[str, list[Path]]] = []
    sibling = PLUGIN_ROOT.parent / name
    runtime = runtime_for_report()
    if runtime:
        cached = runtime.running_from(env) == "client-plugin"
        current = runtime.current_link(env)
    else:
        # Independent project commands still need discovery, without loading a mixed switcher.
        cached = client_registry.in_runtime_cache(RUNTIME_DIR, env.home, env.get)
        base = env.get("XDG_DATA_HOME")
        current = (Path(base) if base else env.home / ".local/share") / "agenthelm/current"
    layers.append(("sibling", [] if cached else [sibling]))
    layers.append(("runtime", [current / "plugins" / name]))
    layers.append(("client-cache", [*(Path(item["path"]) for item in (installed or []) if item["plugin"] == name),
                                    *client_registry.runtime_cache_copies(env.home, env.get, name, clients)]))
    for layer, paths in layers:
        copies = []
        for path in paths:
            if path not in copies and usable(path):
                copies.append(path)
        if copies:
            return Resolution(_newest(copies), layer)
    if floor is not None:  # nothing reaches the minimum: the best copy there is, for the caller to call too old
        every = [(layer, path) for layer, paths in layers for path in dict.fromkeys(paths)
                 if usable(path, enforce_minimum=False)]
        if every:
            best = _newest([path for _layer, path in every])
            return Resolution(best, next(layer for layer, path in every if path == best))
    return Resolution(None, "not-found")


def locate_companion(name: str, installed: list[dict], *, excluded: set[Path] | None = None,
                     env: Env | None = None, minimum: str | None = None, clients: Any = None) -> Path | None:
    """The copy of a companion plugin to use (see ``resolve_plugin``); ``None`` when there is none."""
    return resolve_plugin(name, env, installed=installed, excluded=excluded, minimum=minimum, clients=clients).path


def opinion_findings(project: Path, installed: list[dict]) -> list[dict]:
    """Delegate to opinion-manager: newer catalog versions of the templates and rules the project locked."""
    lock_path = project / OPINION_LOCK
    if not lock_path.is_file():
        return []
    manager = locate_companion("opinion-manager", installed)
    if manager is None:
        return [{"status": "unknown", "error": _("未找到已安装的 opinion-manager")}]
    try:
        profile = read_json(lock_path)["profile"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [{"status": "error", "error": _("{0} 无法解析：{1}").format(OPINION_LOCK, exc)}]
    with tempfile.TemporaryDirectory() as temporary:
        # macOS temporary paths live under /var, a symlink opinion-manager refuses.
        profile_file = Path(temporary).resolve() / "profile.json"
        profile_file.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, str(manager / "runtime" / "opinion_manager.py"), "updates",
             "--profile", str(profile_file), "--catalog", str(manager / "catalog")],
            capture_output=True, text=True, check=False, timeout=30,
        )
    try:
        result = json.loads(completed.stdout)
    except ValueError:
        return [{"status": "error", "error": (completed.stderr or completed.stdout).strip()[:300]}]
    if not result.get("ok", False):
        return [{"status": "error", "error": result.get("error", _("opinion-manager updates 失败"))}]
    return [{"status": "update-available" if result["updates"] else "current", "updates": result["updates"]}]


OPINION_MIGRATE_TIMEOUT = 5  # seconds, per project; a slow or stuck preview is silently skipped
OPINION_MIGRATE_CONFLICTS = ("manual-edit-conflict", "catalog-conflict")


def _shell_quote(value: Path | str) -> str:
    """POSIX shlex.quote; cmd.exe has no single quotes, so Windows keeps double quotes (same rule as the nudge)."""
    return shlex.quote(str(value)) if os.name == "posix" else f'"{value}"'


def opinion_migrate_findings(project: Path, installed: list[dict]) -> list[dict]:
    """Advisory only: ask opinion-manager for a read-only ``migrate`` preview of the project's opinion.

    Silent (empty list) for everything except a previewable migration or a conflict the user can resolve: no lock, no
    installed opinion-manager, timeout, non-JSON output, an unknown status, and every other status/reason. Never raises.
    One subprocess per project, bounded by OPINION_MIGRATE_TIMEOUT; opinion-manager is only ever run, never imported.
    """
    try:
        if not (project / OPINION_LOCK).is_file():
            return []
        manager = locate_companion("opinion-manager", installed)
        runtime = manager / "runtime" / "opinion_manager.py" if manager else None
        if runtime is None or not runtime.is_file():
            return []
        root = project.expanduser().resolve()
        completed = subprocess.run([sys.executable, str(runtime), "migrate", "--project", str(root), "--output", "json"],
                                   capture_output=True, text=True, check=False, timeout=OPINION_MIGRATE_TIMEOUT)
        result = json.loads(completed.stdout)
        if not isinstance(result, dict):
            return []
        status, reason = result.get("status"), result.get("reason")
        command = f"python3 {_shell_quote(runtime)} migrate --project {_shell_quote(root)}"
        if status == "preview" and completed.returncode == 0:
            target = result.get("target") if isinstance(result.get("target"), dict) else {}
            updates = [{key: item.get(key) for key in ("kind", "id", "current", "target", "action")}
                       for item in result.get("updates") or [] if isinstance(item, dict)]
            incomplete = (result.get("inbox") or {}).get("incomplete") or []
            return [{"kind": "opinion-migrate", "status": "preview", "reason": None, "command": command,
                     "target": {"profile": target.get("profile"), "schema_version": target.get("schema_version")},
                     "updates": updates, "inbox_incomplete": len(incomplete) if isinstance(incomplete, list) else 0}]
        if status == "cannot-migrate" and reason in OPINION_MIGRATE_CONFLICTS and completed.returncode == 3:
            return [{"kind": "opinion-migrate", "status": "cannot-migrate", "reason": reason, "command": command,
                     "message": result.get("message") if isinstance(result.get("message"), str) else None}]
    except Exception:  # noqa: BLE001 - an advisory hint must never make check fail or slow down
        return []
    return []


# ---------------------------------------------------------------- project scaffold

PROFILE_FILE = Path(".agents/moe.sakanano.agent-pack/project.json")
_SCAFFOLD_CACHE: dict[str, Any] = {}


def profile_root(project: Path | None) -> Path | None:
    """The project root that holds the Project Profile, searching upwards from ``project``."""
    if project is None:
        return None
    base = project.expanduser().resolve()
    return next((path for path in [base, *base.parents] if (path / PROFILE_FILE).is_file()), None)


def scaffold_module(env: Env) -> Any | None:
    """agents-init's scaffold module (the sibling copy first, then the newest installed one); None when too old."""
    found = resolve_plugin("agents-init", env, installed=installed_plugins(env, {"agents-init"}),
                           accept=lambda path: (path / "skills/agents-init/scripts/scaffold.py").is_file())
    if found.path is None:
        return None
    root = found.path
    scripts = root / "skills/agents-init/scripts"
    key = str(scripts)
    if key not in _SCAFFOLD_CACHE:
        import importlib.util
        spec = importlib.util.spec_from_file_location(f"agenthelm_scaffold_{len(_SCAFFOLD_CACHE)}", scripts / "scaffold.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        _SCAFFOLD_CACHE[key] = module
    return _SCAFFOLD_CACHE[key]


def scaffold_report(env: Env, project: Path | None, *, reprompt: bool = False) -> dict | None:
    """Read-only comparison of the project with the expected scaffold; None outside a project."""
    root = profile_root(project)
    if root is None:
        return None
    base = {"available": False, "root": str(root), "findings": [], "skipped": [], "error": ""}
    module = scaffold_module(env)
    if module is None:
        return {**base, "error": _("已安装的 agents-init 没有脚手架检查（更新 agents-init 后再检查）")}
    try:
        return {**module.check(root, state_dir=env.state_dir, reprompt=reprompt), "available": True,
                "root": str(root), "error": ""}
    except Exception as exc:  # noqa: BLE001 - a broken Profile must not break plugin and content checks
        return {**base, "error": str(exc)}


def _local_only() -> Any:
    """local_only 模块（与本文件同目录，只用标准库）。"""
    if str(RUNTIME_DIR) not in sys.path:
        sys.path.insert(0, str(RUNTIME_DIR))
    import local_only  # noqa: PLC0415 - shipped next to this file

    return local_only


SYNC_SERVICES = tuple((name, pattern) for _identifier, name, pattern in _local_only().SYNC_SERVICES)
REBUILDABLE_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".cache", "dist", "build", "target",
                    ".tox", ".next", ".gradle"}


def sync_folder(root: Path) -> dict | None:
    """The sync service whose folder holds the project (by path), and the rebuildable directories inside it."""
    resolved = root.resolve()
    service = next((name for name, pattern in SYNC_SERVICES if any(pattern.match(part) for part in resolved.parts)), None)
    if service is None:
        return None
    found: list[str] = []
    for current, directories, _files in os.walk(resolved):
        depth = len(Path(current).relative_to(resolved).parts)
        descend = []
        for name in directories:
            if name in REBUILDABLE_DIRS:
                found.append((Path(current) / name).relative_to(resolved).as_posix())
            elif name != ".git" and depth < 1:  # 只看根目录和它的下一层
                descend.append(name)
        directories[:] = descend
    return {"service": service, "path": str(resolved), "rebuildable": sorted(found)}


def machine_findings(env: Env, project: Path | None, *, reprompt: bool = False, quick: bool = False) -> dict:
    """Findings about this machine only (no user-level runtime ...); their decisions live in the user state directory."""
    root = profile_root(project)
    result: dict = {"findings": [], "skipped": []}
    if root is None:
        return result
    findings = []
    runtime = runtime_for_report()
    if runtime and (data := runtime.report(env, None))["current"] is None:
        text = runtime.missing_text(data, runtime.command_status())
        findings.append({"id": "local:runtime-missing", "kind": "runtime-missing", "level": "suggest", "scope": "machine",
                         "title": _("这台机器还没有安装用户级运行时"), "reason": text["reason"], "impact": text["impact"],
                         "fingerprint": "runtime-missing", "fix": "install-runtime", "next": text["label"]})
    where = sync_folder(root)
    if where is not None:
        extra = _("；其中有可重建目录：{0}").format(_('、').join(where['rebuildable'][:6])) if where["rebuildable"] else ""
        findings.append({"id": "local:sync-folder", "kind": "sync-folder", "level": "suggest", "scope": "machine",
                         "title": _("项目位于同步盘（{0}）").format(where['service']),
                         "reason": f"{where['path']}{extra}",
                         "impact": _("多台机器共用同一份项目时：项目文件随同步盘走，但运行时、缓存与 wf 的台账是每台机器各一份；"
                                   "可重建目录（依赖、构建产物）同步很慢，也容易产生冲突副本"),
                         "fingerprint": sha256_text(where["service"]), "fix": "sync-folder",
                         "next": _("运行 agenthelm fix sync-folder 查看指引（只给方案，不改文件、不删内容）；不需要就 fix --skip local:sync-folder"),
                         "sync": where})
    # local-only：同步盘里的本机专属目录、外置链接、HOME、体积……没有同步服务也没有配置时不扫描。
    try:
        engine = _local_only().check(root, home=env.home, environ=env.variables, mode="quick" if quick else "standard",
                                     user_config=env.config_file)
        findings.extend(engine["findings"])
    except Exception as exc:  # noqa: BLE001 - 本机目录检查出错不能拖垮插件与脚手架检查
        findings.append({"id": "local:local-only-error", "kind": "error", "level": "suggest", "scope": "machine",
                         "title": _("无法检查本机专属目录"), "reason": str(exc), "impact": _("只影响同步盘相关提示"),
                         "fingerprint": sha256_text(str(exc)), "fix": None, "attention": False, "options": [],
                         "next": _("运行 agenthelm local-only check 查看详情")})
    module = scaffold_module(env)
    if module is None or not findings:
        result["findings"] = findings
        return result
    decisions = module.load_decisions(root, env.state_dir)
    result["findings"], result["skipped"] = module.partition(findings, decisions, reprompt=reprompt)
    return result


def local_only_report(env: Env, project: Path | None, *, mode: str = "full", reprompt: bool = False) -> dict:
    """local-only 的完整检查结果（供 ``agenthelm local-only check`` 与 MCP 工具），已套用这台机器上记录的决定。"""
    module = _local_only()
    base = (project or Path.cwd()).resolve()
    root = profile_root(base) or base
    report = module.check(root, home=env.home, environ=env.variables, mode=mode, user_config=env.config_file)
    report["skipped"] = []
    scaffold = scaffold_module(env)
    if scaffold is not None and report["findings"]:
        decisions = scaffold.load_decisions(root, env.state_dir)
        report["findings"], skipped = scaffold.partition(report["findings"], decisions, reprompt=reprompt)
        report["skipped"] = [{"id": item["id"], "decision": item["decision"]} for item in skipped]
        report["summary"] = {"findings": len(report["findings"]),
                             "attention": sum(1 for item in report["findings"] if item.get("attention"))}
    return report


def local_only_plan(env: Env, project: Path | None, **options: Any) -> dict:
    """``agenthelm local-only fix`` 的预览（不写任何东西）；原因不能处理时抛出 LocalOnlyError。"""
    base = (project or Path.cwd()).resolve()
    return _local_only().plan_fix(profile_root(base) or base, home=env.home, environ=env.variables,
                                  user_config=env.config_file, **options)


# ---------------------------------------------------------------- report

def has_content_lock(project: Path | None) -> bool:
    """A readable content lock with at least one pack: the only projects ``update --only content`` can refresh."""
    try:
        return bool(project is not None and read_json(project / CONTENT_LOCK).get("packs"))
    except (OSError, ValueError, AttributeError):
        return False


def baseline_less_differences(env: Env, project: Path | None) -> list[str]:
    """Project files that differ from the template with no baseline in the content lock (check's content-differs findings)."""
    try:
        report = scaffold_report(env, project)
    except Exception:  # noqa: BLE001 - a hint only; never let it break update
        return []
    return [item["path"] for item in (report or {}).get("findings", []) if item.get("kind") == "content-differs" and item.get("path")]


def missing_region_files(env: Env, project: Path | None) -> list[str]:
    """Region-owned files (AGENTS.md / CLAUDE.md of an adopted project) that no longer exist: refresh skips them unless named."""
    try:
        report = scaffold_report(env, project)
    except Exception:  # noqa: BLE001 - a hint only; never let it break update
        return []
    paths = {item["path"] for item in (report or {}).get("findings", []) if item.get("kind") == "region-missing" and item.get("path")}
    return sorted(path for path in paths if project is not None and not (project / path).exists() and not (project / path).is_symlink())


def scaffold_fingerprint(env: Env, scaffold: dict | None) -> dict | None:
    module = scaffold_module(env)
    if scaffold is None or module is None or not scaffold.get("available"):
        return None
    return module.fingerprint(scaffold)


CLIENT_NAMES = client_registry.display_names()
CLIENT_KEYS = client_registry.default_ids()


def ignored_clients(env: Env) -> list[str]:
    """The clients the user chose to ignore (user config ``ignored_clients``); unknown names are dropped."""
    try:
        value = read_json(env.config_file).get("ignored_clients", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [name for name in CLIENT_KEYS if isinstance(value, list) and name in value]


def expand_clients(explicit: list[str]) -> list[str]:
    """An explicit ``--client`` list with ``all`` replaced by every client ``install`` can address (the default set first,
    then the opt-in ones, deprecated included: ``all`` means all)."""
    return list(client_registry.installable_ids()) if "all" in explicit else list(explicit)


def select_clients(env: Env, explicit: list[str] | None) -> dict:
    """Which clients a run covers. ``--client`` wins over the ignore setting; without it, ignored ones are left out.
    A client outside the default set is covered only when named (or by ``all``)."""
    ignored = ignored_clients(env)
    if explicit:
        wanted = expand_clients(explicit)
        chosen = [name for name in client_registry.installable_ids() if name in wanted]
        return {"explicit": chosen, "active": chosen, "ignored": [], "excluded": [n for n in CLIENT_KEYS if n not in chosen]}
    return {"explicit": None, "active": [n for n in CLIENT_KEYS if n not in ignored], "ignored": ignored, "excluded": []}


def active_clients(env: Env, explicit: list[str] | None = None) -> list[str]:
    """Detected clients minus ignored ones (an explicit ``--client`` list is used as given)."""
    if explicit:
        return expand_clients(explicit)
    return [name for name in detect_clients(env) if name not in ignored_clients(env)]


def deprecation_note(client: str) -> str | None:
    """Why a deprecated client is not part of the default set (shown when the user names it); None for an active one."""
    driver = client_registry.get(client)
    if driver is None or client_registry.lifecycle(driver) != "deprecated":
        return None
    note = _("{0} 已不再维护：厂商已用其他客户端取代它，agenthelm 不再为它新增功能与修复，现有安装与更新照常可用；它不在默认客户端里，这里按你的点名处理。").format(display_name(client))
    advice = driver_text(client, "deprecated_next", DEPRECATION_ADVICE)
    return f"{note} {_(advice)}" if advice else note


def unused_client_hints(env: Env, plugins: list[dict], ignored: list[str]) -> list[str]:
    """Detected clients that look unused: with several clients around, one that has no agenthelm plugin installed or
    whose agenthelm plugins are all behind. The caller shows each hint once."""
    detected = [name for name in detect_clients(env)]
    if len(detected) < 2:
        return []
    hints = []
    for name in detected:
        if name in ignored or name in env.cli_read_failures:  # an unreadable list says nothing about use
            continue
        mine = [item for item in plugins if item["client"] == name]
        if not mine or all(item["status"] == "behind" for item in mine):
            hints.append(name)
    return hints


def capability_findings(env: Env, project: Path | None, clients: list[str] | None = None) -> list[dict]:
    """Local, read-only discovery; never requires latest.json or network access."""
    if project is None:
        return []
    import agent_pack_config as capabilities
    try:
        inventory = capabilities.inventory_project(project)
        if not inventory.skills and not inventory.mcps:
            return []
        selected = [name for name in active_clients(env, clients) if client_registry.sync_spec(name)]  # a client sync does not write has no drift
        disabled = read_json(env.config_file).get("capability_check_ignored_clients", []) if env.config_file.is_file() else []
        reports = []
        for client in selected:
            if client in disabled:
                continue
            try:
                report = capabilities.client_drift(project, client, env.home)
            except capabilities.AgentPackError:
                # Invalid portable config is explained by doctor, with no values in the notice.
                report = {"client": client, "in_sync": False}
            if not report["in_sync"]:
                reports.append(report)
        return reports
    except (OSError, ValueError, capabilities.AgentPackError):
        return []


def capability_notice(reports: list[dict]) -> str | None:
    if not reports:
        return None
    clients = _("、").join(display_name(item["client"]) for item in reports)
    flags = " ".join(f"--client {item['client']}" for item in reports)
    return _("项目声明的 MCP / Skill 与本机 {0} 不一致；运行 {1} check {2} 查看详情。").format(clients, CLI, flags)


def inventory_hint(env: Env, project: Path | None, active: list[str]) -> dict | None:
    """Duplicate Skill / MCP groups worth sorting out (``{"duplicate_groups": n}``), or None when there are none.

    Read-only and local; a group that is one file seen twice (``same-file``) or that the user already decided on
    (``dedupe --keep-all`` / ``--ignore``, unchanged since) does not count. Any failure means no hint."""
    try:
        sys.path.insert(0, str(RUNTIME_DIR))
        import agent_pack_dedupe  # noqa: PLC0415 - shipped next to this file
        import agent_pack_inventory  # noqa: PLC0415 - shipped next to this file

        clients = [name for name in active if name in agent_pack_inventory.ALL_CLIENTS] or None
        found = agent_pack_inventory.observe(env.home, project, clients, "all", "all")
        decided = agent_pack_dedupe.read_decisions(env.home)["decisions"]
        open_groups = []
        for group in agent_pack_dedupe.list_groups(found):
            decision = decided.get(group["id"])
            settled = bool(decision) and decision.get("members_digest") == agent_pack_dedupe.members_digest(group)
            if group["relation"] != "same-file" and not settled:
                open_groups.append(group)
        return {"duplicate_groups": len(open_groups)} if open_groups else None
    except Exception:  # noqa: BLE001 - an advisory line must never break check
        return None


def run_check(env: Env, project: Path | None, *, latest_source: str | None = None, offline: bool = False,
              max_age: int = CACHE_TTL_SECONDS, hook_mode: bool = False, reprompt: bool = False,
              clients: list[str] | None = None, source: Path | None = None, migrate_hint: bool = False) -> dict:
    latest, origin = load_latest(
        env, latest_source, offline=offline, max_age=max_age,
        timeout=HOOK_FETCH_TIMEOUT_SECONDS if hook_mode else FETCH_TIMEOUT_SECONDS, backoff=hook_mode,
    )
    names = set(latest.get("plugins", {}))
    installed = installed_plugins(env, names)
    selection = select_clients(env, clients)
    everything = plugin_findings(latest, installed, lambda: load_full_migrations(
        env, latest, origin, latest_source, offline=offline,
        timeout=HOOK_FETCH_TIMEOUT_SECONDS if hook_mode else FETCH_TIMEOUT_SECONDS, backoff=hook_mode))
    # A legacy copy belongs to no client: it stays visible whichever clients are selected.
    plugins = [item for item in everything if item["client"] == "legacy" or item["client"] in selection["active"]]
    ignored_plugins = [item for item in everything if item["client"] in selection["ignored"]]
    others = other_installs(env, names)
    state = install_state(env, latest, everything, others, declared_marketplaces(env, project), selection["active"])
    content = content_findings(project, latest) if project else []
    opinion = opinion_findings(project, installed) if project else []
    # Explicit `check` only (never the session-start hook, doctor or update): one bounded read-only preview per project.
    opinion_migrate = opinion_migrate_findings(project, installed) if project and migrate_hint and not hook_mode else []
    scaffold = scaffold_report(env, project, reprompt=reprompt)
    machine = machine_findings(env, project, reprompt=reprompt, quick=hook_mode)
    local_attention = sum(1 for item in machine["findings"] if item.get("attention"))
    scaffold_active = len(scaffold["findings"]) if scaffold else 0
    # 只有“需要处理”的脚手架发现（level must）参与 up_to_date、--strict 与会话开始提示；旧版 agents-init 没有分级时按可选处理。
    scaffold_numbers = scaffold_counts(scaffold)
    scaffold_required = scaffold_numbers["required"]
    behind = [item for item in plugins if item["status"] == "behind"]
    # Cursor is installed from a release tarball: when update would find none (no tag / digest, no --source) the user
    # cannot clear the finding, so it is listed as unavailable instead of counted as behind. Same decision as update.
    unavailable: list[dict] = []
    for item in plugins:
        item["unavailable"] = None
    dropin = set(client_registry.ids_of_type("directory-dropin"))
    if any(item["client"] in dropin for item in behind):
        # Keep the resolved release for the update preview/apply as well: otherwise
        # GitHub's latest release may move between the check and the download.
        if source is None and not latest.get("release"):
            release = github_release(latest, timeout=HOOK_FETCH_TIMEOUT_SECONDS if hook_mode else FETCH_TIMEOUT_SECONDS)
            if release:
                latest["release"] = release
            reason = release_problem(release)
        else:
            reason = cursor_unavailable(latest, source, timeout=HOOK_FETCH_TIMEOUT_SECONDS if hook_mode else FETCH_TIMEOUT_SECONDS)
        for item in behind:
            if reason and item["client"] in dropin:
                item["unavailable"] = reason
        unavailable = [item for item in behind if item.get("unavailable")]
        behind = [item for item in behind if not item.get("unavailable")]
    # With --client, a legacy entry stays listed (it is a migration risk) but counts toward up_to_date only when its
    # path says it belongs to a selected client; an entry whose owner cannot be told is listed and not counted.
    for item in plugins:
        if item["client"] == "legacy":
            item["owner"] = legacy_owner(env, item)
    legacy = [item for item in plugins if item["client"] == "legacy"
              and (not selection["explicit"] or item["owner"] in selection["active"])]
    legacy_unattributed = sum(1 for item in plugins if item["client"] == "legacy") - len(legacy)
    by_client = {name: {"behind": sum(1 for item in behind if item["client"] == name),
                        "unavailable": sum(1 for item in unavailable if item["client"] == name),
                        "total": sum(1 for item in plugins if item["client"] == name)}
                 for name in selection["active"] if any(item["client"] == name for item in plugins)}
    content_updates = [item for item in content if item["status"] in {"update-available", "conflict"}]
    content_errors = [item for item in content if item["status"] == "error"]  # 内容锁无法解析：无法判断，不能当作“已是最新”
    opinion_updates = [item for item in opinion if item["status"] == "update-available"]
    capabilities = capability_findings(env, project, clients)
    settings = user_settings_module()
    language = settings.report_section(env.variables, settings.read_settings(env.config_file)[0], scaffold,
                                       drift=language_drift(project) if project else None, cli=CLI)
    report = {
        "ok": True,
        "latest": {"source": origin, "released_at": latest.get("released_at")},
        "_latest": latest,
        "plugins": plugins,
        "ignored_plugins": ignored_plugins,
        "install_state": state,
        "clients": {"selected": selection["explicit"], "ignored": selection["ignored"],
                    "excluded": selection["excluded"],
                    "unused": [] if (hook_mode or selection["explicit"])
                    else unused_client_hints(env, everything, selection["ignored"])},
        "content": content,
        "opinion": opinion,
        "scaffold": scaffold,
        "machine": machine,
        "language": language,
        "capabilities": capabilities,
        "summary": {
            "scaffold_findings": scaffold_active,
            "scaffold_required": scaffold_required,
            "scaffold_optional": scaffold_numbers["optional"],
            "scaffold_info": scaffold_numbers["info"],
            "profile_notes": scaffold_numbers["profile_notes"],
            "scaffold_skipped": len(scaffold["skipped"]) if scaffold else 0,
            "local_only_attention": local_attention,
            "plugins_behind": len(behind),
            "plugins_unavailable": len(unavailable),
            "by_client": by_client,
            "breaking": any(item["breaking"] for item in behind),
            "content_updates": len(content_updates),
            "content_errors": len(content_errors),
            "content_conflicts": sum(1 for item in content if item["status"] == "conflict"),
            "opinion_updates": len(opinion_updates),
            "legacy_installs": len(legacy),
            "legacy_other_clients": legacy_unattributed,
            "install_states": {name: item["state"] for name, item in state["clients"].items() if "read_failure" not in item},
            "up_to_date": not (behind or content_updates or content_errors or opinion_updates or legacy or scaffold_required
                               or local_attention),
        },
    }
    unread = {name: item["read_failure"]["reason"] for name, item in state["clients"].items() if "read_failure" in item}
    if unread:  # only when a client's list could not be read, so every other report keeps its exact shape
        report["summary"]["install_state_unknown"] = unread
    if opinion_migrate:  # advisory: not in summary, not in up_to_date, absent when silent so existing output is unchanged
        report["opinion_migrate"] = opinion_migrate
    tidy = inventory_hint(env, project, selection["active"]) if migrate_hint and not hook_mode else None  # explicit check only
    if tidy:  # advisory like opinion_migrate: its own key, not in summary or up_to_date, so the exit code cannot change
        report["inventory_hint"] = tidy
    return report


def update_hint(client: str | None) -> str | None:
    """The command that updates a client's plugins; built when asked so it follows the current ``CLI``. A client whose
    plugins agenthelm unpacks itself is updated by ``agenthelm update``; one with a marketplace command line, by that
    client's own steps (``{plugin}`` stays for the caller to fill in)."""
    if client == "legacy":
        return f"{CLI} migrate --install"
    driver = client_registry.get(client or "")
    if driver is None:
        return None
    if client_registry.distribution_type(driver) == "directory-dropin":
        return f"{CLI} update"
    if client_registry.source_kind(driver) == "bundle-dir":
        return f"{CLI} update --client {client}"
    executable = driver["detect"].get("executables", [None])[0]
    commands = [" ".join(argv) for name in ("update_source", "update")
                if (argv := client_registry.expand_step(driver, name, cli=executable or driver["id"],
                                                        marketplace=MARKETPLACE))]
    return " && ".join(commands) or None


def _client_state(name: str, item: dict) -> str:
    if item["behind"]:
        text = _("{0}：{1} 个可更新").format(display_name(name), item["behind"])
    elif item.get("unavailable"):
        return _("{0}：{1} 个不可用，需 --source 本地源").format(display_name(name), item["unavailable"])
    else:
        return _("{0}：已是最新").format(display_name(name))
    if item.get("unavailable"):
        text += _("，另有 {0} 个不可用（需 --source 本地源）").format(item["unavailable"])
    return text


def profile_note_counts(scaffold: dict) -> tuple[int, int]:
    """(conflicting values, undeclared fields): the two kinds of Profile information shown as ``[脚手架·信息]`` lines."""
    return (len(scaffold.get("profile_conflicts") or []), int((scaffold.get("profile_extras") or {}).get("total") or 0))


def scaffold_counts(scaffold: dict | None) -> dict[str, int]:
    """The one place that counts scaffold items; ``summary`` (JSON) and the text both read it.
    ``info`` is everything the text prints as 脚手架·信息: info-level findings plus the Profile notes."""
    if not scaffold:
        return {"required": 0, "optional": 0, "info": 0, "profile_notes": 0}
    findings = scaffold.get("findings") or []
    notes = sum(profile_note_counts(scaffold))
    return {"required": sum(1 for item in findings if item.get("level") == "must"),
            "optional": sum(1 for item in findings if item.get("level", "suggest") == "suggest"),
            "info": sum(1 for item in findings if item.get("level") == "info") + notes,
            "profile_notes": notes}


def one_line(report: dict) -> str | None:
    summary = report["summary"]
    if summary["up_to_date"]:
        return None
    parts = []
    if summary["plugins_behind"]:
        text = _("{0} 个插件可更新").format(summary['plugins_behind']) + (_("（含不兼容变更）") if summary["breaking"] else "")
        per_client = summary.get("by_client") or {}
        if per_client:
            text += _("（") + _("；").join(_client_state(name, item) for name, item in per_client.items()) + _("）")
        parts.append(text)
    if summary["content_updates"]:
        parts.append(_("{0} 个模板/样例包可更新").format(summary['content_updates'])
                     + (_("（{0} 个本地有改动，更新时逐文件确认）").format(summary['content_conflicts']) if summary["content_conflicts"] else ""))
    if summary.get("content_errors"):
        parts.append(_("项目内容锁无法解析，没能检查模板/样例包"))
    if summary["opinion_updates"]:
        parts.append(_("Opinion 有新版本模板或规则"))
    if summary["legacy_installs"]:
        parts.append(_("{0} 个旧方式安装待迁移").format(summary['legacy_installs']))
    if summary["scaffold_required"]:
        parts.append(_("项目脚手架有 {0} 项需要处理的差异").format(summary['scaffold_required']))
    if summary.get("local_only_attention"):
        parts.append(_("同步目录里有 {0} 项本机专属目录需要处理").format(summary['local_only_attention']))
    return _("agenthelm：") + _("，").join(parts) + _("。运行 `{0} check` 查看详情；更新前会先预览，由你决定。").format(CLI)


def render_profile_notes(scaffold: dict, show_extras: bool) -> list[str]:
    """Information only (never a finding, never the exit code): values that no longer fit the schema, and fields it does not declare."""
    lines = []
    for item in scaffold.get("profile_conflicts") or []:
        lines.append(_("  [脚手架·信息] {0}").format(item["message"]))
    summary = dict(scaffold.get("profile_extras") or {}, total=profile_note_counts(scaffold)[1])
    if not summary.get("total"):
        return lines
    parts = [_("项目自有 {0}").format(summary["own"])]
    if summary.get("suspected_typo"):
        parts.append(_("疑似拼写错误 {0}").format(summary["suspected_typo"]))
    if summary.get("read_by_plugin"):
        parts.append(_("已被其他插件读取、schema 尚未声明 {0}").format(summary["read_by_plugin"]))
    lines.append(_("  [脚手架·信息] Profile 中有 {0} 个 schema 未声明的字段（{1}；工具不读取、不比较）{2}").format(
        summary["total"], _("，").join(parts), "" if show_extras else _("：check --show-extras 展开")))
    if show_extras:
        for item in scaffold.get("extras") or []:
            if item.get("kind") != "project-field":
                continue
            if item["category"] == "suspected-typo":
                note = _("疑似拼写错误，是不是想写 {0}？").format(item["similar_to"])
            elif item["category"] == "read-by-plugin":
                note = _("{0} 会读取它，但 schema 尚未声明").format(item["plugin"])
            else:
                note = _("项目自有")
            lines.append(_("      - {0}（{1}）").format(item['path'], note))
    return lines


def level_tag(level: str) -> str:
    return {"must": _("需要处理"), "suggest": _("可选"), "info": _("信息")}.get(level, level)


CATEGORY_COMMANDS = {
    "skeleton": ("fix add-skeleton", None), "content": ("fix update-content", None), "region": ("fix update-region", None),
    "profile": ("fix profile", None), "case-naming": ("fix case-naming", None), "lock": ("fix repair-lock", None),
}


def _scaffold_item_lines(item: dict) -> str:
    mark = _("（稍后）") if item.get("deferred") else _("（期望内容已变化，重新提示）") if item.get("changed_since_decision") else ""
    fix = _("  处理：fix {0}").format(item['fix']) if item.get("fix") else _("  需要你自己处理")
    return _("  [脚手架] {0}{1}：{2}\n      ID {3}{4}").format(item['title'], mark, item['reason'], item['id'], fix)


def render_scaffold_groups(scaffold: dict, details: bool) -> list[str]:
    """需要处理的逐项列出；可选与信息性的按类别各合并一行（--details 时逐项展开）。"""
    lines = []
    groups = {(row["level"], row["category"]): row for row in scaffold.get("categories", [])}
    by_key: dict[tuple[str, str], list[dict]] = {}
    for item in scaffold["findings"]:
        by_key.setdefault((item.get("level", "suggest"), item.get("category") or item["kind"]), []).append(item)
    for key, members in by_key.items():
        level, category = key
        if level == "must" or details or key not in groups:
            lines += [_scaffold_item_lines(item) for item in members]
            continue
        verb = CATEGORY_COMMANDS.get(category)
        handle = _("；处理：{0}").format(f"{CLI} {verb[0]}") if verb else ""
        lines.append(_("  [脚手架·{0}] {1}（查看：{2} check --details{3}）").format(
            level_tag(level), groups[key]["label"], CLI, handle))
    optional = sum(len(m) for k, m in by_key.items() if k[0] != "must")
    if optional:
        lines.append(_("  这 {0} 项都不需要？一次接受现状：{1} fix --accept-current --reason \"<原因>\"（先预览，--apply 写入；之后只提示新出现的差异）").format(optional, CLI))
    return lines


def render_scaffold(report: dict, show_skipped: bool, details: bool = False, show_extras: bool = False) -> list[str]:
    scaffold = report.get("scaffold")
    lines = []
    if scaffold is None:
        return lines
    if scaffold.get("error"):
        lines.append(_("  [脚手架] 无法检查：{0}").format(scaffold['error']))
        return lines
    lines += render_scaffold_groups(scaffold, details)
    for message in scaffold["decisions"]["errors"]:
        lines.append(_("  [脚手架] 决定文件有问题：{0}").format(message))
    if scaffold["decisions"]["conflict_copies"]:
        lines.append(_("  [脚手架] 同步服务留下了决定文件的冲突副本：")
                     + _("、").join(scaffold["decisions"]["conflict_copies"]) + _("（合并到 check-decisions.json 后删除）"))
    if not scaffold["findings"] and not scaffold["decisions"]["errors"]:
        lines.append(_("  [脚手架] 与期望一致") + (_("（{0} 项已跳过）").format(len(scaffold['skipped'])) if scaffold["skipped"] else ""))
    lines += render_profile_notes(scaffold, show_extras)
    skipped = [*scaffold["skipped"], *report.get("machine", {}).get("skipped", [])]
    if show_skipped:
        for item in skipped:
            decision = item["decision"]
            lines.append(_("  [已跳过·{0}] {1}：{2}  {3}").format(decision['decision'], item['id'], decision.get('reason') or _('（未写理由）'), decision.get('decided_at', '')))
        if not skipped:
            lines.append(_("  没有被跳过的项。"))
    elif skipped:
        lines.append(_("  （另有 {0} 项已被你跳过：check --show-skipped 查看）").format(len(skipped)))
    return lines


def render_machine(report: dict, *, details: bool = False) -> list[str]:
    lines = []
    findings = report.get("machine", {}).get("findings", [])
    head = next((item for item in findings if item["id"] == "local:sync-folder"), None)
    local = [item for item in findings if item["id"].startswith("local:real:")]
    if head and local and not details:
        lines.append(_("  [本机] {0}，连同 {1} 个本机专属目录：{2}\n      处理：agenthelm local-only check（逐项信息：check --details）").format(
            head["title"], len(local), _("、").join(f"{item['id'].split(':', 2)[-1]} (ID {item['id']})" for item in local)))
        findings = [item for item in findings if item is not head and item not in local]
    for item in findings:
        lines.append(_("  [本机] {0}：{1}\n      影响：{2}\n      处理：{3}\n      ID {4}（只记在这台机器上；fix --skip {5} --reason …）").format(item['title'], item['reason'], item['impact'], item['next'], item['id'], item['id']))
    return lines


def migration_language_note(entries: list[dict]) -> str | None:
    """Historical release declarations are source data; warn when English notes are unavailable."""
    if resolve_language() == "en" and any(re.search(r"[\u4e00-\u9fff]", str(item.get("summary", ""))) for item in entries):
        return _("迁移说明目前仅有中文；界面语言不改变历史发布声明。")
    return None


def render_install_state(state: dict) -> list[str]:
    """The install-state diagnosis at the head of ``check``: a conclusion first, then the next command and its reach."""
    clients = state.get("clients") or {}
    if not clients:
        return []
    lines = [_("安装状态：")]
    for name, diag in clients.items():
        label = _(UNKNOWN_STATE_LABEL) if "read_failure" in diag else _(STATE_LABELS[diag["state"]])
        if diag["state"] == "marketplace" and diag.get("sub_status"):
            label += "·" + {"current": _("最新"), "behind": _("落后"), "ahead": _("高于云端"), "unknown": _("版本未知")}[diag["sub_status"]]
        lines.append(f"  [{display_name(name)}·{label}] {diag['summary']}")
        pin = diag.get("market_pin")
        if pin and pin.get("reason") == "marketplace-tag-behind":
            from agenthelm_marketplace import describe

            lines.extend([f"      {describe(pin)}", f"      {pin['next']}"])
        for conflict in diag["conflicts"]:
            for record in [r for r in diag["installs"] if r["plugin"] == conflict["plugin"]]:
                lines.append(_("      {0} {1}：{2} {3}（{4}）").format(
                    record["plugin"], _("旧方式安装") if record["kind"] == "legacy" else _origin_text(record),
                    record.get("version"), record["path"], record["scope"] or "-"))
        if diag["next_command"]:
            lines.append(_("      下一步（预览）：{0}").format(diag["next_command"]))
            lines.append(f"      {diag['modifies_note']}")
        if diag["recovery"]:
            lines.append(_("      原件恢复位置：{0}").format(diag["recovery"]))
    return lines


def render_opinion_migrate(findings: list[dict]) -> list[str]:
    lines = []
    for item in findings:
        if item["status"] == "preview":
            target = item.get("target") or {}
            ids = [str(update.get("id")) for update in item.get("updates") or [] if update.get("id")]
            line = _("  [Opinion·可迁移] 该项目的 opinion 有可迁移到标签按需加载的内容：目标 {0}（schema {1}）").format(
                target.get("profile"), target.get("schema_version"))
            if item.get("updates"):
                line += _("，{0} 项更新").format(len(item["updates"]))
                if ids:
                    line += _("（") + _("、").join(ids[:3]) + (_("等") if len(ids) > 3 else "") + _("）")
            if item.get("inbox_incomplete"):
                line += _("，{0} 条收件箱记录未完成").format(item["inbox_incomplete"])
            lines.append(line + _("\n      查看迁移预览（只读）：{0}\n      确认后再执行；不迁移则保持原样，不影响现有行为。").format(item["command"]))
        elif item.get("reason") == "manual-edit-conflict":
            lines.append(_("  [Opinion·可迁移] 迁移预览发现手工改动与迁移冲突，需要你先处理 OPINION.md 的改动。\n      查看详情（只读）：{0}").format(item["command"]))
        elif item.get("reason") == "catalog-conflict":
            lines.append(_("  [Opinion·可迁移] 迁移预览发现公开 catalog 与 Profile 记录的来源不一致，暂时无法迁移。\n      查看详情（只读）：{0}").format(item["command"]))
    return lines


def render_text(report: dict, *, show_skipped: bool = False, details: bool = False, show_extras: bool = False) -> str:
    lines = []
    origin = report["latest"]["source"]
    lines.append(origin_line(origin))
    note = migration_language_note([step for item in report["plugins"] for step in item.get("steps", []) if step.get("breaking")])
    if note:
        lines.append(note)
    clients = report.get("clients") or {}
    if clients.get("selected"):
        lines.append(_("只处理所选客户端：{0}").format(_("、").join(display_name(name) for name in clients["selected"])))
    for name in clients.get("ignored", []):
        shown = [item for item in report.get("ignored_plugins", []) if item["client"] == name]
        lines.append(_("  [已忽略] {0}（用户配置 ignored_clients；不参与检查与更新）").format(display_name(name)))
        if show_skipped:
            for item in shown:
                lines.append(_("      {0} {1} → {2}（未检查）").format(item["plugin"], item.get("version"), item.get("latest")))
    notice = capability_notice(report.get("capabilities") or [])
    if notice:
        lines.append(notice)
    lines += render_install_state(report.get("install_state") or {})
    if not report["plugins"]:
        lines.append(_("未发现已安装的 agenthelm 插件。"))
    shown_breaking: dict[tuple[str, str], str] = {}  # (plugin, target version) -> client whose line carries the notes
    for item in report["plugins"]:
        label = {"behind": _("可更新"), "current": _("最新"), "ahead": _("高于云端"), "unknown": _("版本未知"),
                 "legacy": _("旧方式安装，待迁移"), "dev": _("开发版/本地安装，不会被 update / migrate 改动")}[item["status"]]
        if item["status"] == "legacy":
            lines.append(_("  [旧方式] {0} {1}  {2}").format(item['plugin'], item.get('version'), label))
            continue
        if item["status"] == "dev":
            lines.append(_("  [{0}] {1} {2}  {3}（{4}）").format(item['client'], item['plugin'], item.get('version'), label, item['path']))
            continue
        if item.get("unavailable"):
            label = _("不可用（需 --source 本地源，不计入“可更新”）")
        line = f"  [{item['client']}] {item['plugin']} {item.get('version')} → {item.get('latest')}  {label}"
        if item["status"] == "behind":
            kinds = {"code": _("代码"), "content": _("仅模板/样例"), "both": _("代码与模板")}
            if item["change_kinds"]:
                line += _("（") + _("、").join(kinds[kind] for kind in item["change_kinds"]) + _("）")
            if item["breaking"]:
                line += _("（含不兼容变更）")
            for step in item["steps"]:
                if step.get("gap"):  # the notes outside the window are unavailable: possibly incompatible, say so once per client
                    line += "\n      " + str(step.get("summary") or window_gap_step(step["to"])["summary"])
                    continue
                if step.get("breaking"):
                    key = (item["plugin"], str(step["to"]))
                    if key in shown_breaking:  # same plugin, same step: print the notes once, on the first client
                        line += _("\n      {0} 不兼容：同上（见 {1}）").format(step['to'], shown_breaking[key])
                        continue
                    shown_breaking[key] = item["client"]
                    if step.get("summary"):
                        line += _("\n      {0} 不兼容：{1}").format(step['to'], step['summary'])
                    else:  # an index entry outside the latest.json window carries no summary
                        line += _("\n      {0} 不兼容").format(step['to'])
                    line += "".join(f"\n        - {action}" for action in step.get("actions") or [])
            client_state = report.get("install_state", {}).get("clients", {}).get(item["client"], {})
            pinned = (client_state.get("market_pin") or {}).get("reason") == "marketplace-tag-behind"
            hint = None if pinned else update_hint(item["client"])
            if item.get("unavailable"):
                line += _("\n      {0}\n      有本地仓库时：{1} update --source <本地仓库>；不使用 Cursor 时：{1} config ignore-client cursor --apply").format(
                    item["unavailable"], CLI)
            elif hint:
                line += _("\n      更新：{0}").format(hint.format(plugin=item['plugin']))
        lines.append(line)
    for item in report["content"]:
        if item.get("pack") is None:
            lines.append(_("  内容锁：{0}").format(item.get('error')))
            continue
        label = {"current": _("最新"), "update-available": _("可更新（本地未改动）"),
                 "conflict": _("可更新（本地有改动，更新时逐文件确认）"), "unknown": _("云端未列出")}[item["status"]]
        line = _("  [内容] {0} {1} → {2}  {3}").format(item['pack'], item['version'], item.get('latest'), label)
        if item["locally_changed"]:
            line += _("\n      本地已改动：") + _("、").join(item["locally_changed"])
        lines.append(line)
    for item in report["opinion"]:
        if item["status"] == "update-available":
            refs = _("；").join(f"{update['current']} → {update['available'][-1]}" for update in item["updates"])
            lines.append(_("  [Opinion] 有新版本：{0}（用 opinion-manager 预览后确认）").format(refs))
        elif item["status"] in {"error", "unknown"}:
            lines.append(f"  [Opinion] {item.get('error')}")
    lines += render_opinion_migrate(report.get("opinion_migrate") or [])
    lines += render_scaffold(report, show_skipped, details, show_extras)
    lines += render_machine(report, details=details)
    if report.get("inventory_hint"):
        lines.append(_("  [整理] 有 {0} 组重复的 Skill / MCP：{1} inventory 查看，{1} dedupe 处置，{1} relocate 迁移到其他客户端或作用域。").format(
            report["inventory_hint"]["duplicate_groups"], CLI))
    lines += [_("  [语言] {0}").format(hint) for hint in (report.get("language") or {}).get("hints", [])]
    if not report["plugins"]:
        lines.append(_("运行 `{0} install` 预览安装。").format(CLI))
    else:
        if any(item["status"] == "legacy" for item in report["plugins"]):
            lines.append(_("旧方式安装可用 `{0}` 预览迁移。").format(update_hint('legacy')))
        if report["summary"].get("legacy_other_clients"):
            lines.append(_("其中 {0} 个旧方式安装不属于所选客户端（或无法判断归属），已列出但未计入“是否最新”。").format(
                report["summary"]["legacy_other_clients"]))
        unknown = report["summary"].get("plugins_unavailable") or 0
        # An unavailable plugin is behind the cloud version but has no release to install from: its state is unknown.
        lines.append(one_line(report) or (_("{0} 个插件缺少发布信息，无法判断是否已是最新（见上）。").format(unknown)
                                          if unknown else _("全部为最新。")))
    if "diagnostics" in report:
        import agenthelm_diagnostics

        lines += agenthelm_diagnostics.render(report, INFORMATIONAL_ISSUES)
    return "\n".join(lines) + "\n"


def notice_due(env: Env, message: str) -> bool:
    """Show the same notice at most once per day."""
    state_file = env.cache_dir / "last_notice.json"
    digest = hashlib.sha256(message.encode("utf-8")).hexdigest()
    try:
        state = read_json(state_file)
        if state.get("digest") == digest and time.time() - state.get("at", 0) < CACHE_TTL_SECONDS:
            return False
    except (OSError, ValueError, AttributeError):
        pass
    try:
        write_json_atomic(state_file, {"digest": digest, "at": time.time()})
    except OSError:
        pass
    return True


# ---------------------------------------------------------------- last hook error (diagnosability)

HOOK_ERROR_LIMIT = 5
HOOK_ERROR_TEXT_CHARS = 160


def hook_error_file(env: Env) -> Path:
    return env.state_dir / "agenthelm" / "hook-errors.json"


def summarize_error(env: Env, error: BaseException | str) -> tuple[str, str]:
    """Exception type and a one-line, truncated message; the home directory is shortened to ``~``. Never user input."""
    kind = type(error).__name__ if isinstance(error, BaseException) else "Error"
    text = str(error) if error is not None else ""
    text = next((line.strip() for line in text.splitlines() if line.strip()), "")
    text = text.replace(str(env.home), "~")
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return kind, text[:HOOK_ERROR_TEXT_CHARS]


def record_hook_error(env: Env, hook_name: str, error: BaseException | str) -> None:
    """Remember the latest hook failures (newest last, at most HOOK_ERROR_LIMIT) in the user state dir.
    Hooks must stay silent, so every failure here is swallowed too."""
    try:
        kind, message = summarize_error(env, error)
        path = hook_error_file(env)
        try:
            data = read_json(path)
            entries = data.get("errors") if isinstance(data, dict) else []
            entries = [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else []
        except (OSError, ValueError):
            entries = []
        entries.append({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "hook": str(hook_name)[:40],
                        "type": kind[:60], "message": message})
        write_json_atomic(path, {"errors": entries[-HOOK_ERROR_LIMIT:]})
    except Exception:  # noqa: BLE001 - recording a failure must never itself fail a session
        pass


def read_hook_errors(env: Env) -> list[dict]:
    try:
        data = read_json(hook_error_file(env))
    except (OSError, ValueError):
        return []
    entries = data.get("errors") if isinstance(data, dict) else None
    return [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else []


def last_hook_error(env: Env) -> dict | None:
    """Stable shape for status/doctor JSON: {at, hook, type, message, count} or None."""
    entries = read_hook_errors(env)
    if not entries:
        return None
    last = entries[-1]
    return {"at": str(last.get("at", "")), "hook": str(last.get("hook", "")), "type": str(last.get("type", "")),
            "message": str(last.get("message", "")), "count": len(entries)}


def clear_hook_errors(env: Env) -> bool:
    try:
        hook_error_file(env).unlink()
        return True
    except OSError:
        return False


def hook(env: Env, project: Path | None, output: str, *, latest_source: str | None = None,
         offline: bool = False, clients: list[str] | None = None) -> int:
    """Session-start entry: silent unless something is behind; never fails the session."""
    if not update_check_enabled(env):
        return 0
    local_notice = capability_notice(capability_findings(env, project, clients))
    try:
        report = run_check(env, project, hook_mode=True, latest_source=latest_source, offline=offline, clients=clients)
    except Exception as exc:  # noqa: BLE001 - an update notice must never break a session
        record_hook_error(env, "update-check", exc)
        report = {}
    message = "\n".join(part for part in (one_line(report) if report else None, local_notice,
                                           (report.get("language") or {}).get("session_hint")) if part) or None
    if message is None or not notice_due(env, message):
        return 0
    if output == "claude-hook":
        print(json.dumps({"systemMessage": message, "hookSpecificOutput": {
            "hookEventName": "SessionStart", "additionalContext": message}}, ensure_ascii=False))
    else:
        print(message)
    return 0


# ---------------------------------------------------------------- install / update / migrate

CLIENTS = client_registry.default_ids()  # the default set, derived from the driver registry
CLIENT_CHOICES = (*client_registry.installable_ids(), "all")  # what ``--client`` accepts: the default set, opt-in clients, all


def github_slug(latest: dict) -> str:
    match = re.match(r"https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?$", str(latest.get("repository", "")))
    if not match:
        raise CheckError(_("latest.json 的 repository 不是 GitHub 仓库：{0}").format(latest.get('repository')))
    return match.group(1)


def detect_clients(env: Env, *, named: bool = False) -> list[str]:
    """Default-set clients whose declared detection evidence (executable or configuration directory) is present; with
    ``named`` also the other selectable clients this run named with ``--client`` (a client outside the default set is
    looked at only when asked for)."""
    return [driver["id"] for driver in client_registry.BUILTIN
            if (driver["capabilities"]["default_set"] or (named and driver["id"] in env.named_clients))
            and client_registry.detect(driver, env.home, env.get, lambda name: find_cli(env, name))["detected"]]


def _safe_extract(archive: Path, destination: Path) -> None:
    with tarfile.open(archive) as bundle:
        for member in bundle.getmembers():
            target = (destination / member.name).resolve()
            if destination.resolve() not in target.parents and target != destination.resolve():
                raise CheckError(_("发布包含越界路径：{0}").format(member.name))
            if not (member.isfile() or member.isdir()):
                raise CheckError(_("发布包含不支持的条目：{0}").format(member.name))
        try:
            bundle.extractall(destination, filter="data")  # noqa: S202 - members validated above
        except TypeError:  # Python without extraction filters
            bundle.extractall(destination)  # noqa: S202


def _plugin_versions(latest: dict) -> dict:
    return {name: item.get("version") for name, item in latest.get("plugins", {}).items()}


def github_release(latest: dict, timeout: float = FETCH_TIMEOUT_SECONDS) -> dict:
    """Release details straight from GitHub, used when latest.json came from the raw fallback.

    Accepted only when that tag ships exactly the plugin versions ``latest`` lists,
    the same rule the site applies before attaching a release.
    """
    try:
        slug = github_slug(latest)
        release = _fetch_json(f"https://github.com/{slug}/releases/latest/download/release.json", timeout)
        tagged = _fetch_json(f"https://raw.githubusercontent.com/{slug}/{release['tag']}/latest.json", timeout)
    except (OSError, ValueError, KeyError, TypeError, CheckError, urllib.error.URLError):
        return {}
    return release if _plugin_versions(tagged) == _plugin_versions(latest) else {}


def release_problem(release: dict) -> str | None:
    """Why the release cannot be downloaded (None when it can). The one rule behind Cursor's “unavailable”:
    ``update`` / ``install`` raise it as :class:`Unavailable`, ``check`` uses it to keep Cursor out of the “behind” count."""
    if release.get("tag") and release.get("tarball_sha256"):
        return None
    return _("云端 latest.json 没有发布 tag 与摘要；请用 --source 指定本地仓库")


def cursor_unavailable(latest: dict, source: Path | None = None, *, timeout: float = FETCH_TIMEOUT_SECONDS) -> str | None:
    """Why Cursor cannot be updated on this run (None when it can): the same decision :func:`release_source` makes.

    A local ``--source`` is always usable (it is validated when the update runs); otherwise the release needs a tag
    and a digest, from latest.json or, failing that, from GitHub."""
    if source is not None:
        return None
    return release_problem(latest.get("release") or github_release(latest, timeout))


def release_source(latest: dict, workdir: Path, source: Path | None = None) -> Path:
    """A directory with plugins/<name>: a local checkout, or the tagged release tarball."""
    if source is not None:
        root = source.expanduser().resolve()
        if not (root / "plugins").is_dir():
            raise CheckError(_("{0} 不含 plugins/ 目录").format(root))
        return root
    release = latest.get("release") or github_release(latest)
    tag, digest = release.get("tag"), release.get("tarball_sha256")
    problem = release_problem(release)
    if problem:
        raise Unavailable(problem)
    url = release.get("tarball_url") or f"https://github.com/{github_slug(latest)}/releases/download/{tag}/agenthelm-{tag}.tar.gz"
    archive = workdir / "release.tar.gz"
    request = urllib.request.Request(url, headers={"User-Agent": "agenthelm"})
    with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as handle:  # noqa: S310
        shutil.copyfileobj(response, handle)
    if sha256_file(archive) != digest:
        raise CheckError(_("发布包摘要不符：{0}").format(url))
    extracted = workdir / "release"
    extracted.mkdir()
    _safe_extract(archive, extracted)
    roots = [path for path in extracted.iterdir() if path.is_dir()]
    if len(roots) != 1 or not (roots[0] / "plugins").is_dir():
        raise CheckError(_("发布包结构不符合预期"))
    # Validate every advertised plugin before the first installation writes to the
    # client's directory. A valid digest alone does not guarantee the advertised BOM.
    for name, expected in _plugin_versions(latest).items():
        plugin = roots[0] / "plugins" / name
        try:
            identity = read_json(plugin / "plugin.json").get("name")
        except (OSError, ValueError, AttributeError):
            identity = None
        if identity != name:
            raise CheckError(_("发布包里的 {0} 身份为 {1}，与发布清单不符；没有改动客户端安装").format(
                name, identity or "?"))
        actual = _manifest_version(plugin)
        if actual != expected:
            raise CheckError(_("发布包里的 {0} 版本为 {1}，发布清单要求 {2}；没有改动客户端安装").format(
                name, actual or "?", expected))
    return roots[0]


def _agent_pack_config():
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_config  # noqa: PLC0415 - shipped next to this file

    return agent_pack_config


@dataclass
class Step:
    """One planned action; ``command`` runs a client CLI, ``action`` runs in-process.

    ``verify`` lists the plugins whose installed version is read back before and after the step (``targets`` holds
    the version each is expected to reach); ``skipped`` marks a step that has nothing to do and why.
    """

    kind: str
    client: str | None
    description: str
    command: list[str] | None = None
    action: Any = None
    blocked: str | None = None
    verify: list[str] | None = None
    targets: dict[str, str | None] = field(default_factory=dict)
    scope: str | None = None
    skipped: str | None = None
    note: str | None = None
    untouched: bool = False  # an install the tool recognises but leaves alone (development / local)
    pinned: str | None = None  # the ref Claude's marketplace declaration is pinned to (updates only follow it)
    interactive: str | None = None  # the command asks the user for a confirmation (``trust-prompt``): it gets the terminal
    blocker: str | None = None  # machine-readable cause of ``blocked`` that the user has to resolve (not a missing CLI)
    next: str | None = None
    snapshot_root: Path | None = None
    market_pin: dict | None = None

    def view(self) -> dict:
        data = {"kind": self.kind, "client": self.client, "description": self.description}
        if self.command:
            data["command"] = " ".join(self.command)
        if self.blocked:
            data["blocked"] = self.blocked
        if self.blocker:
            data["blocker"] = self.blocker
            data["next"] = self.next
        if self.skipped:
            data["skipped"] = self.skipped
        if self.note:
            data["note"] = self.note
        if self.market_pin:
            data["market_pin"] = self.market_pin
        if self.untouched:
            data["untouched"] = True
        if self.interactive:
            data["interactive"] = self.interactive
        return data


def untouched_steps(env: Env, names: set[str], clients: list[str], kind: str = "update") -> list[Step]:
    """Steps that only say "this install is not touched": development / local installs of agenthelm plugins."""
    steps = []
    found = [item for item in installed_plugins(env, names) if item.get("dev")] + other_installs(env, names)
    for item in found:
        if item["client"] not in clients:
            continue
        source = item.get("marketplace")
        origin = _origin_text(_install_record(item))
        steps.append(Step(kind, item["client"], _("{0} {1} {2}（{3}：{4}）").format(
            display_name(item["client"]), item["plugin"], item.get("version") or "?", origin, item["path"]) + (f" [{source}]" if source else ""),
            skipped=_("不会改动：开发版/本地安装默认不被 update / migrate 改动；想纳入市场管理，请自行卸载这处安装后运行 `{0} install`").format(CLI),
            untouched=True))
    return steps


def known_cli_locations(env: Env, name: str) -> list[Path]:
    """Where a client's command line lives when it is not on PATH (GUI apps, per-user installs): the places its driver
    declares (``distribution.cli_locations``), else the usual per-user ones."""
    return client_registry.cli_locations(name, env.home)


def find_cli(env: Env, name: str) -> str | None:
    """A client's command line: ``AGENTHELM_<NAME>`` override, then PATH, then the usual app locations."""
    override = env.get(f"AGENTHELM_{name.upper()}")
    if override and os.access(override, os.X_OK):
        return override
    on_path = shutil.which(name, path=env.get("PATH") or "")
    if on_path:
        return on_path
    for candidate in known_cli_locations(env, name):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _step_command(env: Env, driver: dict, step: str, **values: str) -> tuple[list[str] | None, str | None]:
    """The command of a declared step (``{cli}`` resolved to the executable found, as ``_cli`` does) and why it cannot run;
    ``(None, None)`` when the driver declares no such step."""
    executable = driver["detect"]["executables"][0]
    found = find_cli(env, executable)
    argv = client_registry.expand_step(driver, step, cli=found or executable, **values)
    if argv is None:
        return None, None
    blocked = None if found else _("未找到 {0} 命令（已查 PATH 与常见安装位置；可用 AGENTHELM_{1} 指定）").format(executable, executable.upper())
    return argv, blocked


def installed_versions(env: Env, client: str | None, plugins: list[str], scope: str | None = None) -> dict[str, str | None]:
    """The version of each plugin installed in ``client`` right now (None: not installed or unreadable)."""
    found: dict[str, str | None] = {}
    for item in installed_plugins(env, set(plugins)):
        if item["client"] != client or (scope and item.get("scope") and item["scope"] != scope):
            continue
        kept = found.get(item["plugin"])
        if item["plugin"] not in found or (version_key(item.get("version") or "") or (0,)) > (version_key(kept or "") or (0,)):
            found[item["plugin"]] = item.get("version")
    return {plugin: found.get(plugin) for plugin in plugins}


def already_installed_reason(version: str | None, target: str | None) -> str:
    if version and target and is_newer(target, version):
        return _("已安装 {0}，云端是 {1}：install 不会升级已安装的插件，请用 `{2} update`").format(version, target, CLI)
    if version and target and is_newer(version, target):
        return _("已安装 {0}（高于云端的 {1}）：install 不会改动已安装的插件").format(version, target)
    return _("已安装 {0}，已是最新：install 不会改动已安装的插件").format(version)


def install_steps(env: Env, latest: dict, clients: list[str], plugins: list[str], source: Path | None,
                  home: Path, marketplace_source: str | None = None) -> list[Step]:
    slug = marketplace_source or github_slug(latest)
    targets = {plugin: latest.get("plugins", {}).get(plugin, {}).get("version") for plugin in plugins}
    steps: list[Step] = []
    foreign = {(item["client"], item["plugin"]) for item in other_installs(env, set(plugins))}
    for client in clients:
        driver = client_registry.get(client)
        present = installed_versions(env, client, plugins)
        kind = client_registry.distribution_type(driver)
        if kind == "marketplace-cli" and client_registry.source_kind(driver) == "bundle-dir":
            for index, plugin in enumerate(plugins):  # the client takes a plugin directory: one command (and one confirmation) per plugin
                steps.append(bundle_dir_step(env, driver, plugin, latest, source, replace=False, target=targets[plugin],
                                             skipped=already_installed_reason(present[plugin], targets[plugin]) if present[plugin] else None,
                                             first=index == 0))
                if client in env.cli_read_failures:  # the step is what the user asked for; whether it is needed is not known
                    steps[-1].note = unknown_install_note(client, env.cli_read_failures[client])
        elif kind == "marketplace-cli":
            name = display_name(client)
            command, blocked = _step_command(env, driver, "add_source", slug=slug, marketplace=MARKETPLACE)
            if command:
                steps.append(Step("install", client, _("{0} 添加 agenthelm 市场（{1}）").format(name, slug), command, blocked=blocked))
            for plugin in plugins:
                command, blocked = _step_command(env, driver, "install", plugin=plugin, marketplace=MARKETPLACE)
                keep_foreign = (client, plugin) in foreign and not present[plugin]  # nothing runs, so a missing CLI is irrelevant
                steps.append(Step("install", client, _("{0} 安装 {1}").format(name, plugin), command,
                                  blocked=None if keep_foreign else blocked,
                                  verify=[plugin], targets={plugin: targets[plugin]},
                                  skipped=(already_installed_reason(present[plugin], targets[plugin]) if present[plugin] else
                                           _("不会改动：已有来自其他市场的开发版/本地安装，不再重复安装（想改用 agenthelm 市场，请自行卸载后重试）")
                                           if (client, plugin) in foreign else None),
                                  untouched=keep_foreign))
        elif kind == "directory-dropin":
            steps.append(dropin_step(driver, latest, plugins, source, home, _("安装"), env=env))
    return steps


def dropin_step(driver: dict, latest: dict, plugins: list[str], source: Path | None, home: Path, verb: str,
                env: Env | None = None) -> Step:
    """The step of a ``directory-dropin`` client: unpack each plugin of the release (or of a local checkout) into the
    client's plugin directory, backing up what it replaces."""
    client = driver["id"]

    def run(apply: bool, recovery_root: Path | None) -> list[dict]:
        config = _agent_pack_config()
        base = (recovery_root or home / ".agent-pack" / "recovery").expanduser().resolve()
        with tempfile.TemporaryDirectory(prefix="agenthelm-") as temporary:
            root = release_source(latest, Path(temporary), source)
            results = []
            for plugin in plugins:
                before = set(base.glob(f"*-{client}-{plugin}")) if apply and base.is_dir() else set()
                outcome = config.install_plugin(root / "plugins" / plugin, client, home=home, apply=apply,
                                                replace=True, recovery_root=recovery_root)
                replaced = any(op.get("action") == "replace-plugin" for op in outcome.get("operations", []))
                if replaced and not apply:  # the timestamp is fixed when the replacement runs
                    outcome["backup"] = {"plugin": plugin, "path": str(base / f"<{_('时间戳')}>-{client}-{plugin}" / "replaced-plugin" / plugin),
                                         "planned": True}
                elif replaced:
                    moved = sorted(set(base.glob(f"*-{client}-{plugin}")) - before)
                    if moved:
                        outcome["backup"] = {"plugin": plugin, "path": str(moved[-1] / "replaced-plugin" / plugin), "planned": False}
                results.append(outcome)
            return results
    note = None
    if env is not None:
        present = {plugin: version for plugin, version in installed_versions(env, client, plugins).items() if version}
        if present:
            note = _("已安装 {0}；会用发布包里的版本覆盖它们").format(
                _("、").join(f"{plugin} {version}" for plugin, version in present.items()))
    return Step("install", client, step_description(client, "describe_dropin", N_("{0} {1} {2} 到它的插件目录"),
                                                    verb, _('、').join(plugins)),
                action=run, verify=list(plugins),
                targets={plugin: latest.get("plugins", {}).get(plugin, {}).get("version") for plugin in plugins}, note=note)


def _inherited_streams() -> dict:
    """What a command that talks to the user gets: stdin is the user's terminal (left alone), stderr as it is, stdout sent to
    stderr so a ``--output json`` payload on stdout stays parseable; where stderr has no file descriptor, all are inherited."""
    try:
        sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return {}
    return {"stdout": sys.stderr}


def bundle_dir_step(env: Env, driver: dict, plugin: str, latest: dict, source: Path | None, *, replace: bool,
                    target: str | None, skipped: str | None = None, enabled: bool | None = None, first: bool = True) -> Step:
    """The step of a ``bundle-dir`` client: its declared ``install`` command is given the plugin's directory from the
    release (or from a local checkout). ``replace`` (an update) first runs the declared ``uninstall``, because the client has
    no update command for a directory. When the driver declares ``interactive: trust-prompt`` the command asks the user
    for a confirmation: ``--apply`` hands it the user's terminal and nothing else; this tool does not answer, forward or
    bypass the question (design decision D-K6), and with no terminal it does not start the command. The deprecation note of
    a deprecated client is said once per command: ``first`` is False for the later steps of the same client."""
    client = driver["id"]
    name = display_name(client)
    executable = driver["detect"]["executables"][0]
    found = find_cli(env, executable)
    shown = str(source / "plugins" / plugin) if source is not None else f"<{_('发布包')}>/plugins/{plugin}"
    install = client_registry.expand_step(driver, "install", cli=found or executable, plugin=plugin, source_dir=shown)
    uninstall = client_registry.expand_step(driver, "uninstall", cli=found or executable, plugin=plugin) if replace else None
    # A client that forgets the plugin's enabled state on uninstall and declares a ``disable`` step gets the state it
    # reported before the update restored afterwards (design D-K10): a plugin that was disabled is disabled again.
    restore = (client_registry.expand_step(driver, "disable", cli=found or executable, plugin=plugin)
               if uninstall and enabled is False else None)
    losing = bool(uninstall and client_registry.expand_step(driver, "disable", cli="x", plugin="x"))
    asks = client_registry.interactive(driver) != "none"
    required = client_registry.required_files(driver)
    unshipped = [item["path"] for item in driver.get("content", {}).get("companions", []) if not item.get("shipped", True)]
    blocked = None if found else _("未找到 {0} 命令（已查 PATH 与常见安装位置；可用 AGENTHELM_{1} 指定）").format(executable, executable.upper())
    blocker = None
    if blocked is None and source is None and unshipped and not skipped:
        blocked = _("{0} 要求插件目录里有 {1}，而发布包没有随包提供它，{0} 会拒绝这个目录；用 --source <本地检出> 指向带有该文件的目录。").format(
            name, _("、").join(unshipped))
        blocker = "companion-not-shipped"
    child_env = env.child_environment()

    def run(apply: bool, _recovery_root: Path | None) -> dict:
        with tempfile.TemporaryDirectory(prefix="agenthelm-") as temporary:
            root = release_source(latest, Path(temporary), source)
            directory = root / "plugins" / plugin
            missing = [path for path in required if not (directory / path).is_file()]
            if missing:
                raise CheckError(_("{0} 的 {1} 目录里没有 {2}：{0} 不会接受这个目录。").format(name, f"plugins/{plugin}", _("、").join(missing)))
            command = client_registry.expand_step(driver, "install", cli=found or executable, plugin=plugin, source_dir=str(directory))
            outcome: dict = {"checked": list(required), "interactive": asks}
            if not apply:
                return outcome
            if asks and not sys.stdin.isatty():
                raise CheckError(_("{0} 的安装命令会向你索取确认，需要在交互式终端里运行；当前标准输入不是终端，没有启动命令。"
                             "请在终端里重新运行这条命令。").format(name))
            if uninstall:
                done = subprocess.run(uninstall, capture_output=True, text=True, check=False, env=child_env)
                if done.returncode != 0:
                    raise CheckError(_("卸载旧版失败（退出码 {0}）：{1}").format(done.returncode, tail_lines(done.stderr or done.stdout)))
            if asks:  # the user's terminal, not captured: the question and the answer stay between the user and the client
                done = subprocess.run(command, check=False, env=child_env, **_inherited_streams())
                outcome["terminal"] = "inherited"
            else:
                done = subprocess.run(command, capture_output=True, text=True, check=False, env=child_env)
                outcome["output"] = (done.stdout + done.stderr).strip()[-600:]
            outcome["exit_code"] = done.returncode
            if done.returncode != 0:
                detail = _("；未确认：用户拒绝确认时该命令的退出码") if asks else ""
                raise CheckError(_("命令退出码 {0}{1}").format(done.returncode, detail))
            if restore:
                again = subprocess.run(restore, capture_output=True, text=True, check=False, env=child_env)
                outcome["restored_disabled"] = again.returncode == 0
                if again.returncode != 0:
                    raise CheckError(_("重装成功，但恢复停用状态失败（退出码 {0}）：{1}").format(
                        again.returncode, tail_lines(again.stderr or again.stdout)))
            return outcome

    notes = [deprecation_note(client) if first else None]
    if asks:
        notes.append(_("该命令会向你索取确认：--apply 时它直接使用你的终端，请在终端里自己回答；agenthelm 不会代答、转发或绕过确认。"
                       "是否安装成功以读回的版本为准（未确认：拒绝确认时的退出码与输出）。"))
    if uninstall and asks:
        notes.append(_("更新是先卸载再安装：若在确认处拒绝，该插件会处于未安装状态，重新运行 install 即可（未确认：卸载本身是否也要确认）。"))
    if losing:
        notes.append(_("没有 plugin update 命令，更新是先卸载再重装：已有的启用状态会丢失，重装后按卸载前读回的状态恢复"
                       "（原先是停用的会再执行一次停用）；若中途失败，该插件可能处于未安装状态，重新运行 install 即可。"))
    verb = _("更新 {0} → {1}").format(plugin, target) if replace else _("安装 {0}").format(plugin)
    return Step("update" if replace else "install", client, f"{name} {verb}",
                [*uninstall, "&&", *install] if uninstall else install, action=run, blocked=blocked, blocker=blocker,
                verify=[plugin], targets={plugin: target}, skipped=skipped,
                note=" ".join(note for note in notes if note) or None, interactive="trust-prompt" if asks else None)


def market_pin_sync(env: Env, report: dict, project: Path | None, only: str | None) -> dict | None:
    """A1: the market problem (a declaration of the marketplace that disagrees with the registered one) that would make a
    market-pinning client's update steps fail, found before anything runs."""
    pinning = client_registry.ids_with("market_pin")
    if only not in (None, "plugins") or not any(item["status"] == "behind" and item["client"] in pinning
                                                 for item in report["plugins"]):
        return None
    return market_sync_problem(env, declared_marketplaces(env, project))


def pin_market_ref_advice(latest: dict) -> str:
    """A9: pin Codex's agenthelm marketplace to the release. ``--ref`` and ``owner/repo@ref`` are in the Codex plugin docs
    (developers.openai.com/codex/plugins/build); whether ``add`` replaces an existing same-named market is unconfirmed."""
    try:
        slug = github_slug(latest)
    except CheckError:
        return _("用 codex plugin marketplace list 核对市场，详见 agent-pack/references/marketplace-pin.md")
    tag = release_tag(latest)
    if not re.fullmatch(r"[a-zA-Z0-9][\w.-]*/[a-zA-Z0-9][\w.-]*", slug) or not re.fullmatch(
            r"v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", tag or ""):
        return _("用 codex plugin marketplace list 核对市场，详见 agent-pack/references/marketplace-pin.md")
    return _("先用 codex plugin marketplace list 核对来源。仅在尚未添加市场时使用 codex plugin marketplace add {0} --ref {1}。"
             "已有市场请先核对本机帮助与备份，详见 agent-pack/references/marketplace-pin.md。").format(slug, tag)


def update_steps(env: Env, report: dict, project: Path | None, source: Path | None, home: Path,
                 accept: list[str], keep: list[str], recovery_dir: Path | None,
                 only: str | None, *, content_flags: list[str] | None = None) -> list[Step]:
    latest = report["_latest"]
    steps: list[Step] = []
    behind = [item for item in report["plugins"] if item["status"] == "behind"]
    if only in (None, "plugins"):
        for driver in client_registry.BUILTIN:
            mine = [item for item in behind if item["client"] == driver["id"]]
            kind = client_registry.distribution_type(driver)
            if not mine:
                continue
            if kind == "marketplace-cli" and driver["capabilities"].get("marketplace_update"):
                steps += marketplace_update_steps(env, report, driver, mine)
            elif kind == "marketplace-cli" and client_registry.source_kind(driver) == "bundle-dir":
                steps += [bundle_dir_step(env, driver, item["plugin"], latest, source, replace=True, target=item["latest"],
                                          enabled=item.get("enabled"), first=index == 0) for index, item in enumerate(mine)]
            elif kind == "directory-dropin":
                cursor = sorted({item["plugin"] for item in mine})
                steps.append(dropin_step(driver, latest, cursor, source, home, _("更新"), env=env))
                steps[-1].targets = {item["plugin"]: item["latest"] for item in mine}
    if only in (None, "plugins"):
        steps += untouched_steps(env, set(latest.get("plugins", {})), list((report.get("install_state") or {}).get("clients", {})))
    if only in (None, "content") and project is not None:
        # 用户点名了文件（--merge / --diff / --keep …）时，即使内容锁的版本已是最新（例如先 --keep 过，锁已升到新版）
        # 也要把这些文件交给 refresh 处理；否则 --keep 之后再 --merge 只会得到“没有需要更新的内容”。
        named = bool(accept or keep or content_flags)
        for item in report["content"]:
            if item.get("status") not in {"update-available", "conflict"} and not (named and item.get("status") in {"current", "unknown"}):
                continue
            steps.append(content_step(env, item, report, project, accept, keep, recovery_dir, content_flags=content_flags))
    return steps


def marketplace_update_steps(env: Env, report: dict, driver: dict, behind: list[dict]) -> list[Step]:
    """Update steps of a ``marketplace-cli`` client from its declared steps. With a per-plugin ``update`` step the market is
    refreshed first and each plugin updated on its own (in the scope it is installed in); with only ``update_source`` that
    one command upgrades the market and every installed plugin. A client that pins the marketplace reads the pin from
    the install state and the market problem found before anything runs."""
    client = driver["id"]
    latest = report["_latest"]
    pinning = bool(driver["capabilities"].get("market_pin"))
    command, blocked = _step_command(env, driver, "update_source", marketplace=MARKETPLACE)
    pin = ((report.get("install_state") or {}).get("clients", {}).get(client) or {}).get("market_conflict") if pinning else None
    pinned = str(pin["ref"]) if pin and pin.get("reason") == "pinned" and pin.get("ref") else None
    note = None
    if pinned:
        newest = max((entry["latest"] for entry in behind if entry.get("latest")),
                     key=lambda text: version_key(text) or (0,), default="?")
        note = _("提示：Claude 的 settings 把 agenthelm 市场固定在 {0}，更新只会跟随这个 ref，版本可能不会变（插件最新版本 {1}）。"
                 "要让它跟随新版本：把 settings.json 里 agenthelm 市场声明的 ref 改成目标 tag，或去掉 ref 跟随 main（agenthelm 不会替你改 settings.json）。"
                 ).format(pinned, newest)
        if release_tag(latest):
            note = _join_sentences(note, _("目标 tag：{0}。").format(release_tag(latest)))
        else:
            note = _join_sentences(note, _("目标版本未知：latest.json 没有 release.tag，无法判断这个 ref 是否已经是目标版本。"))
    sync = report.get("market_sync") if pinning else None
    block = dict(blocked=sync["reason"], blocker="market-not-synced", next=sync["next"]) if sync else {}
    refresh = step_description(client, "describe_update_source", N_("{0} 刷新 agenthelm 市场"))
    if client_registry.expand_step(driver, "update") is None:  # one command updates the market and every plugin in it
        from agenthelm_marketplace import describe, uses_marketplace_snapshot

        root = client_registry.config_dir(driver, env.home, env.get) if uses_marketplace_snapshot(client) else None
        market_pin = report.get("install_state", {}).get("clients", {}).get(client, {}).get("market_pin") if root else None
        if market_pin:
            note = _join_sentences(describe(market_pin), market_pin["next"])
        return [Step("update", client, refresh, command, blocked=blocked, note=note,
                     snapshot_root=root, market_pin=market_pin,
                     verify=sorted({item["plugin"] for item in behind}),
                     targets={item["plugin"]: item["latest"] for item in behind})]
    steps = [Step("update", client, refresh, command, **{"blocked": blocked, **block}, note=note, pinned=pinned)]
    flag = client_registry.distribution(driver).get("scope_flag")
    for item in behind:
        extra = [flag, item["scope"]] if flag and item.get("scope") and item["scope"] != "user" else []
        command, blocked = _step_command(env, driver, "update", plugin=item["plugin"], marketplace=MARKETPLACE)
        steps.append(Step("update", client, step_description(client, "describe_update", N_("{0} 更新 {1} → {2}"),
                                                             item['plugin'], item['latest']),
                          [*command, *extra], verify=[item["plugin"]], **{"blocked": blocked, **block},
                          targets={item["plugin"]: item["latest"]}, scope=item.get("scope"), pinned=pinned))
    return steps


def content_companion(env: Env, report: dict) -> tuple[Path | None, list[dict]]:
    """Use the same client selection for planning and execution, retaining an independent runtime sibling."""
    installed = installed_plugins(env, {"agents-init"})
    selection = report.get("clients") or select_clients(env, None)
    selected = selection.get("selected") or selection.get("explicit")
    excluded = set(selection.get("ignored") or []) | set(selection.get("excluded") or [])
    available = []
    for entry in installed:
        owner = legacy_owner(env, entry) if entry["client"] == "legacy" else entry["client"]
        if owner is None or (owner not in excluded and (not selected or owner in selected)):
            available.append(entry)
    # A sibling can itself be an ignored client install (e.g. Cursor's plugins/local).
    # Only independent runtime siblings bypass client selection.
    excluded_paths = {Path(entry["path"]) for entry in installed} - {Path(entry["path"]) for entry in available}
    required = (report.get("_latest") or {}).get("plugins", {}).get("agents-init", {}).get("version")
    # A copy older than the release needs must not veto a current one in a later layer (#48).
    allowed = {name for name in client_registry.all_ids()
               if name not in excluded and (not selected or name in selected)}
    return locate_companion("agents-init", available, excluded=excluded_paths, env=env, minimum=required,
                            clients=allowed), available


def _runtime_latest_option(env: Env, version: str | None) -> str:
    runtime = runtime_for_report()
    return runtime.latest_option(version, env.get(ENV_LATEST)) if runtime else ""


def content_step(env: Env, item: dict, report: dict, project: Path, accept: list[str], keep: list[str],
                 recovery_dir: Path | None, *, content_flags: list[str] | None = None) -> Step:
    if item["plugin"] != "agents-init":
        return Step("content", None, _("{0}：没有可用的刷新工具").format(item['pack']), blocked="unsupported")
    # Use the same newest available copy that actually runs refresh. A stale copy in
    # another client (including an unavailable Cursor install) must not veto it.
    manager, installed = content_companion(env, report)
    required = report["_latest"].get("plugins", {}).get("agents-init", {}).get("version")
    current = _manifest_version(manager) if manager is not None else None
    stale = bool(manager is not None and required and (not current or is_newer(required, current)))
    description = _("重新渲染 {0} {1} → {2}").format(item['pack'], item['version'], item['latest']) \
        if item.get("status") in {"update-available", "conflict"} else _("按当前模板处理指定的文件：{0} {1}").format(item['pack'], item['version'])

    def run(apply: bool, _recovery_root: Path | None) -> dict:
        manager, _installed = content_companion(env, report)
        if manager is None:
            raise CheckError(_("未找到已安装的 agents-init"))
        command = [sys.executable, str(manager / "skills/agents-init/scripts/init_project.py"),
                   "--project", str(project), "--mode", "refresh", "--output", "json"]
        for path in accept:
            command += ["--accept", path]
        for path in keep:
            command += ["--keep", path]
        command += content_flags or []  # --append / --confirm-discard / --diff
        if recovery_dir is not None:
            command += ["--recovery-dir", str(recovery_dir)]
        if apply:
            command.append("--apply")
        completed = subprocess.run(command, capture_output=True, text=True, check=False,
                                   env=env.child_environment())
        try:
            outcome = json.loads(completed.stdout)
        except ValueError as exc:
            raise CheckError((completed.stderr or completed.stdout).strip()[:300]) from exc
        if completed.returncode not in (0, 1) and isinstance(outcome, dict) and outcome.get("error"):
            # Exit 1 is a normal "blocked, choose per file"; anything else (e.g. no usable backup folder) is a failure.
            raise CheckError(str(outcome["error"]))
        if isinstance(outcome, dict) and not apply:
            replacing = [item["path"] for item in outcome.get("files", []) if item.get("action") == "replace"]
            if replacing:  # the timestamp is fixed when the refresh runs; --recovery-dir names the exact folder
                outcome["backup"] = {"files": replacing, "planned": True, "exact": recovery_dir is not None, "path": str(
                    recovery_dir or env.home / ".agent-pack" / "recovery" / f"<{_('时间戳')}>-agenthelm-content")}
        return outcome

    blocked, advice, note = None, None, None
    older = [entry for entry in report["plugins"]
             if entry["plugin"] == "agents-init" and entry["status"] in {"behind", "unavailable"}]
    if stale:
        owner = next((entry["client"] for entry in installed if Path(entry["path"]) == manager), None)
        client = CLIENT_NAMES.get(owner, _("随运行时提供的副本"))
        updatable = [entry["client"] for entry in installed if client_registry.supports(entry["client"], "marketplace_update")]
        update_client = owner if owner in updatable else next(iter(updatable), None)
        advice = (f"{CLI} update --only plugins --client {update_client}" if update_client
                  else f"{CLI} runtime update{_runtime_latest_option(env, required)} --apply")
        blocked = _("先更新 agents-init：实际选用 {0} {1}（{2}），需要 {3}；下一步：{4}").format(
            client, current or "?", manager, required, advice)
    elif older:
        copies = _("、").join(f"{CLIENT_NAMES.get(entry['client'], entry['client'])} {entry.get('version') or '?'}"
                              for entry in older)
        chosen = set((report.get("clients") or {}).get("selected") or [])
        if chosen and all(entry["client"] in chosen for entry in older):  # the user picked these clients: they are not "other"
            note = _("所选客户端的 agents-init 较旧：{0}；建议升级；内容刷新使用 {1}（{2}），不受这些副本阻塞。").format(
                copies, current or "?", manager)
        else:
            note = _("其他客户端的 agents-init 较旧：{0}；建议分别升级；内容刷新使用 {1}（{2}），不受这些副本阻塞。").format(
                copies, current or "?", manager)
    return Step("content", None, description, action=run, blocked=blocked, note=note,
                blocker="outdated-agents-init" if stale else None, next=advice)


STDERR_LINES = 20

# Failure texts the client CLIs are known to print: (pattern, what it means, what to do next).
KNOWN_FAILURES = (
    (re.compile(r"network source differs|differs from the one declared", re.I),
     N_("市场来源与 settings.json 里的声明不一致：Claude Code 要求这个市场名下的来源，与 settings 里 extraKnownMarketplaces 为它声明的来源一致。"),
     N_("把 --marketplace-source 改成与 ~/.claude/settings.json 里 extraKnownMarketplaces.agenthelm 声明相同的来源（含 ref），"
        "或先修改那处声明，再重试。")),
)


def explain_failure(stderr: str) -> tuple[str, str] | None:
    for pattern, reason, advice in KNOWN_FAILURES:
        if pattern.search(stderr):
            return _(reason), _(advice)
    return None


def tail_lines(text: str, limit: int = STDERR_LINES) -> str:
    lines = text.strip().splitlines()
    if len(lines) <= limit:
        return "\n".join(lines)
    return _("…（前面省略 {0} 行）").format(len(lines) - limit) + "\n" + "\n".join(lines[-limit:])


UNCHANGED_REASONS = {
    "market-entry-version-same": N_("该客户端的市场条目 version 没有变（Claude Code 只看市场条目的 version 判断是否有更新），或市场没有固定到这个版本"),
    "market-not-pinned-here": N_("该客户端的市场没有固定到此版本，或插件未随市场刷新，具体原因未确认"),
    "release-same-version-rewrote": N_("发布包里的版本与已装的相同，文件已按发布包重写"),
    "reinstall-version-unchanged": N_("卸载后重装已完成，但读回的版本没有变化（发布包里的版本与已装的相同，或客户端读不到）"),
}
UNCHANGED_ADVICE = {"pin-market-ref": pin_market_ref_advice}  # message key -> builds the next step from latest.json


def verify_step(step: Step, record: dict, before: dict, after: dict) -> None:
    """Compare versions read back around an executed step, preserving command failures."""
    if step.snapshot_root:
        from agenthelm_marketplace import confirmed_install, stable, verify_targets

        # A new cache entry can disappear, be linked elsewhere or disagree with its manifest.
        after = {name: version if not stable(step.targets.get(name))
                 or confirmed_install(step.snapshot_root, name, version) else None for name, version in after.items()}
    changes = []
    for plugin in step.verify or []:
        target = step.targets.get(plugin)
        entry = {"plugin": plugin, "before": before.get(plugin), "after": after.get(plugin), "target": target}
        entry["changed"] = entry["before"] != entry["after"]
        changes.append(entry)
    record["changes"] = changes
    if len(changes) == 1:
        record["before"], record["after"] = changes[0]["before"], changes[0]["after"]
    if step.snapshot_root and verify_targets(record, step.snapshot_root):
        return
    unchanged = [entry for entry in changes if not entry["changed"]]
    if not unchanged:
        return
    record["status"] = "unchanged"
    if all(entry["after"] is None for entry in unchanged):
        record["reason"] = _("命令成功，但读不到该客户端里这个插件的版本，无法确认是否生效")
    elif all(entry["target"] and entry["after"] == entry["target"] for entry in unchanged):
        record["reason"] = _("已经是目标版本")
    elif step.pinned:
        record["reason"] = _("Claude 的 settings 把 agenthelm 市场固定在 {0}，更新只会跟随这个 ref，所以版本没变；"
                             "把声明里的 ref 改成目标 tag，或去掉 ref 跟随 main。").format(step.pinned)
    else:
        record["reason"] = _(driver_text(step.client, "unchanged", UNCHANGED_REASONS) or N_("版本没有变化，原因未知"))


def execute_steps(steps: list[Step], *, apply: bool, recovery_root: Path | None,
                  child_env: dict[str, str] | None = None, env: Env | None = None) -> list[dict]:
    """Run (or preview) the steps. After a failure the same client's remaining steps are not run, other clients' are.

    With ``env`` the installed versions of the plugins a step changes are read back around it, so ``applied`` means the
    version really moved and ``unchanged`` means the command succeeded but nothing changed.
    """
    results = []
    failed_clients: dict[str | None, str] = {}
    for step in steps:
        record = step.view()
        if apply and step.client is not None and step.client in failed_clients and not step.blocked:
            record["status"] = "not_run"
            record["reason"] = _("同一客户端前面的步骤失败（{0}），这一步没有执行").format(failed_clients[step.client])
        elif step.skipped:
            # Nothing would run, so a missing client command is irrelevant: skipped wins over blocked.
            record["status"] = "skipped"
            record.pop("blocked", None)
        elif step.blocked:
            record["status"] = "blocked"
        else:
            before = installed_versions(env, step.client, step.verify, step.scope) if apply and env and step.verify else {}
            if step.action is not None:
                try:
                    record["result"] = step.action(apply, recovery_root)
                    record["status"] = "applied" if apply else "preview"
                    outcome = record["result"]
                    if apply and isinstance(outcome, dict) and outcome.get("applied") is False and outcome.get("blocked"):
                        # Files still wait for a choice: nothing was written, so this is not "done".
                        record["status"], record["needs_choice"] = "blocked", True
                        record["reason"] = outcome.get("hint") or "\n".join(
                            note for item in outcome.get("files", []) if item.get("action") == "blocked"
                            for note in item.get("note", []))
                except Unavailable as exc:
                    record["status"], record["error"] = "unavailable", str(exc)
                    unavailable_next = driver_text(step.client, "unavailable_next", STEP_TEXTS)
                    if unavailable_next:
                        record["next"] = _(unavailable_next).format(CLI)
                except Exception as exc:  # noqa: BLE001 - report every step, stop nothing silently
                    record["status"], record["error"] = "failed", str(exc)
            elif apply:
                try:
                    completed = subprocess.run(step.command, capture_output=True, text=True, check=False, env=child_env)
                except OSError as exc:
                    record.update({"status": "failed", "exit_code": None, "stderr": "", "error": str(exc)})
                else:
                    record["status"] = "applied" if completed.returncode == 0 else "failed"
                    record["exit_code"] = completed.returncode
                    output = (completed.stdout + completed.stderr).strip()
                    if output and completed.returncode == 0:
                        record["output"] = output[-600:]
                    if completed.returncode != 0:
                        record["stderr"] = tail_lines(completed.stderr)
                        last = next((line.strip() for line in reversed(completed.stderr.splitlines()) if line.strip()), "")
                        record["error"] = _("命令退出码 {0}").format(completed.returncode) + (_("：{0}").format(last) if last else "")
                        known = explain_failure(completed.stderr)
                        if known:
                            record["reason"], record["next"] = known
            else:
                record["status"] = "preview"
            if apply and env:
                env.forget_cli_lists(step.client)  # the step may have changed what the client reports: read it again
            if apply and env and step.verify and (record["status"] == "applied" or step.snapshot_root):
                verify_step(step, record, before, installed_versions(env, step.client, step.verify, step.scope))
        results.append(record)
        if apply and record["status"] == "failed":
            failed_clients.setdefault(step.client, step.description)
    return results


CLIENT_ORDER = {name: index for index, name in enumerate(CLIENT_KEYS)}


def step_outcome_ok(results: list[dict], *, blockers: bool = False) -> bool:
    """False when a step failed, ran without effect, or still waits for a choice (``blockers``: or is held back by
    a cause the user has to resolve, e.g. Claude Code has not registered the declared market yet)."""
    return not any(r["status"] in {"failed", "unchanged"} or r.get("needs_choice")
                   or (blockers and r["status"] == "blocked" and (r.get("blocker") or r.get("kind") == "content")) for r in results)


def outcome_summary(results: list[dict]) -> dict:
    """Per-client outcome of an applied run, so one client's trouble neither hides nor taints the others."""
    rank = {"failed": 0, "unchanged": 1, "unavailable": 2, "blocked": 3, "ok": 4, "skipped": 5}
    clients: dict[str, dict] = {}
    for record in results:
        name = record.get("client") or "content"
        status = {"applied": "ok", "failed": "failed", "unchanged": "unchanged", "unavailable": "unavailable",
                  "blocked": "blocked", "skipped": "skipped", "not_run": "failed"}.get(record["status"], "ok")
        entry = clients.setdefault(name, {"status": "skipped", "steps": 0, "applied": 0, "failed": 0, "unchanged": 0,
                                          "not_run": 0})
        entry["steps"] += 1
        entry["applied"] += record["status"] == "applied"
        entry["failed"] += record["status"] == "failed"
        entry["unchanged"] += record["status"] == "unchanged"
        entry["not_run"] += record["status"] == "not_run"
        if rank[status] < rank[entry["status"]]:
            entry["status"] = status
        if status in {"unavailable"} and record.get("error"):
            entry["reason"] = record["error"]
        if status == "blocked":
            if record.get("blocker"):
                entry["blocker"] = record["blocker"]
            entry["reason"] = record.get("blocked") or record.get("reason") or (record.get("result") or {}).get("hint")
    return {"ok": step_outcome_ok(results, blockers=True), "clients": clients}


def render_outcome(results: list[dict]) -> list[str]:
    """The closing lines of an applied run: what took effect, what did not, and which clients are unaffected."""
    summary = outcome_summary(results)
    names = {**{item["id"]: item["display"] for item in client_registry.BUILTIN}, "content": _("项目内容")}
    lines = [_("汇总：")]
    labels = {"ok": _("已完成"), "failed": _("失败"), "unchanged": _("命令成功但版本没有变化"),
              "unavailable": _("不可用"), "blocked": _("未执行（阻塞）"), "skipped": _("无需操作")}
    ordered = sorted(summary["clients"].items(), key=lambda item: CLIENT_ORDER.get(item[0], 9))
    for name, entry in ordered:
        text = _("  {0}：{1}").format(names.get(name, name), labels[entry['status']])
        if entry.get("reason"):
            text += _("（{0}）").format(entry["reason"])
        if entry["not_run"]:
            text += _("；其后 {0} 步没有执行").format(entry["not_run"])
        lines.append(text)
        applied_recovery = driver_text(name, "applied_recovery", RECOVERY_HINTS)
        if applied_recovery and entry["applied"]:
            lines.append(_(applied_recovery))
    bad = [names.get(n, n) for n, e in ordered if e["status"] in {"failed", "unchanged"} or e.get("blocker")]
    good = [names.get(n, n) for n, e in ordered if e["status"] == "ok"]
    if bad:
        lines.append(_("整体：没有全部成功——{0} 需要处理；{1}").format(
            _("、").join(bad), (_("其他已完成：{0}。").format(_("、").join(good)) if good else _("没有其他客户端完成。"))))
    elif any(r.get("needs_choice") for r in results):
        lines.append(_("整体：还有文件等你选择，尚未完成。"))
    elif summary["ok"] and good:
        lines.append(_("整体：已完成。"))
    return lines


# ---------------------------------------------------------------- legacy migration

def _personal_marketplace_entries(env: Env, names: set[str]) -> list[str]:
    try:
        data = read_json(env.home / ".agents/plugins/marketplace.json")
    except (OSError, ValueError):
        return []
    return [entry.get("name") for entry in data.get("plugins", []) if entry.get("name") in names]


def _codex_personal_sections(env: Env, names: set[str]) -> list[str]:
    try:
        text = (env.codex_dir / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return []
    return [name for name in sorted(names) if f'[plugins."{name}@personal"]' in text]


def _legacy_roots(env: Env) -> list[Path]:
    return [env.home / ".agents/plugins/plugins", env.home / ".claude/agent-pack/plugins"]


def _points_into(path: Path, roots: list[Path]) -> bool:
    try:
        target = path.resolve()
    except OSError:
        return False
    return any(root.resolve() == target or root.resolve() in target.parents for root in roots if root.exists())


def _is_plugin_skill_dir(path: Path, names: set[str]) -> bool:
    """True for <plugin>/skills/<skill> of an agenthelm plugin, wherever that plugin lives."""
    try:
        target = path.resolve()
        manifest = read_json(target.parent.parent / "plugin.json")
    except (OSError, ValueError):
        return False
    return target.parent.name == "skills" and manifest.get("name") in names


def legacy_artifacts(env: Env, names: set[str]) -> list[dict]:
    """Everything the pre-marketplace agent-pack bootstrap left behind for agenthelm plugins."""
    artifacts: list[dict] = []
    for root in _legacy_roots(env):
        for name in sorted(names):
            path = root / name
            if path.exists() or path.is_symlink():
                artifacts.append({"kind": "plugin-copy" if not path.is_symlink() else "plugin-record",
                                  "name": name, "path": str(path)})
    skills_dir = env.claude_dir / "skills"
    roots = _legacy_roots(env)
    for name in sorted(names):
        link = skills_dir / name
        if link.is_symlink() and (_points_into(link, roots) or _is_plugin_skill_dir(link, names)):
            artifacts.append({"kind": "claude-skill-link", "name": name, "path": str(link)})
        elif link.is_dir() and not link.is_symlink():
            artifacts.append({"kind": "claude-skill-copy", "name": name, "path": str(link), "manual": True})
    for name in _personal_marketplace_entries(env, names):
        artifacts.append({"kind": "codex-personal-entry", "name": name,
                          "path": str(env.home / ".agents/plugins/marketplace.json")})
    for name in _codex_personal_sections(env, names):
        artifacts.append({"kind": "codex-config-section", "name": name, "path": str(env.codex_dir / "config.toml")})
    for name in sorted(names):
        cache = env.codex_dir / "plugins" / "cache" / "personal" / name
        if cache.is_dir() and not cache.is_symlink():
            artifacts.append({"kind": "codex-personal-cache", "name": name, "path": str(cache)})
    try:
        servers = read_json(env.home / ".claude.json").get("mcpServers", {})
    except (OSError, ValueError, AttributeError):
        servers = {}
    for server, config in sorted(servers.items()):
        text = json.dumps(config)
        if any(str(root) in text for root in roots) and server in names:
            artifacts.append({"kind": "claude-user-mcp", "name": server, "path": str(env.home / ".claude.json")})
    return artifacts


def _remove_toml_sections(text: str, headers: set[str]) -> str:
    kept, skipping = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = stripped in headers
        if not skipping:
            kept.append(line)
    return "".join(kept)


def retire_legacy(env: Env, artifacts: list[dict], recovery: Path) -> list[dict]:
    """Move or edit each legacy artifact, keeping an exact copy under ``recovery``."""
    recovery.mkdir(parents=True, mode=0o700)
    done: list[dict] = []
    backed_up: set[str] = set()

    def inside_recovery(path: Path) -> Path:
        """The path below the recovery folder: home-relative, or absolute for locations outside home."""
        try:
            return path.relative_to(env.home)
        except ValueError:
            return Path("external") / str(path).lstrip("/")

    def backup(path: Path) -> None:
        if str(path) in backed_up:
            return
        target = recovery / "files" / inside_recovery(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        backed_up.add(str(path))

    for item in artifacts:
        path = Path(item["path"])
        if item.get("manual"):
            done.append({**item, "status": "manual"})
            continue
        if item["kind"] in {"plugin-copy", "plugin-record", "claude-skill-link", "codex-personal-cache"}:
            target = recovery / "moved" / inside_recovery(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
            done.append({**item, "status": "moved", "to": str(target)})
        elif item["kind"] == "codex-personal-entry":
            backup(path)
            data = read_json(path)
            data["plugins"] = [entry for entry in data.get("plugins", []) if entry.get("name") != item["name"]]
            write_json_atomic(path, data)
            done.append({**item, "status": "edited"})
        elif item["kind"] == "codex-config-section":
            backup(path)
            text = path.read_text(encoding="utf-8")
            path.write_text(_remove_toml_sections(text, {f'[plugins."{item["name"]}@personal"]'}), encoding="utf-8")
            done.append({**item, "status": "edited"})
        elif item["kind"] == "claude-user-mcp":
            backup(path)
            data = read_json(path)
            data.get("mcpServers", {}).pop(item["name"], None)
            mode = path.stat().st_mode & 0o777
            write_json_atomic(path, data)
            os.chmod(path, mode)
            done.append({**item, "status": "edited"})
    write_json_atomic(recovery / "migration.json", {"at": datetime.now(UTC).isoformat(), "artifacts": done})
    return done


def recovery_dir_for(env: Env, label: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    return env.home / ".agent-pack" / "recovery" / f"{stamp}-agenthelm-{label}"


def locate(env: Env, plugin: str, version: str | None = None, *, include_legacy: bool = False) -> dict:
    """Where a plugin is installed, newest first: the stable lookup for downstream wrappers.

    Legacy copies are left out unless asked for, so a wrapper that works today
    keeps working after ``migrate`` retires them.
    """
    found = [item for item in installed_plugins(env, {plugin})
             if (version is None or item.get("version") == version)
             and (include_legacy or item["client"] != "legacy")]
    found.sort(key=lambda item: (version_key(item.get("version") or "") or (0,), item["client"] != "legacy"),
               reverse=True)
    return {"ok": bool(found), "plugin": plugin, "version": version,
            "path": found[0]["path"] if found else None, "installs": found}


INFORMATIONAL_ISSUES = ("update-check-disabled", "hook-error")


def hook_error_line(failure: dict) -> str:
    return f"{failure['at']} [{failure['hook']}] {failure['type']}: {failure['message']}".rstrip(": ")


def doctor(env: Env, report: dict) -> dict:
    issues = []
    by_plugin: dict[str, list[dict]] = {}
    for item in report["plugins"]:
        by_plugin.setdefault(item["plugin"], []).append(item)
    for plugin, items in sorted(by_plugin.items()):
        clients = [item["client"] for item in items]
        if "legacy" in clients and any(client_registry.supports(client, "legacy_cleanup") for client in clients):
            issues.append({"plugin": plugin, "issue": "duplicate",
                           "detail": _("同时存在市场安装与旧方式安装，运行 {0} migrate").format(CLI)})
        versions = {item.get("version") for item in items if item["client"] != "legacy"}
        if len(versions) > 1:
            issues.append({"plugin": plugin, "issue": "version-skew",
                           "detail": _("各客户端版本不一致：") + _("、").join(f"{i['client']}={i.get('version')}" for i in items)})
    names = set(report["_latest"].get("plugins", {}))
    installed_names = {item["plugin"] for item in report["plugins"] if item["client"] != "legacy"}
    if installed_names and installed_names != names:
        issues.append({"plugin": None, "issue": "incomplete",
                       "detail": _("缺少：") + _("、").join(sorted(names - installed_names))})
    if not update_check_enabled(env):
        issues.append({"plugin": None, "issue": "update-check-disabled", "detail": _("会话内更新检查已关闭")})
    failure = last_hook_error(env)
    if failure:
        issues.append({"plugin": None, "issue": "hook-error", "detail": _("最近一次钩子错误：{0}").format(hook_error_line(failure))
                       + _("；运行 {0} nudge status --clear-errors 清除").format(CLI)})
    return {"ok": not [issue for issue in issues if issue["issue"] not in INFORMATIONAL_ISSUES],
            "issues": issues, "legacy": legacy_artifacts(env, names), "summary": report["summary"],
            "last_hook_error": failure}


def announce_doctor(result: dict | None = None) -> None:
    if result is not None:
        result["deprecations"] = [{"id": "agenthelm-doctor", "since": "7.0.0", "removal": None, "use": "agenthelm check"}]
    else:
        print(_("`agenthelm doctor` 自 7.0.0 起弃用，移除版本未定。请改用 `agenthelm check`（JSON 键 `diagnostics`）。"), file=sys.stderr)


def add_diagnostics(env: Env, project: Path | None, report: dict) -> None:
    import agenthelm_diagnostics as extra

    try:
        diagnostics = doctor(env, report)
        diagnostics.pop("summary")
        failure = diagnostics["last_hook_error"]
        if failure:
            failure["message"] = extra.safe_detail(failure["message"])
        for item in diagnostics["issues"]:
            item["detail"] = extra.safe_detail(item["detail"])
    except Exception:  # An unreadable legacy installation does not decide update status.
        diagnostics = {"ok": None, "issues": [], "legacy": [], "last_hook_error": None}
    report["diagnostics"] = diagnostics
    if project is not None:
        capability = extra.capability_doctor(project)
        if capability is not None:
            report["capability_doctor"] = capability


def version_text(root: Path | None = None, plugin_root: Path | None = None) -> str:
    """The line ``agenthelm --version`` prints. The suite version comes from the release content's ``index.json``
    (the same fact as the npm package version), read through ``agenthelm_runtime.running_label`` so a pre-release
    keeps its ``-rc.N``. Runtimes copied into plugin caches ship without ``index.json``: then the agent-pack
    plugin's own version is shown and the suite version is said to be unknown."""
    try:
        suite = checked_runtime().running_label(root if root is not None else RUNTIME_DIR.parents[2])
    except Exception:  # noqa: BLE001 - a version query must never crash
        suite = None
    if suite:
        return f"agenthelm {suite}"
    plugin = _manifest_version(plugin_root if plugin_root is not None else PLUGIN_ROOT)
    return _("agenthelm（套件版本未知：此运行时不含 index.json）；agent-pack 插件 {0}").format(plugin or _("未知"))


class _VersionAction(argparse.Action):
    def __init__(self, option_strings, dest=argparse.SUPPRESS, default=argparse.SUPPRESS, help=None):  # noqa: A002
        super().__init__(option_strings, dest, nargs=0, default=default, help=help)

    def __call__(self, parser, namespace, values, option_string=None):  # noqa: ARG002
        print(version_text())
        parser.exit()


def parser(*, include_routes: bool = True) -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="agenthelm", description=_("agenthelm：在 Claude Code、Codex、Cursor 间安装、检查与更新 agenthelm 插件。"))
    result.add_argument("--version", action=_VersionAction, help=_("输出 agenthelm 套件版本后退出"))
    sub = result.add_subparsers(dest="command", required=True)

    def refresh(command: argparse.ArgumentParser) -> None:
        command.add_argument("--refresh", action="store_true", help=_("忽略一天的缓存，立即联网"))

    def client_filter(command: argparse.ArgumentParser, help_text: str | None = None) -> None:
        command.add_argument("--client", action="append", choices=CLIENT_CHOICES,
                             help=help_text or _("只处理这个客户端（可重复）；默认处理检测到的全部客户端（用户配置 ignored_clients 里的除外）"))

    def common(command: argparse.ArgumentParser, *, project: bool = True) -> None:
        command.add_argument("--latest", help=_("latest.json 的 URL 或本地路径（测试、离线镜像）"))
        command.add_argument("--output", choices=("text", "json"), default="text")
        command.add_argument("--home", type=Path, help=argparse.SUPPRESS)
        if project:
            command.add_argument("--project", type=Path, default=None, help=_("项目目录；默认当前目录"))
            command.add_argument("--no-project", action="store_true", help=_("不检查项目内容"))

    check = sub.add_parser("check", help=_("只读检查插件、模板/样例与 Opinion 是否落后于云端"))
    common(check)
    check.add_argument("--offline", action="store_true", help=_("只用缓存，不联网"))
    refresh(check)
    client_filter(check)
    check.add_argument("--source", type=Path, help=_("Cursor 更新用的本地仓库：给出后 Cursor 按可更新计（与 update --source 一致）"))
    check.add_argument("--hook", action="store_true", help=_("会话开始时静默调用：有更新才输出一行"))
    check.add_argument("--hook-format", choices=("text", "claude-hook"), default="text")
    check.add_argument("--strict", action="store_true", help=_("有可更新项或必须处理的脚手架差异时退出码为 1（CI 用；可选与信息性的差异不算）"))
    check.add_argument("--show-skipped", action="store_true", help=_("列出被你跳过的项及理由"))
    check.add_argument("--show-extras", action="store_true", help=_("展开 Profile 中 schema 未声明的字段（项目自有、疑似拼写错误、已被其他插件读取）"))
    check.add_argument("--details", action="store_true", help=_("脚手架差异逐项展开（默认同类合并为一行）"))
    check.add_argument("--reprompt", action="store_true", help=_("忽略已记录的决定，重新评估全部脚手架差异"))
    check.add_argument("--fingerprint", action="store_true",
                       help=_("输出脚手架指纹（骨架状态 + 受检 Profile 字段 + 内容锁 + 命名规则；不含 Opinion、自有字段、已跳过项）"))
    check.add_argument("--explain", nargs="?", const="-", metavar=_("对方的 JSON"),
                       help=_("与 --fingerprint 合用：不带参数时逐项列出这台的明细；带另一台机器 check --fingerprint "
                            "--output json 的输出文件时，指出两台差在哪里（有差异退出码 1）"))

    install = sub.add_parser("install", help=_("经各客户端的原生市场安装 agenthelm 插件（默认预览）"))
    common(install, project=False)
    client_filter(install, _("只安装到这个客户端（可重复）；默认安装到检测到的全部客户端（用户配置 ignored_clients 里的除外）"))
    refresh(install)
    install.add_argument("--plugin", action="append", help=_("默认安装全部插件"))
    install.add_argument("--source", type=Path, help=_("Cursor 安装用的本地仓库（默认下载发布包）"))
    install.add_argument("--marketplace-source", help=_("市场来源（默认 latest.json 的 GitHub 仓库；可用镜像或本地路径）"))
    install.add_argument("--apply", action="store_true")

    update = sub.add_parser("update", help=_("更新落后的插件与模板/样例（默认预览，确认后 --apply）"))
    common(update)
    client_filter(update)
    refresh(update)
    update.add_argument("--only", choices=("plugins", "content"))
    update.add_argument("--accept", action="append", default=[], help=_("内容更新：用新模板替换这个本地已改动的文件"))
    update.add_argument("--keep", action="append", default=[], help=_("内容更新：保留这个文件的本地内容"))
    update.add_argument("--append", action="append", default=[],
                        help=_("内容更新：保留 AGENTS.md / CLAUDE.md 的本地内容，只在末尾追加带标记的区块（先备份）"))
    update.add_argument("--confirm-discard", action="append", default=[], dest="confirm_discard",
                        help=_("内容更新：确认 --accept 会丢弃这个文件里的本地内容"))
    update.add_argument("--diff", action="append", default=[], help=_("内容更新：只查看这个文件与新模板的完整差异，不写入"))
    update.add_argument("--merge", action="append", default=[],
                        help=_("内容更新：三方合并这个文件（用旧版本包还原出升级前的基线，保留你的改动并带入新模板的变化；--apply 前先备份）"))
    update.add_argument("--pick", action="append", default=[], metavar=_("文件#块=mine|theirs|both"),
                        help=_("内容更新：为 --merge 的冲突块选择 mine（保留你的）、theirs（取新模板）或 both（两边都留）"))
    update.add_argument("--recovery-dir", type=Path, help=_("被替换文件的备份目录（项目外；Cursor 插件目录备份在其下的子目录），缺省 ~/.agent-pack/recovery/"))
    update.add_argument("--source", type=Path, help=_("Cursor 更新用的本地仓库（默认下载发布包）"))
    update.add_argument("--apply", action="store_true")

    migrate = sub.add_parser("migrate", help=_("把旧方式安装（agent-pack 复制 + 软链）迁到市场安装（默认预览）"))
    common(migrate, project=False)
    migrate.add_argument("--install", action="store_true", help=_("先经市场安装到检测到的客户端"))
    client_filter(migrate)
    refresh(migrate)
    migrate.add_argument("--source", type=Path)
    migrate.add_argument("--marketplace-source")
    migrate.add_argument("--apply", action="store_true")

    doctor_parser = sub.add_parser("doctor", help=_("报告重复安装、版本不一致、旧方式残留与检查开关"))
    common(doctor_parser)

    if include_routes:
        routes = sub.add_parser("routes", help=_("只读检查 Opinion 路由引用的 Skill"))
        route_check = routes.add_subparsers(dest="action", required=True).add_parser("check", help=_("按项目和客户端核对路由目标"))
        route_check.add_argument("--project", type=Path, action="append", help=_("首个项目提供规则，后续项目只用于比较；默认当前目录"))
        route_check.add_argument("--client", choices=sorted(client_registry.all_ids()), help=_("目标客户端；省略时任一默认客户端均可匹配"))
        route_check.add_argument("--strict", action="store_true", help=_("路由标记损坏时退出码为 1"))
        route_check.add_argument("--output", choices=("text", "json"), default="text")
        route_check.add_argument("--home", type=Path, help=argparse.SUPPRESS)

    sub.add_parser("fix", add_help=False,
                   help=_("修复项目脚手架差异与更新（等同 project fix；默认预览，--apply 写入；--skip/--unskip 记录决定）"))
    sub.add_parser("local-only", add_help=False,
                   help=_("只属于这台机器的目录（.venv、node_modules、缓存）不进云同步盘：check / fix / config（详见 local-only --help）"))
    sub.add_parser("runtime", add_help=False,
                   help=_("用户级运行时：install / update / use / status（日常只需要 Python，不经过 npx）"))
    sub.add_parser("nudge", add_help=False,
                   help=_("客户端 hook 的入口：收集 opinion 候选并提醒未决事项（hook 自动调用；nudge install-hooks 为 Cursor 写入 hook，详见 nudge --help）"))
    sub.add_parser("config", add_help=False,
                   help=_("用户级设置：界面语言、语言提示、项目文件语言（config show / language / language-hint / project-language；默认只预览）"))
    sub.add_parser("project", add_help=False,
                   help=_("项目自助入口：找资料、看进展、项目指南、检查（不需要 AI Agent；详见 project --help）"))
    inventory = sub.add_parser("inventory", help=_("只读：列出各客户端能看到的 Skill 与 MCP（存放位置、重复、description 字节数），输出带 schema_version 的稳定 JSON"))
    inventory.add_argument("--output", choices=("text", "json"), default="text")
    inventory.add_argument("--client", action="append", choices=(*sorted(client_registry.all_ids()), "all"),
                           help=_("只看这个客户端（可重复）；默认 claude、codex、cursor、agy；claude-desktop 须点名或用 all"))
    inventory.add_argument("--type", choices=("skills", "mcp", "all"), default="all", help=_("只看 Skill 或 MCP；默认全部"))
    inventory.add_argument("--scope", choices=("project", "user", "all"), default="all", help=_("只看项目级或用户级；默认全部"))
    inventory.add_argument("--project", type=Path, action="append", help=_("项目目录，默认当前目录。重复指定会启用静态清单"))
    inventory.add_argument("--static", action="store_true", help=_("静态清单，按项目与来源区分，只读文件，不运行客户端"))
    inventory.add_argument("--probe", action="append", metavar="REF", help=_("只检测一个静态 MCP 引用，须指定项目和快照"))
    inventory.add_argument("--project-id", action="append", help=_("所选项目的 project_id"))
    inventory.add_argument("--revision", action="append", help=_("所选入口的 revision"))
    inventory.add_argument("--snapshot-id", action="append", help=_("静态清单的 snapshot_id"))
    inventory.add_argument("--trust-executable", action="append", metavar="PATH",
                           help=_("按绝对路径选择可信 stdio 服务，须另行核对目标摘要"))
    inventory.add_argument("--trust-https", action="append", metavar="URL", help=_("精确选择公开 HTTPS 端点，禁用凭据和重定向"))
    inventory.add_argument("--prepare-probe", action="store_true", help=_("离线生成目标摘要，不启动程序或访问网络"))
    inventory.add_argument("--expect-target", action="append", metavar="DIGEST", help=_("确认已核对的目标摘要，仅允许发现工具"))
    inventory.add_argument("--expand-tools", action="store_true", help=_("展开经过筛查的工具说明，内容不可信"))
    inventory.add_argument("--client-evidence", action="store_true", help=_("从标准输入读取绑定此快照的客户端状态记录"))
    inventory.add_argument("--include-description", action="store_true",
                           help=_("在 JSON 里附上 description 文本（截断到 1,536 个字符）；默认不输出"))
    inventory.add_argument("--lang", choices=("auto", "zh", "en"), help=_("输出语言；默认 AGENTHELM_LANG，再到用户配置与系统语言"))
    inventory.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    clients_parser = sub.add_parser("clients", help=_("只读：列出已注册的客户端驱动，以及本机检测到哪些（依据、分发驱动类型、能力标志）"))
    clients_parser.add_argument("--output", choices=("text", "json"), default="text")
    clients_parser.add_argument("--lang", choices=("auto", "zh", "en"), help=_("输出语言；默认 AGENTHELM_LANG，再到用户配置与系统语言"))
    clients_parser.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    control = sub.add_parser("control", help=_("按项目预览、停用或恢复单个原生入口"))
    operations = control.add_subparsers(dest="action", required=True)
    for action in ("refresh", "disable", "restore", "enable"):
        op = operations.add_parser(action)
        op.add_argument("--project", type=Path, required=True, action="append")
        op.add_argument("--output", choices=("text", "json"), default="text")
        op.add_argument("--home", type=Path, help=argparse.SUPPRESS)
        if action != "refresh":
            op.add_argument("--selected-project-id", "--project-id", required=True)
            op.add_argument("--client", required=True, choices=sorted(client_registry.all_ids()))
            op.add_argument("--ref", required=True)
            op.add_argument("--apply", action="store_true")
            op.add_argument("--expect-plan")
    relocate = sub.add_parser("relocate", help=_("把一个 Skill 或 MCP 复制或迁移到另一个客户端/作用域（默认预览；--apply --expect-plan <指纹> 才写入）"))
    relocate.add_argument("ref", help=_("inventory 的 Skill 或 MCP 引用，如 skill:名字@claude:user、mcp:名字@claude:user"))
    relocate.add_argument("--to", required=True, help=_("目标 <客户端>:<作用域>，如 codex:project；MCP 的作用域为 user|local|project"))
    relocate.add_argument("--mode", choices=("copy", "link"), default="copy", help=_("copy（默认）或 link（只限同一作用域内的相对符号链接）"))
    relocate.add_argument("--project", type=Path, default=None, help=_("项目目录；默认当前目录"))
    relocate.add_argument("--allow-widen", action="store_true", help=_("允许放宽（项目级 → 用户级）"))
    relocate.add_argument("--keep-source", action="store_true", help=_("复制并保留源；默认校验通过后把源归档（不是删除）"))
    relocate.add_argument("--confirm-project-content", action="store_true",
                          help=_("确认进入项目目录的内容许可证合适且不含私有内容（用户级 → 项目级时需要）"))
    relocate.add_argument("--apply", action="store_true", help=_("写入；必须同时带 --expect-plan"))
    relocate.add_argument("--expect-plan", help=_("预览输出的计划指纹；与重新计算的结果不一致则拒绝写入"))
    relocate.add_argument("--output", choices=("text", "json"), default="text")
    relocate.add_argument("--lang", choices=("auto", "zh", "en"), help=_("输出语言；默认 AGENTHELM_LANG，再到用户配置与系统语言"))
    relocate.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    relocate.add_argument("--recovery-root", type=Path, help=argparse.SUPPRESS)
    dedupe = sub.add_parser("dedupe", help=_("处置 inventory 报告的一个重复分组：保留一份并归档其余（Skill）、全部保留、忽略（默认预览；--apply --expect-plan <指纹> 才写入）"))
    dedupe.add_argument("group", nargs="?", help=_("分组 id（用 --list 查看）"))
    dedupe.add_argument("--list", action="store_true", help=_("只读：列出重复分组与已记录的决定"))
    dedupe.add_argument("--keep", help=_("保留的条目引用（配合 --retire-others 或 --desktop-snippet）"))
    dedupe.add_argument("--retire-others", action="store_true", help=_("归档其余 Skill 副本；MCP 副本只输出手工命令，工具不编辑"))
    dedupe.add_argument("--keep-all", action="store_true", help=_("都保留：只写决定文件，需要 --note"))
    dedupe.add_argument("--note", help=_("--keep-all 的保留理由（最长 200 个字符，不要写凭据）"))
    dedupe.add_argument("--ignore", action="store_true", help=_("忽略这一组：只写决定文件，可用 --unignore 撤销"))
    dedupe.add_argument("--unignore", action="store_true", help=_("撤销对这一组的 --ignore"))
    dedupe.add_argument("--desktop-snippet", action="store_true",
                        help=_("只读：给出 claude_desktop_config.json 的路径与可粘贴的 mcpServers 片段（不写任何文件）"))
    dedupe.add_argument("--project", type=Path, default=None, help=_("项目目录；默认当前目录"))
    dedupe.add_argument("--apply", action="store_true", help=_("写入；必须同时带 --expect-plan"))
    dedupe.add_argument("--expect-plan", help=_("预览输出的计划指纹；与重新计算的结果不一致则拒绝写入"))
    dedupe.add_argument("--output", choices=("text", "json"), default="text")
    dedupe.add_argument("--lang", choices=("auto", "zh", "en"), help=_("输出语言；默认 AGENTHELM_LANG，再到用户配置与系统语言"))
    dedupe.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    dedupe.add_argument("--recovery-root", type=Path, help=argparse.SUPPRESS)
    locate_parser = sub.add_parser("locate", help=_("输出插件的已安装位置（最新优先），供下游脚本查找"))
    locate_parser.add_argument("plugin")
    locate_parser.add_argument("--version", help=_("只要这个版本"))
    locate_parser.add_argument("--include-legacy", action="store_true",
                               help=_("也列出旧方式安装（默认不列，避免清理后才失效）"))
    locate_parser.add_argument("--output", choices=("text", "json"), default="json")
    locate_parser.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    return result


# 内容刷新的状态词与处置词（JSON 字段值保持英文标识；agents-init、project-orchestrator 各带同样的词表）。
CONTENT_STATE_LABELS = {"unchanged": N_("与新模板相同"), "clean": N_("没改过"), "modified": N_("你改过"), "missing": N_("目前不存在"),
                        "local-only": N_("只有你的改动"), "kept-by-decision": N_("已决定保留"), "symlink": N_("符号链接")}
CONTENT_ACTION_LABELS = {"keep": N_("保持原样"), "replace": N_("替换"), "create": N_("新建"), "skip": N_("不新建"), "blocked": N_("阻塞"),
                         "merge": N_("三方合并"), "append": N_("追加区块")}


def content_state_label(state: str) -> str:
    return _(CONTENT_STATE_LABELS[state]) if state in CONTENT_STATE_LABELS else state


def content_action_label(action: str) -> str:
    return _(CONTENT_ACTION_LABELS[action]) if action in CONTENT_ACTION_LABELS else action


def _pad(text: str, width: int = 10) -> str:
    return text + " " * max(width - sum(2 if ord(char) > 0x2E7F else 1 for char in text), 0)


def backup_lines(record: dict, apply: bool) -> list[str]:
    """Where the files a step replaces are (or will be) backed up; the content step's applied location is printed with the summary."""
    result = record.get("result")
    found = [item["backup"] for item in (result if isinstance(result, list) else [result])
             if isinstance(item, dict) and isinstance(item.get("backup"), dict)]
    lines = []
    for item in found:
        if item.get("planned") and not apply:
            what = _("被替换的文件（{0} 个）").format(len(item["files"])) if "files" in item else _("被替换的 {0} 目录").format(item.get("plugin"))
            lines.append((_("替换前会把{0}备份到：{1}") if item.get("exact") else _("替换前会把{0}备份到：{1}（时间戳在执行时确定）")).format(what, item["path"]))
        elif not item.get("planned") and apply and "files" not in item:
            lines.append(_("已把被替换的 {0} 目录备份到：{1}").format(item.get("plugin"), item["path"]))
    return lines


def _print_steps(results: list[dict], apply: bool) -> None:
    labels = {"preview": _("预览"), "applied": _("完成"), "blocked": _("阻塞"), "failed": _("失败"),
              "unchanged": _("完成，无变化"), "skipped": _("跳过"), "unavailable": _("不可用"), "not_run": _("未执行")}
    for record in results:
        line = f"  [{labels.get(record['status'], record['status'])}] {record['description']}"
        if record.get("command"):
            line += f"\n      $ {record['command']}"
        if record.get("note"):
            line += f"\n      {record['note']}"
        if record.get("blocked"):
            line += f"\n      {record['blocked']}"
        if record.get("blocker") and record.get("next"):
            line += _("\n      下一步：{0}").format(record["next"])
        if record.get("skipped"):
            line += f"\n      {record['skipped']}"
        if record["status"] in {"failed", "unavailable"}:
            if record.get("exit_code") is not None:
                line += _("\n      退出码：{0}").format(record["exit_code"])
            if record.get("error"):
                line += _("\n      错误：{0}").format(record["error"])
            if record.get("reason"):
                line += _("\n      原因：{0}").format(record["reason"])
            if record.get("next"):
                line += _("\n      下一步：{0}").format(record["next"])
            if record.get("stderr"):
                line += _("\n      客户端 stderr（最多 {0} 行）：").format(STDERR_LINES)
                line += "".join(f"\n        {text}" for text in record["stderr"].splitlines())
        elif record.get("error"):
            line += f"\n      {record['error']}"
        if record["status"] == "not_run":
            line += f"\n      {record['reason']}"
        for change in record.get("changes", []):
            prefix = f"{change['plugin']}: " if len(record["changes"]) > 1 else ""
            if change["changed"]:
                line += f"\n      {prefix}{change['before'] or _('（未安装）')} → {change['after'] or _('（读不到）')}" + (
                    _("（目标 {0}）").format(change["target"]) if change.get("target") and change["after"] != change["target"] else "")
            else:
                line += _("\n      {0}仍是 {1}（目标 {2}）").format(prefix, change["after"] or _("（读不到）"), change.get("target") or "?")
        if record["status"] == "unchanged":
            line += _("\n      原因：{0}").format(record["reason"])
            if record.get("next"):
                line += _("\n      下一步：{0}").format(record["next"])
        result = record.get("result")
        if isinstance(result, dict) and result.get("mode") == "refresh":
            diffs = result.get("diffs") or {}
            for item in [] if diffs else result.get("files", []):  # --diff 只输出差异，不再重复完整预览
                line += f"\n      {_pad(content_action_label(item['action']))}{item['path']} [{content_state_label(item['state'])}]"
                for note in item.get("note", []):
                    line += f"\n          {note}"
            for path, diff in diffs.items():
                line += "\n" + (diff.rstrip("\n") if diff else _("（{0} 与新模板没有差异）").format(path))
            if result.get("hint") and not diffs:
                line += "\n" + "\n".join(f"      {hint}" for hint in result["hint"].splitlines())
        line += "".join(f"\n      {text}" for text in backup_lines(record, apply))
        print(line)
    if apply and results:
        print("\n".join(render_outcome(results)))
    if not apply and results:
        stuck = [r for r in results if r["status"] == "blocked" or (isinstance(r.get("result"), dict) and r["result"].get("blocked"))]
        broken = [r for r in results if r["status"] in {"unavailable", "failed"}]
        runnable = [r for r in results if r["status"] == "preview" and r not in stuck]
        if broken and not runnable:
            counts = [(len(stuck), _("{0} 个步骤阻塞")),
                      (sum(r["status"] == "unavailable" for r in broken), _("{0} 个步骤不可用")),
                      (sum(r["status"] == "failed" for r in broken), _("{0} 个步骤失败"))]
            print(_("预览中没有可以执行的步骤：{0}（见上面的各项与下一步）。先处理，再重新预览；这时运行 --apply 也不会执行任何步骤。").format(
                _("、").join(text.format(count) for count, text in counts if count)))
        elif broken:
            print(_("以上为预览；其中有步骤不可用或失败（见上），--apply 只执行其余可以执行的步骤，这些步骤需先按提示处理。"))
        elif stuck and not runnable:
            print(_("预览被阻塞：没有可以执行的步骤（见上面的 [阻塞] 项与下一步）。先处理，再重新预览；这时运行 --apply 也不会执行任何步骤。"))
        elif stuck:
            print(_("以上为预览；其中有步骤被阻塞（见上），--apply 只执行未被阻塞的步骤，被阻塞的步骤需先按提示处理。"))
        else:
            print(_("以上为预览；确认后追加 --apply 执行。"))


def run_inventory(args: argparse.Namespace, env: Env) -> int:
    """Thin entry: the observation lives in ``agent_pack_inventory`` (read-only, never writes)."""
    if args.lang and args.lang != "auto":
        os.environ["AGENTHELM_LANG"] = args.lang
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_inventory  # noqa: PLC0415 - shipped next to this file

    projects = args.project or [Path.cwd()]
    if any((args.probe, args.project_id, args.revision, args.snapshot_id, args.trust_executable, args.client_evidence,
            args.trust_https, args.prepare_probe, args.expect_target, args.expand_tools)):
        import agent_pack_capability_probe as probe  # noqa: PLC0415

        report, code = probe.run(args, env.home)
        if args.output == "json":
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif code == 2:
            print(_("检测已拒绝（{0}），请重新核对静态清单和授权。").format(report["error"]), file=sys.stderr)
            if "manual_review" in report:
                print(_("请在所选项目的客户端打开 {0} 核对该入口。").format(report["manual_review"]), file=sys.stderr)
        else:
            print(probe.render_text(report))
        return code
    if args.static or len(projects) > 1:
        import agent_pack_static_inventory as static  # noqa: PLC0415

        try:
            report = static.observe_projects(env.home, projects, args.client, args.type, args.scope,
                                             include_description=args.include_description)
        except static.InvalidProject as exc:
            message = _("无法读取第 {0} 个项目目录").format(exc.args[0])
            print(json.dumps({"error": message}, ensure_ascii=False) if args.output == "json" else message,
                  file=sys.stdout if args.output == "json" else sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.output == "json" else static.render_text(report))
        return 0
    project = projects[0].resolve()
    # A driver's read-only ``detect.cli`` probe runs only for a client the user asked for (named, or through ``all``): the
    # default clients declare none, so a plain ``inventory`` starts no client program.
    asked = list(client_registry.all_ids()) if args.client and "all" in args.client else (args.client or [])
    probes = {name: cli_plugin_list(env, driver) for name in asked if (driver := client_registry.get(name))
              and "cli" in driver["detect"] and find_cli(env, driver["detect"]["executables"][0])}
    report = agent_pack_inventory.observe(env.home, project, args.client, args.type, args.scope,
                                          include_description=args.include_description, probes=probes or None)
    if args.output == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(agent_pack_inventory.render_text(report))
    return 0


def run_relocate(args: argparse.Namespace, env: Env) -> int:
    """Thin entry: planning and writing live in ``agent_pack_relocate`` (preview by default)."""
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_relocate  # noqa: PLC0415 - shipped next to this file

    return agent_pack_relocate.run(args, env.home)


def run_dedupe(args: argparse.Namespace, env: Env) -> int:
    """Thin entry: grouping, planning and writing live in ``agent_pack_dedupe`` (preview by default)."""
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_dedupe  # noqa: PLC0415 - shipped next to this file

    return agent_pack_dedupe.run(args, env.home)


def run_project(argv: list[str]) -> int:
    """``agenthelm project``: hand over to project-orchestrator's project entry, which owns it."""
    import agenthelm_project as bridge

    env = current_env()
    installed = installed_plugins(env, {"project-orchestrator"})
    interfaces = {}

    def accepts(path: Path, capability: str) -> bool:
        if path not in interfaces:
            interfaces[path] = bridge.interface(path)
        return interfaces[path] == capability

    found = resolve_plugin("project-orchestrator", env, installed=installed,
                           accept=lambda path: accepts(path, "static"))
    if not found.found and bridge.command(argv) in ("progress", "show", "scenarios", "help"):
        found = resolve_plugin("project-orchestrator", env, installed=installed,
                               accept=lambda path: accepts(path, "items"))
    if found.path is None:
        return bridge.unavailable(argv)
    directory = (found.path / "runtime").resolve()
    # A long-lived host must not silently dispatch through a previously imported copy.
    for name in ("project_cli", "project_real", "project_menu", "assets", "asset_policy", "search_state"):
        if name in sys.modules and getattr(sys.modules[name], "__file__", None) != str(directory / (name + ".py")):
            return bridge.unavailable(argv)
    sys.path.insert(0, str(directory))
    try:
        import project_cli  # noqa: PLC0415  located at run time
    except (ImportError, SyntaxError):
        return bridge.unavailable(argv)

    project_cli.HOST = sys.modules[__name__]
    if interfaces[found.path] == "items":
        return bridge.legacy_main(project_cli, argv)
    try:
        return project_cli.main(argv)
    except bridge.IncompatibleRuntime as exc:
        return bridge.unavailable(argv, str(exc))


def run_nudge(argv: list[str]) -> int:
    """``agenthelm nudge``: hooks that collect opinion candidates and surface unconfirmed items."""
    sys.path.insert(0, str(RUNTIME_DIR))
    import agent_pack_nudge  # noqa: PLC0415 - shipped next to this file

    return agent_pack_nudge.main(argv, sys.modules[__name__])


def user_settings_module():
    sys.path.insert(0, str(RUNTIME_DIR))
    import user_settings  # noqa: PLC0415 - shipped next to this file

    return user_settings


def run_config(argv: list[str]) -> int:
    """``agenthelm config``: interface language, the language hint and the project file language."""
    return user_settings_module().main(argv, sys.modules[__name__])


def run_local_only(argv: list[str]) -> int:
    """``agenthelm local-only``: keep rebuildable directories out of cloud-synced folders."""
    return _local_only().main(argv, sys.modules[__name__])


def run_runtime(argv: list[str]) -> int:
    """``agenthelm runtime``: the user-level runtime that project launchers use without any AI client."""
    sys.path.insert(0, str(RUNTIME_DIR))
    import agenthelm_project as bridge
    try:
        runtime = checked_runtime()
    except bridge.IncompatibleRuntime as exc:
        if bridge.machine(argv):
            print(json.dumps({"ok": False, "error": str(exc), "next": exc.next_steps}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 2
    return runtime.main(argv, sys.modules[__name__])


def print_fingerprint(env: Env, report: dict, args: argparse.Namespace, project: Path | None = None) -> int:
    """``check --fingerprint [--explain [file]]``: the scaffold fingerprint, and where two machines differ."""
    result = scaffold_fingerprint(env, report.get("scaffold"))
    if result is None:
        reason = (report.get("scaffold") or {}).get("error") or _("当前目录不在 agenthelm 项目里")
        print(json.dumps({"ok": False, "error": reason}, ensure_ascii=False) if args.output == "json"
              else _("无法计算脚手架指纹：{0}").format(reason), file=sys.stderr if args.output != "json" else sys.stdout)
        return 4
    payload: dict = {"ok": True, "fingerprint": result["fingerprint"], "detail": result["detail"]}
    lines = [_("脚手架指纹 {0}").format(result['fingerprint'])]
    mine_local: dict = {}
    if project is not None:
        # 本机环境（外置链接、HOME）单独成段：没有 local-only 配置的项目，输出与以前完全一样。
        mine_local = local_only_report(env, project, mode="quick")["fingerprint"]
        if mine_local["detail"]:
            payload["local_only"] = mine_local
            lines.append(_("本机环境指纹 {0}").format(mine_local['fingerprint']))
    differences: list[str] = []
    if args.explain and args.explain != "-":
        try:
            other = read_json(Path(args.explain).expanduser())
        except (OSError, ValueError) as exc:
            print(_("读不了对方的输出：{0}").format(exc), file=sys.stderr)
            return 2
        theirs = other.get("detail") or (other.get("scaffold_fingerprint") or {}).get("detail") or other.get("fingerprint", {}).get("detail")
        if not isinstance(theirs, dict):
            print(_("对方的文件里没有指纹明细：请在对方机器运行 agenthelm check --fingerprint --output json 并保存输出"), file=sys.stderr)
            return 2
        module = scaffold_module(env)
        differences = module.explain(result["detail"], theirs)
        their_local = (other.get("local_only") or {}).get("detail") or {}
        if mine_local.get("detail") or their_local:
            if not their_local:
                differences.append(_("本机环境：对方没有 local-only 明细（对方的 agent-pack 较旧或项目还没配置）"))
            elif not mine_local.get("detail"):
                differences.append(_("本机环境：这台没有 local-only 配置，对方有"))
            else:
                differences += _local_only().explain(mine_local["detail"], their_local)
        payload["same"] = not differences
        payload["differences"] = differences
        lines.append(_("两台机器的脚手架一致。") if not differences else _("有 {0} 处不同：").format(len(differences)))
        lines += [f"  {item}" for item in differences]
    elif args.explain:
        lines += [f"  {key} = {value}" for key, value in result["detail"].items()]
        lines += [f"  local-only {key} = {value}" for key, value in mine_local.get("detail", {}).items()]
    if args.output == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("\n".join(lines))
    return 1 if differences else 0


def client_hint_text(env: Env, report: dict) -> str:
    """One-time hint for a detected client that looks unused, with the command that ignores it. Recorded once shown."""
    pending = (report.get("clients") or {}).get("unused") or []
    state_file = env.state_dir / "agenthelm" / "client-hints.json"
    try:
        seen = read_json(state_file).get("shown", [])
    except (OSError, ValueError, AttributeError):
        seen = []
    fresh = [name for name in pending if name not in seen]
    if not fresh:
        return ""
    try:
        write_json_atomic(state_file, {"shown": sorted({*seen, *fresh})})
    except OSError:
        pass
    return "".join(_("提示：检测到 {0}，但没有看到你在用它（没有装 agenthelm 插件，或插件都落后）。不使用的话可以忽略它，之后 check / update / "
                     "会话开始提示都不再统计：{1} config ignore-client {2}（预览；加 --apply 写入）。这条提示只显示一次。\n").format(
        display_name(name), CLI, name) for name in fresh)


def main(argv: list[str] | None = None, *, announce: bool = False) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["project"]:
        return run_project(argv[1:])
    if argv[:1] == ["fix"]:
        return run_project(["fix", *argv[1:]])
    if argv[:1] == ["runtime"]:
        return run_runtime(argv[1:])
    if argv[:1] == ["nudge"]:
        return run_nudge(argv[1:])
    if argv[:1] == ["config"]:
        return run_config(argv[1:])
    if argv[:1] == ["local-only"]:
        return run_local_only(argv[1:])
    args = parser(include_routes=not (argv[:1] == ["check"] and "--hook" in argv)).parse_args(argv)
    env = current_env(args.home)
    if args.command == "control":
        import agent_pack_control

        manager = resolve_plugin("opinion-manager", env, accept=lambda p: (p / "runtime/route_check.py").is_file())
        return agent_pack_control.run(args, env.home, manager.path)
    if args.command == "routes":
        import agenthelm_routes

        manager = resolve_plugin("opinion-manager", env, accept=lambda p: (p / "runtime/route_check.py").is_file())
        return agenthelm_routes.run(args, env.home, manager.path)
    env.named_clients = frozenset(name for name in expand_clients(getattr(args, "client", None) or [])
                                  if name in client_registry.installable_ids())
    env.read_default_cli_state = args.command in ("check", "install", "update", "fix", "doctor") and not getattr(args, "hook", False)
    home = env.home
    project = None
    if hasattr(args, "no_project") and not args.no_project:
        project = (args.project or Path.cwd()).resolve()
    if args.command == "check" and args.hook:
        return hook(env, project, args.hook_format, latest_source=args.latest, offline=args.offline, clients=args.client)
    if args.command == "inventory":
        return run_inventory(args, env)
    if args.command == "clients":
        if args.lang and args.lang != "auto":
            os.environ["AGENTHELM_LANG"] = args.lang
        data = client_registry.report(env.home, env.get, lambda name: find_cli(env, name))
        if args.output == "json":
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            sys.stdout.write(client_registry.render_text(data))
        return 0
    if args.command == "relocate":
        return run_relocate(args, env)
    if args.command == "dedupe":
        return run_dedupe(args, env)
    if args.command == "locate":
        found = locate(env, args.plugin, args.version, include_legacy=args.include_legacy)
        if args.output == "json":
            print(json.dumps(found, ensure_ascii=False, indent=2))
        elif found["path"]:
            print(found["path"])
        return 0 if found["ok"] else 1
    try:
        if args.command == "check":
            report = run_check(env, project, latest_source=args.latest, offline=args.offline,
                               max_age=0 if args.refresh else CACHE_TTL_SECONDS, reprompt=args.reprompt,
                               clients=args.client, source=args.source, migrate_hint=True)
            if not (args.fingerprint or args.explain):
                add_diagnostics(env, project, report)
                if not args.offline and args.source is None:
                    from agenthelm_marketplace import add_pin

                    add_pin(env, report, DEFAULT_LATEST_URLS)
            report.pop("_latest")
            if args.fingerprint or args.explain:
                return print_fingerprint(env, report, args, project)
            if args.output == "json":
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                sys.stdout.write(render_text(report, show_skipped=args.show_skipped, details=args.details, show_extras=args.show_extras))
                sys.stdout.write(client_hint_text(env, report))
            return 1 if args.strict and not report["summary"]["up_to_date"] else 0
        if args.command == "doctor":
            result = doctor(env, run_check(env, project, latest_source=args.latest))
            if args.output == "json":
                if announce:
                    announce_doctor(result)
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                for issue in result["issues"]:
                    print(f"  [{issue['issue']}] {issue.get('plugin') or ''} {issue['detail']}".rstrip())
                for item in result["legacy"]:
                    print(f"  [legacy] {item['kind']} {item['name']}: {item['path']}")
                print(_("没有发现问题。") if result["ok"] and not result["legacy"] else "")
                if announce:
                    announce_doctor()
            return 0 if result["ok"] else 1
        # install / update / migrate change things, so they always fetch fresh data; --refresh is accepted for symmetry.
        latest, origin = load_latest(env, args.latest, max_age=0)
        if args.command == "install":
            clients = active_clients(env, args.client)
            plugins = args.plugin or sorted(latest.get("plugins", {}))
            steps = install_steps(env, latest, clients, plugins, args.source, home, args.marketplace_source)
            results = execute_steps(steps, apply=args.apply, recovery_root=None,
                                    child_env=env.child_environment(), env=env)
            payload: dict = {"ok": step_outcome_ok(results), "applied": args.apply, "latest": origin,
                             "clients": clients, "steps": results}
            unread = {name: env.cli_read_failures[name] for name in clients if name in env.cli_read_failures}
            if unread:  # only when a client's list could not be read, so every other payload keeps its exact shape
                payload["install_state_unknown"] = unread
        elif args.command == "update":
            report = run_check(env, project, latest_source=args.latest, max_age=0, clients=args.client, source=args.source)
            latest = report["_latest"]
            if args.only in (None, "plugins") and args.source is None:
                from agenthelm_marketplace import add_pin

                add_pin(env, report, DEFAULT_LATEST_URLS)
            origin = report["latest"]["source"]
            recovery = args.recovery_dir
            if args.apply and recovery is None and project is not None:
                recovery = recovery_dir_for(env, "content")
            if args.diff and args.apply:
                raise CheckError(_("--diff 只用于查看，不能与 --apply 同用"))
            flags = [value for flag, paths in (("--append", args.append), ("--confirm-discard", args.confirm_discard),
                                               ("--diff", args.diff), ("--merge", args.merge), ("--pick", args.pick))
                     for path in paths for value in (flag, path)]
            report["market_sync"] = market_pin_sync(env, report, project, args.only)
            steps = update_steps(env, report, project, args.source, home, args.accept, args.keep,
                                 recovery, args.only, content_flags=flags)
            results = execute_steps(steps, apply=args.apply, recovery_root=args.recovery_dir,
                                    child_env=env.child_environment(), env=env)
            for record in results:  # a client whose marketplace can follow the default branch: say how to pin it
                advice = driver_text(record.get("client"), "unchanged_next", UNCHANGED_ADVICE)
                if record["status"] == "unchanged" and advice and not record.get("next"):
                    record["next"] = advice(latest)
            payload = {"ok": step_outcome_ok(results, blockers=args.apply), "applied": args.apply, "latest": origin,
                       "steps": results, "summary": report["summary"], "market_sync": report["market_sync"]}
            backups = [record["result"] for record in results
                       if isinstance(record.get("result"), dict) and record["result"].get("recovery")]
            if args.apply and backups:
                payload["recovery"] = backups[0]["recovery"]
                payload["recovery_files"] = [path for item in backups for path in item.get("recovery_files", [])]
            if not steps:
                content_errors = [item for item in report["content"] if item["status"] == "error"] if args.only != "plugins" else []
                chosen = args.accept or args.keep or args.append or args.confirm_discard or args.diff or args.merge or args.pick
                if content_errors:  # 内容锁坏了不是“没有需要更新的内容”：说明原因并以非零退出
                    payload["ok"] = False
                    payload["message"] = _("项目内容没有检查：{0}。修复或移走这个文件后重试；没有改动任何文件。").format(content_errors[0]["error"])
                elif chosen and args.only != "plugins":  # 用户点名了文件，却没有任何待更新内容：不能装作处理过
                    payload["message"] = _("项目没有内容锁（或内容锁里没有可刷新的内容包），--accept / --keep / --append / --diff / --merge 指定的文件没有被处理；没有改动任何文件。"
                                           "没有内容锁的项目用 {0} fix update-content。").format(CLI)
                elif (lost := missing_region_files(env, project) if args.only != "plugins" else []):
                    # 区块归属文件被删除：refresh 默认跳过缺失文件，不能说「没有需要更新的内容」
                    payload["message"] = _("项目里缺少 {0}（接管项目登记了受管区块）。重建带区块标记的文件：{1} update --only content {2} --apply（缺失文件没有本地内容，不需要 --confirm-discard）。").format(
                        _("、").join(lost), CLI, " ".join(f"--accept {path}" for path in lost))
                elif report["summary"].get("install_state_unknown") and args.only != "content":  # not "nothing to update": nothing was read
                    payload["message"] = _("没有生成更新步骤：{0}").format(
                        " ".join(unreadable_diagnosis(name, reason)["summary"]
                                 for name, reason in report["summary"]["install_state_unknown"].items()))
                else:
                    payload["message"] = _("没有需要更新的内容。")
                    drift = (report.get("language") or {}).get("drift") if args.only != "plugins" else None
                    if drift:  # a language switch changes no version: point at the preview instead of leaving "nothing to do"
                        payload["message"] += " " + user_settings_module().drift_hint(drift, CLI)
                    differing = baseline_less_differences(env, project) if args.only != "plugins" else []
                    if differing and has_content_lock(project):  # check lists them (no baseline in the lock); update has nothing to render for them
                        payload["message"] += _("有 {0} 项无基线差异（内容与模板不同，内容锁里没有基线），"
                                                "请用 {1} update --only content --keep {2}（或 --accept / --append / --merge）逐个处理。").format(len(differing), CLI, differing[0])
                    elif differing:  # no lock: update --only content does not handle named files either, only fix update-content does
                        payload["message"] += _("有 {0} 项无基线差异（内容与模板不同，项目没有内容锁），"
                                                "update --only content 不处理没有内容锁的项目；请用 {1} fix update-content 逐个处理。").format(len(differing), CLI)
            if steps and report["summary"].get("install_state_unknown"):  # other steps exist, but a client's state was not read
                payload["message"] = " ".join(unreadable_diagnosis(name, reason)["summary"]
                                              for name, reason in report["summary"]["install_state_unknown"].items())
        else:  # migrate
            names = set(latest.get("plugins", {}))
            artifacts = legacy_artifacts(env, names)
            selected = active_clients(env, args.client)
            steps = install_steps(env, latest, selected, sorted(names),
                                  args.source, home, args.marketplace_source) if args.install else []
            steps += untouched_steps(env, names, selected, kind="migrate")
            results = execute_steps(steps, apply=args.apply, recovery_root=None,
                                    child_env=env.child_environment(), env=env)
            payload = {"ok": step_outcome_ok(results), "applied": args.apply, "latest": origin,
                       "steps": results, "legacy": artifacts}
            if args.apply and payload["ok"] and artifacts:
                recovery = recovery_dir_for(env, "migrate")
                payload["retired"] = retire_legacy(env, artifacts, recovery)
                payload["recovery"] = str(recovery)
    except (CheckError, OSError, ValueError) as exc:
        if args.output == "json":
            error = {"ok": False, "error": str(exc)}
            if announce and args.command == "doctor":
                announce_doctor(error)
            print(json.dumps(error, ensure_ascii=False))
        else:
            print(f"error: {exc}", file=sys.stderr)
            if announce and args.command == "doctor":
                announce_doctor()
        return 2
    if args.output == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.command == "update" and args.diff:
        content_results = [record for record in payload["steps"] if record.get("kind") == "content"]
        for record in content_results:
            result = record.get("result") or {}
            diffs = result.get("diffs") or {}
            for path, diff in diffs.items():
                if diff:
                    print(diff, end="" if diff.endswith("\n") else "\n")
                else:
                    print(_("（{0} 与新模板没有差异）").format(path))
            if not diffs:
                print(record.get("error") or record.get("blocked") or _("没有可显示的文件差异"))
        if not content_results:
            print(payload.get("message") or _("没有可显示的文件差异"))
    else:
        print(origin_line(payload["latest"]))
        if args.command == "migrate":
            note = migration_language_note(latest.get("migrations", []))
            if note:
                print(note)
        if payload.get("message"):
            print(payload["message"])
        _print_steps(payload["steps"], args.apply)
        for item in payload.get("legacy", []):
            print(_("  [旧安装] {0} {1}: {2}").format(item['kind'], item['name'], item['path']) + (_("（需手动处理）") if item.get("manual") else ""))
        if payload.get("recovery") and args.command == "update":
            print(_("被替换文件的原件已备份到：{0}").format(payload['recovery']))
            for path in payload.get("recovery_files", []):
                print(f"  {path}")
            print(_("还原：把备份目录里的文件按相同的相对路径复制回项目目录（cp -p <备份目录>/<文件> <项目目录>/<文件>）。"))
        elif payload.get("recovery"):
            print(_("旧安装已移入：{0}（含 migration.json 清单，可按清单恢复）").format(payload['recovery']))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(announce=True))
