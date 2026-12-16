"""One project-local numbering in the external Assets cache, shared by WF and Project."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import stat
import sys
import tempfile
import time
from pathlib import Path

import asset_cache as cache
import asset_policy
import assets
import private_paths
from i18n_orchestrator import _

MAX_AGE = 24 * 60 * 60
# A temporary policy/rules change can disappear without a rebuild. Once this
# process has rejected a stale issuance, require a new search even after rollback.
_stale_batches: dict[Path, str] = {}


class _Batch(list):
    """Keep the exact issuance with an interactive list, outside its JSON fields."""

    def __init__(self, rows, snapshot):
        super().__init__(rows)
        self.snapshot = snapshot


def _scope(project: assets.Project) -> str:
    """Bind numbers to the directory, scan policy and exact index generation."""
    return assets.number_scope(project.root, project.roots, project._cache_dir() / assets.DB_NAME)


def _rows(groups: list[dict]) -> list[dict]:
    return [{key: group[key] for key in ("path", "name", "title", "modified", "versions")} for group in groups]


def _digest(project: assets.Project, rows: list[dict]) -> str:
    """Also detect a replacement with the same name, size and modification time."""
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode())
    for group in rows:
        for item in (group, *group["versions"]):
            relative = Path(item["path"])
            target = project.root / relative
            if relative.is_absolute() or ".." in relative.parts or target.resolve(strict=True) != target:
                raise assets.AssetError(_("索引可能过期：重新查找一次"), "stale")
            info = target.stat()
            if not stat.S_ISREG(info.st_mode):
                raise assets.AssetError(_("索引可能过期：重新查找一次"), "stale")
            digest.update(f"{info.st_dev}:{info.st_ino}:{info.st_ctime_ns}\n".encode())
    return digest.hexdigest()


def save_last(project: assets.Project, groups: list[dict]) -> list[dict]:
    """Retain the list layout for older readers. Never persist query text or action history."""
    directory = project.state_dir()
    rows = _rows(groups)
    if not rows:
        clear_last(project)
        return _Batch(groups, None)
    with assets.cache_write(project.root, directory) as guard:
        cache.require("cache_owner" in guard.meta)
        assets.validate_result_paths(project, (item["path"] for group in rows for item in (group, *group["versions"])))
        snapshot = {"scope": _scope(project), "saved": time.time(), "digest": _digest(project, rows),
                    "batch": secrets.token_hex(16)}
        rows[0]["snapshot"] = snapshot
        fd, name = tempfile.mkstemp(dir=directory)
        info = os.fstat(fd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                rows[0]["seal"] = cache.seal(guard.owner, info, cache.numbered_bytes(rows))
                json.dump(rows, stream, ensure_ascii=False)
            guard.check()
            cache.require(os.path.samestat(info, Path(name).lstat()))
            os.replace(name, directory / assets.LAST_NAME)
        finally:
            if os.path.lexists(name) and os.path.samestat(info, Path(name).lstat()):
                Path(name).unlink()
    return _Batch(groups, snapshot)


def clear_last(project: assets.Project) -> None:
    """Invalidate numbers before querying, including when a query subsequently fails."""
    if project.static_check:
        raise assets.AssetError(_("图查询参数无效，请查看 --help"), "invalid-request")
    try:
        directory = project._cache_dir()
        if os.path.lexists(directory / assets.LAST_NAME):
            with assets.cache_write(project.root, directory) as guard:
                guard.remove([assets.LAST_NAME])
    except OSError as exc:
        raise assets.AssetError(_("无法更新上一次查找结果"), "cache-error") from exc


def load_last(project: assets.Project, expected: list[dict] | None = None) -> list[dict]:
    """Reject the entire batch on any mismatch. Never renumber the surviving rows."""
    try:
        path = project.state_dir() / assets.LAST_NAME
        with path.open(encoding="utf-8") as stream:
            issued = os.fstat(stream.fileno())
            rows = json.load(stream, object_pairs_hook=private_paths.unique_object)
        if not isinstance(rows, list) or not rows:
            return []
        if rows[0].pop("seal") != cache.seal(assets._meta_for(project)["cache_owner"], issued, cache.numbered_bytes(rows)):
            return []
        snapshot = rows[0].pop("snapshot")
        now = time.time()
        if not (0 <= now - snapshot["saved"] <= MAX_AGE and 0 <= now - path.stat().st_mtime <= MAX_AGE):
            return []
        asset_policy.choice(project.root)
        if (snapshot["saved"] <= asset_policy.last_rejection.get(project.root, -1)
                or snapshot["scope"] != _scope(project)):
            return []
        if isinstance(expected, _Batch) and snapshot != expected.snapshot:
            return []
        if expected is not None and rows != _rows(expected):
            return []
        batch = snapshot.get("batch")
        if not isinstance(batch, str) or batch == _stale_batches.get(path):
            return []
        if assets.status(project)["status"] != "fresh":
            _stale_batches[path] = batch
            return []
        # Consult the current Assets view even when the listing fingerprint is unchanged.
        # A filtered search may have selected an older member of a version family.
        current = assets.find(project, [], limit=sys.maxsize, refresh=False)["results"]
        visible = {item["path"] for group in current for item in (group, *group["versions"])}
        if any(item["path"] not in visible for group in rows for item in (group, *group["versions"])):
            return []
        if snapshot["scope"] != _scope(project) or snapshot["digest"] != _digest(project, rows):
            return []
        return _Batch(rows, snapshot) if os.path.samestat(issued, path.lstat()) else []
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, sqlite3.Error, assets.AssetError):
        return []


def _query(project: assets.Project, query, *args, **options) -> dict:
    clear_last(project)
    result = query(project, *args, **options)
    try:
        result["results"] = save_last(project, result["results"])
        return result
    except OSError as exc:
        raise assets.AssetError(_("无法更新上一次查找结果"), "cache-error") from exc


def search(project: assets.Project, terms: list[str], **options) -> dict:
    return _query(project, assets.find, terms, **options)


def recent(project: assets.Project, *, limit: int = 15) -> dict:
    return _query(project, assets.recent, limit=limit)
