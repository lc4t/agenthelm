"""Local indexing preference and bounded classification for the asset registry."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

import private_paths
from i18n_orchestrator import _


class AssetError(Exception):
    def __init__(self, message: str, code: str = "invalid-request") -> None:
        super().__init__(message)
        self.code = code


MODES = ("include", "exclude")
RULES = 4  # Reproject shared document identities previously masked by a namesake.
HEADER_LIMIT = 65536
# Process-local only. A static rejection must never create a revocation file.
last_rejection: dict[Path, float] = {}


def key(root: Path) -> str:
    return hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:16]


def choice_path(root: Path) -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    directory = base / "agenthelm/assets"
    path = directory / (key(root) + ".json")
    if (not base.is_absolute() or path.is_relative_to(root) or root in path.resolve().parents
            or directory.is_symlink() or path.is_symlink()):
        raise AssetError(_("收录选择必须保存在项目外的安全目录"), "state-invalid")
    return path


def choice(root: Path, mode: str | None = None) -> str:
    """Persist before rebuilding, independently of cache deletion and rebuild success."""
    try:
        path = choice_path(root)
        directory = path.parent
        if mode is None:
            try:
                mode = private_paths.read_config(path)["private_mode"]
            except FileNotFoundError:
                return "legacy"
            if mode not in MODES:
                raise ValueError
        else:
            if mode not in MODES:
                raise ValueError
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as tmp:
                json.dump({"private_mode": mode}, tmp)
            try:
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return mode
    except AssetError:
        last_rejection[root] = time.time()
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        last_rejection[root] = time.time()
        raise AssetError(_("无法读写项目收录选择，请显式选择后重建"), "choice-invalid") from exc


def classify(path: Path, inherited: str) -> tuple[str, str]:
    """Read only front matter. A missing Case declaration is never public by default."""
    try:
        with path.open("rb", buffering=0) as stream:
            prefix = stream.read(3)
            if prefix == b"\xef\xbb\xbf":
                prefix = stream.read(3)
            if prefix != b"---":
                return inherited, ""
            if stream.readline(4).strip():
                return "malformed", ""
            lines = []
            remaining = HEADER_LIMIT
            while remaining:
                line = stream.readline(remaining)
                if not line:
                    break
                remaining -= len(line)
                if line.rstrip() == b"---":
                    break
                lines.append(line.decode("utf-8"))
            else:
                return "malformed", ""
            if not line or line.rstrip() != b"---":
                return "malformed", ""
    except (OSError, UnicodeError):
        return "malformed", ""
    fields = [line.strip() for line in lines if re.match(r"""^\s*['"]?sensitivity\b""", line, re.I)]
    if len(fields) > 1:
        return "conflict", ""
    header = "---\n" + "".join(lines) + "---\n"
    if not fields:
        return inherited, header
    match = re.fullmatch(r"""sensitivity:\s*(['"]?)([\w-]+)\1""", fields[0])
    if not match:
        return "malformed", ""
    level = match[2]
    if level not in ("shared", "private", "local-only"):
        return "unknown", header
    if inherited in ("private", "local-only", "malformed", "conflict") and level == "shared":
        return "conflict", header
    return level, header
