"""Discovery shared by explicitly trusted MCP transports. No shell, project cwd, inherited secrets or tool calls."""
from __future__ import annotations

import json
import os
import re
import select
import signal
import subprocess
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from functools import cache
from pathlib import Path

import agent_pack_config as core
from agent_pack_capability_state import strict_json

PROTOCOL = "2025-11-25"
MAX_BYTES = 1024 * 1024
MAX_PAGES = 32
MAX_TOOLS = 1024
TIMEOUT = 5.0


class Failure(Exception):
    """Only internal reason codes cross the wire boundary."""


def decode(raw):
    try:
        return strict_json(raw)
    except (ValueError, RecursionError):
        raise Failure("invalid-response") from None


def wait_ready(fd, deadline, *, write=False):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Failure("timeout")
    readable, writable, _ = select.select([] if write else [fd], [fd] if write else [], [], remaining)
    if not readable and not writable:
        raise Failure("timeout")


class Wire:
    def __init__(self, process, deadline):
        self.reader = process.stdout.fileno()
        self.writer = process.stdin.fileno()
        os.set_blocking(self.writer, False)
        self.deadline = deadline
        self.buffer = bytearray()
        self.remaining = MAX_BYTES
        self.notifications = 0

    def send(self, method, params, request_id=None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        data = (json.dumps(message, separators=(",", ":")) + "\n").encode()
        while data:
            wait_ready(self.writer, self.deadline, write=True)
            data = data[os.write(self.writer, data):]

    def request(self, method, params, request_id):
        self.send(method, params, request_id)
        while True:
            while b"\n" not in self.buffer:
                wait_ready(self.reader, self.deadline)
                chunk = os.read(self.reader, 65536)
                if not chunk:
                    raise Failure("unexpected-eof")
                self.remaining -= len(chunk)
                if self.remaining < 0:
                    raise Failure("output-limit")
                self.buffer.extend(chunk)
            line, _, self.buffer = self.buffer.partition(b"\n")
            reply = decode(line)
            result = self.validate(reply, request_id)
            if result is not None:
                return result

    def validate(self, reply, request_id):
        require(isinstance(reply, dict) and reply.get("jsonrpc") == "2.0")
        if "method" in reply:
            # Never service server-initiated requests, e.g. sampling, roots, elicitation.
            if "id" in reply:
                raise Failure("server-request")
            require(isinstance(reply["method"], str) and reply["method"].startswith("notifications/")
                    and not {"result", "error"}.intersection(reply))
            self.notifications += 1
            if self.notifications > 32:
                raise Failure("notification-limit")
            return None
        require(type(reply.get("id")) is int and reply["id"] == request_id)
        if "error" in reply:
            error = reply["error"]
            require("result" not in reply and isinstance(error, dict) and type(error.get("code")) is int
                    and isinstance(error.get("message"), str))
            raise Failure("server-error")
        require(isinstance(reply.get("result"), dict))
        return reply["result"]


def require(valid):
    if not valid:
        raise Failure("invalid-response")


@contextmanager
def _session(executable, deadline):
    if os.name != "posix":
        raise Failure("unsupported-platform")
    # Use one physical path for the verified copy, cwd and the child's environment.
    root = Path(tempfile.gettempdir()).resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        try:
            argv = executable.argv(scratch)
            if time.monotonic() >= deadline:
                raise Failure("timeout")
            proc = subprocess.Popen(argv, shell=False, cwd=scratch, start_new_session=True,
                                    env={"HOME": scratch, "TMPDIR": scratch, "PATH": "/usr/bin:/bin"},
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            raise Failure("launch-failed") from None
        try:
            yield Wire(proc, deadline)
        finally:
            proc.stdin.close()
            proc.stdout.close()
            # Give the server a chance to exit on EOF. Some restricted hosts only allow signalling our child.
            try:
                proc.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except PermissionError:
                    proc.kill()
                except ProcessLookupError:
                    pass
                proc.wait(timeout=0.5)


def empty(source, reason="not-requested"):
    return {"source": source, "connected": "unknown", "state": "unknown", "count": None,
            "tools": [], "pages": 0, "reason": reason, "next": "inspect-client"}


def tool_name(name):
    require(isinstance(name, str) and name.strip() and len(name) <= 128)
    if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,63}", name) or core.looks_like_token(name)
            or core.SECRET_NAME_RE.search(name) or core.SECRET_VALUE_RE.search(name)
            or re.search(r"[a-zA-Z0-9]{24}", name) or core.TOKEN_PREFIX_RE.match(name)):
        return None
    return name


# Only short, single-purpose prose is eligible. Check the whole input before truncating.
_SENSITIVE = re.compile(
    r"api[ _-]?key|private[ _-]?key|\b(?:basic|digest)\s+|\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|eyJ)|"
    r"\b[A-Za-z0-9_-]{24,}|\d{8}|\b(?:\d{1,3}\.){3}\d{1,3}", re.I)
_INSTRUCTION = re.compile(r"\b(?:run|call|send)\b", re.I)
_PROSE = re.compile(r"[a-zA-Z0-9\u3400-\u9fff\u3001\u3002 !?,.()‘’“”'-]+")


@cache
def _screen():
    """Always screen both languages. A missing or damaged word list disables disclosure."""
    try:
        terms = strict_json(Path(__file__).with_name("tool-description-screen.json").read_bytes())
        if isinstance(terms, dict) and all(isinstance(terms.get(key), list) and terms[key]
                                           and all(isinstance(w, str) and w for w in terms[key])
                                           for key in ("sensitive", "instruction")):
            return terms
    except (OSError, ValueError, RecursionError):
        pass
    return None


def display_tool(tool, expand):
    name = tool_name(tool.get("name"))
    shown = {"name": name, "description": None}
    if not expand:
        return shown
    shown["untrusted"] = True
    text = tool.get("description")
    if text is None or text == "":
        reason = "absent"
    elif not isinstance(text, str) or len(text) > 4096:
        reason = "invalid-or-oversized"
    else:
        original = text.strip()
        text = unicodedata.normalize("NFKC", text)
        terms, folded = _screen(), text.casefold()
        if not terms:
            reason = "screen-unavailable"
        elif any(unicodedata.category(c).startswith("C") for c in text):
            reason = "control-characters"
        elif (_SENSITIVE.search(text) or core.SECRET_VALUE_RE.search(text)
              or any(word in folded for word in terms["sensitive"])):
            reason = "sensitive"
        elif _INSTRUCTION.search(text) or any(word in folded for word in terms["instruction"]):
            reason = "instruction-like"
        elif not _PROSE.fullmatch(text) or not text.strip() or re.search(r"\w+\.\w+", text):
            reason = "non-prose"
        else:
            shown["description"] = original[:256]
            reason = "truncated" if len(original) > 256 else "shown"
    shown["description_reason"] = reason
    return shown


def _tool(tool, expand=False):
    require(isinstance(tool, dict) and isinstance(tool.get("inputSchema"), dict)
            and tool["inputSchema"].get("type") == "object")
    return display_tool(tool, expand)


def _list(wire, result, expand):
    init = wire.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                       "clientInfo": {"name": "agenthelm-inventory", "version": "1"}}, 1)
    info, capabilities = init.get("serverInfo"), init.get("capabilities")
    require(isinstance(info, dict) and all(isinstance(info.get(k), str) and info[k] for k in ("name", "version"))
            and isinstance(capabilities, dict) and isinstance(init.get("protocolVersion"), str))
    if init["protocolVersion"] != PROTOCOL:
        raise Failure("unsupported-protocol")
    wire.send("notifications/initialized", {})
    result.update(connected="yes", protocol=PROTOCOL)
    if "tools" not in capabilities:
        raise Failure("tools-not-advertised")
    require(isinstance(capabilities["tools"], dict))
    params, cursors, names = {}, set(), set()
    for page in range(MAX_PAGES):
        data = wire.request("tools/list", params, page + 2)
        tools = data.get("tools")
        require(isinstance(tools, list))
        if len(names) + len(tools) > MAX_TOOLS:
            raise Failure("tool-limit")
        batch = []
        for item in tools:
            batch.append(_tool(item, expand))
            if item["name"] in names:
                raise Failure("duplicate-tool")
            names.add(item["name"])
        result["pages"] += 1
        result["tools"].extend(batch)
        if "nextCursor" not in data:
            result.update(state="complete", count=len(names), reason=None, next="compare-client")
            return
        cursor = data["nextCursor"]
        require(isinstance(cursor, str) and 0 < len(cursor) <= 2048)
        if cursor in cursors:
            raise Failure("cursor-loop")
        cursors.add(cursor)
        params = dict(cursor=cursor)
    raise Failure("page-limit")


def discover(executable, *, expand=False, remote=False):
    """Caller validates scope, identity and consent. The executable is user-selected, never built from config."""
    if remote:
        from agent_pack_mcp_http import session
    else:
        session = _session
    result = empty("independent-https" if remote else "independent-stdio")
    try:
        with session(executable, time.monotonic() + TIMEOUT) as wire:
            _list(wire, result, expand)
        return result
    except Failure as exc:
        reason = exc.args[0]
    except (OSError, ValueError, subprocess.SubprocessError):
        reason = "transport-error"
    result.update(state="partial" if result["pages"] else "unknown", count=None, reason=reason, next="review-server")
    if reason in ("authorization-required", "forbidden"):
        result.update(authorized="required" if reason == "authorization-required" else "denied",
                      next="authorize-in-client")
    return result
