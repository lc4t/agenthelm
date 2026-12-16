"""Review one launch tuple offline. No executable lookup, shell expansion or implicit trust of project arguments."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import agent_pack_clients as registry
from agent_pack_mcp_discovery import Failure

MAX_PROGRAM = 256 * 1024 * 1024
LAUNCHERS = {"sh", "bash", "zsh", "dash", "fish", "env", "node", "bun", "bunx", "java", "deno", "npm", "npx",
             "pnpm", "yarn", "uv", "uvx", "pip", "pipx", "ruby", "perl", "docker", "podman", "ssh", "curl", "wget"}
FLAGS = {"--stdio", "--read-only", "--quiet", "--no-color"}
OPTIONS = {"--transport": {"stdio"}, "--log-level": {"error", "warn", "info", "warning"}}


def safe_args(args):
    if not isinstance(args, list) or len(args) > 8:
        return False
    if not all(isinstance(arg, str) for arg in args):
        return False
    remaining, seen = iter(args), set()
    for arg in remaining:
        key, sep, value = arg.partition("=")
        if key in seen:
            return False
        seen.add(key)
        if key in FLAGS and not sep:
            continue
        if key not in OPTIONS or (value if sep else next(remaining, None)) not in OPTIONS[key]:
            return False
    return True


def fingerprint(identity, *parts):
    data = json.dumps([identity, *parts], sort_keys=True, separators=(",", ":")).encode()
    return "target-" + hashlib.sha256(data).hexdigest()


def _hash(path, output=None):
    digest = hashlib.sha256()
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_PROGRAM:
            raise Failure("unsafe-executable")
        # The size and identity must remain unchanged throughout the bounded read.
        head = stream.read(512)
        stream.seek(0)
        left = info.st_size
        while left:
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                raise Failure("executable-changed")
            left -= len(chunk)
            digest.update(chunk)
            if output:
                output.write(chunk)
        current = path.stat()
        if (not os.path.samestat(info, current) or info.st_size != current.st_size
                or info.st_mtime_ns != current.st_mtime_ns or info.st_ctime_ns != current.st_ctime_ns):
            raise Failure("executable-changed")
    return digest.hexdigest(), head


def _check(path, projects):
    if (not path.is_absolute() or path.resolve() != path or any(path.is_relative_to(p.resolve()) for p in projects)
            or not path.is_file() or not os.access(path, os.X_OK) or path.stat().st_mode & (stat.S_ISUID | stat.S_ISGID)):
        raise Failure("unsafe-executable")


@dataclass(frozen=True, repr=False)
class Program:
    path: Path
    args: tuple
    sha256: str
    interpreter: Path | None
    interpreter_hash: str | None

    @classmethod
    def inspect(cls, path, args, projects):
        _check(path, projects)
        clients = {name for driver in registry.BUILTIN for name in driver["detect"].get("executables", [])}
        if path.name.lower() in LAUNCHERS | clients or re.fullmatch(r"python[0-9.]*", path.name.lower()):
            raise Failure("unsupported-launcher")
        digest, head = _hash(path)
        interpreter = interpreter_hash = None
        if head.startswith(b"#!"):
            # Do not resolve env, shell scripts or interpreter options from the project.
            match = re.fullmatch(rb"#!(/[^\s]+/python(?:3(?:\.\d+)?)?) -I", head.partition(b"\n")[0])
            if not match:
                raise Failure("unsupported-interpreter")
            interpreter = Path(os.fsdecode(match[1])).resolve(strict=True)
            if interpreter != Path(sys.executable).resolve(strict=True):
                raise Failure("unsupported-interpreter")
            _check(interpreter, projects)
            interpreter_hash, _ = _hash(interpreter)
        elif not head.startswith((b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")):
            raise Failure("unsupported-program")
        return cls(path, tuple(args), digest, interpreter, interpreter_hash)

    def argv(self, scratch):
        # Run a verified private image. Replacing the original after this copy cannot redirect exec.
        copy = Path(scratch) / self.path.name
        with copy.open("xb") as output:
            digest, _ = _hash(self.path, output)
        if digest != self.sha256:
            raise Failure("executable-changed")
        copy.chmod(0o500)
        prefix = []
        if self.interpreter:
            if _hash(self.interpreter)[0] != self.interpreter_hash:
                raise Failure("interpreter-changed")
            prefix = [str(self.interpreter), "-I"]
        return [*prefix, str(copy), *self.args]
