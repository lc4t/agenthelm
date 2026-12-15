"""Optimistic local file transactions for reviewed edits. No config values in public receipts."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from agent_pack_capability_state import strict_json
from agent_pack_store_read import MAX_CONFIG


class Changed(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def directories(path: Path, writable=False):
    """Bind the whole existing chain, including the nearest parent of an absent file."""
    chain = []
    for parent in reversed(path.parents):
        try:
            s = parent.lstat()
        except FileNotFoundError:
            break
        if not stat.S_ISDIR(s.st_mode):
            raise Changed("unsafe-parent")
        chain.append((s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid))
    if writable:
        parent = list(reversed(path.parents))[len(chain) - 1]
        if not chain[-1][2] & 0o222 or not os.access(parent, os.W_OK | os.X_OK):
            raise Changed("not-writable")
    return tuple(chain)


def identity(s):
    return (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid, s.st_nlink, s.st_mtime_ns, s.st_ctime_ns)


@dataclass(frozen=True)
class Tree:
    """A file, literal link or complete directory. Rename changes the root ctime only."""
    parents: tuple
    content: str
    objects: str

    def check(self, path, *, moved=False):
        current = tree(path)
        if (current is None or self.content != current.content or self.objects != current.objects
                or not moved and self.parents != current.parents):
            raise Changed("tree-changed")


def tree(path):
    parents = directories(path)
    rows, keys = [], []

    def visit(item, info):
        mode = info.st_mode
        value = None
        if stat.S_ISLNK(mode):
            value = os.readlink(item)
        elif stat.S_ISREG(mode):
            with item.open("rb") as stream:
                if identity(os.fstat(stream.fileno())) != identity(info):
                    raise Changed("changed")
                value = hashlib.file_digest(stream, "sha256").hexdigest()
        elif stat.S_ISDIR(mode):
            for child in sorted(item.iterdir()):
                visit(child, child.lstat())
        else:
            raise Changed("unsafe-tree")
        if identity(info) != identity(item.lstat()):
            raise Changed("changed")
        rows.append((str(item.relative_to(path)), mode, value))
        keys.append(identity(info)[:-1] if item == path else identity(info))

    try:
        root = path.lstat()
    except FileNotFoundError:
        return None
    visit(path, root)
    if directories(path) != parents:
        raise Changed("changed")
    return Tree(parents, digest(rows), digest(keys))


def move_checked(path, target, expected, *, restoring=False):
    """Keep the bytes even on rollback. Never recursively delete a published tree."""
    expected.check(path, moved=restoring)
    if restoring and directories(target) != expected.parents:
        raise Changed("restore-parent")
    if tree(target) is not None:
        raise Changed("restore-conflict")
    os.rename(path, target)
    expected.check(target, moved=not restoring)


@dataclass(frozen=True)
class File:
    path: Path
    parents: tuple
    key: tuple
    raw: bytes | None
    writable: bool

    @property
    def mode(self):
        return stat.S_IMODE(self.key[2]) if self.key else 0o600

    @property
    def token(self):
        return digest((self.path, self.parents, self.key, hashlib.sha256(self.raw or b"").hexdigest()))

    def object(self):
        value = strict_json(self.raw) if self.raw is not None else {}
        if not isinstance(value, dict):
            raise Changed("invalid-config")
        # Reject overflowing numbers before any pretty-print or merge.
        json.dumps(value, allow_nan=False)
        return value

    def check(self):
        if self != capture(self.path, self.writable):
            raise Changed("changed")


def capture(path, writable=False):
    parents = directories(path, writable)
    try:
        s = path.lstat()
    except FileNotFoundError:
        return File(path, parents, (), None, writable)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_size > MAX_CONFIG:
        raise Changed("unsafe-file")
    if writable and (not s.st_mode & 0o222 or not os.access(path, os.W_OK)
                     or hasattr(os, "geteuid") and s.st_uid != os.geteuid()):
        raise Changed("not-writable")
    with path.open("rb") as f:
        if identity(os.fstat(f.fileno())) != identity(s):
            raise Changed("changed")
        raw = f.read(MAX_CONFIG + 1)
    if identity(path.lstat()) != identity(s) or directories(path) != parents:
        raise Changed("changed")
    return File(path, parents, identity(s), raw, writable)


# Existing atomic JSON/bytes writers call this *after* staging and immediately before replacement.
_check = ContextVar("agent_pack_commit_check", default=None)


def before_replace(path):
    check = _check.get()
    if check:
        check(path)


class Transaction:
    def __init__(self, files, validate=None):
        self.originals = dict(files)
        self.current = dict(files)
        self.validate = validate
        self.touched = []
        self.created = []

    def check(self):
        if self.validate:
            self.validate()
        for file in self.current.values():
            file.check()

    def write(self, label, raw, *, writer=None, mode=None, before_commit=None):
        import agent_pack_native_package as native

        self.check()
        file = self.current[label]
        path = file.path
        mode = file.mode if mode is None else mode
        for directory in reversed(path.parents):
            if not directory.exists():
                directory.mkdir(mode=0o700)
                self.created.append((directory, directories(directory / "child")))
                for key, old in self.current.items():
                    if directory in old.path.parents:
                        fresh = capture(old.path, old.writable)
                        if fresh.raw is not None or fresh.parents[:-1] != old.parents:
                            raise Changed("changed")
                        self.current[key] = fresh

        def check(actual):
            if actual != path:
                raise Changed("wrong-path")
            if before_commit:
                before_commit()
            self.check()

        token = _check.set(check)
        try:
            self.check()
            if writer:
                writer()
            else:
                native._restore_bytes(path, raw, mode)
        finally:
            _check.reset(token)
            # A writer can raise after a successful rename. Never adopt someone else's bytes.
            try:
                after = capture(path, file.writable)
                if (after.raw == raw and (raw is None or after.mode == mode)
                        and after.parents == self.current[label].parents):
                    self.current[label] = after
                    if label not in self.touched:
                        self.touched.append(label)
                elif after != self.current[label]:
                    raise Changed("readback-mismatch")
            except Exception:
                if label not in self.touched:
                    self.touched.append(label)
                raise
        if self.current[label].raw != raw:
            raise Changed("readback-mismatch")
        self.check()

    def json(self, label, data, *, writer=None, mode=None):
        import agent_pack_config as core
        file = self.current[label]
        mode = file.mode if mode is None else mode
        raw = (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
        self.write(label, raw, mode=mode, writer=writer or (lambda: core._write_json_atomic(file.path, data, mode=mode)))

    def rollback(self):
        import agent_pack_native_package as native
        restored, missing = [], []
        for label in reversed(self.touched):
            old, expected = self.originals[label], self.current[label]
            try:
                expected.check()
                token = _check.set(lambda path: expected.check())
                try:
                    native._restore_bytes(old.path, old.raw, old.mode)
                finally:
                    _check.reset(token)
                actual = capture(old.path)
                if actual.raw != old.raw or actual.mode != old.mode:
                    raise Changed("restore-failed")
                restored.append(label)
            except Exception:
                missing.append(label)
        for directory, parents in reversed(self.created):
            try:
                if directories(directory / "child") != parents:
                    raise Changed("parent-changed")
                directory.rmdir()
            except (Changed, OSError):
                missing.append("parent:" + directory.name)
        return {"restored": restored, "unrestored": missing}


def failure(exc, evidence=None):
    evidence = evidence or {"restored": [], "unrestored": []}
    partial = bool(evidence["unrestored"])
    return {"status": "partial" if partial else "rolled-back", "written": partial,
            "reason": type(exc).__name__, **evidence}
