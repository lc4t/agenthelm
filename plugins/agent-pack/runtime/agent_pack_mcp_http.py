"""Streamable HTTP discovery over direct verified HTTPS. One origin, one pinned public IPv4, no redirects or login."""
from __future__ import annotations

import http.client
import ipaddress
import json
import queue
import re
import socket
import ssl
import threading
import time
from contextlib import closing, contextmanager
from urllib.parse import urlsplit

from agent_pack_mcp_discovery import Failure, MAX_BYTES, PROTOCOL, Wire, decode, require


def endpoint(url):
    if not isinstance(url, str) or len(url) > 512 or not re.fullmatch(
            r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:/[A-Za-z0-9_-]{1,48})*/?", url):
        raise Failure("unsafe-endpoint")
    parts = urlsplit(url)
    if (len(parts.hostname) > 253 or parts.hostname.endswith((".local", ".localhost", ".internal", ".home.arpa"))
            or re.search(r"secret|token|passwd|password|api[_-]?key|sk-|[a-zA-Z0-9]{24}", parts.path, re.I)):
        raise Failure("unsafe-endpoint")
    return parts.hostname, parts.path or "/"


def _left(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise Failure("timeout")
    return seconds


def _resolve(host, deadline):
    # A stalled resolver can finish in the background. Only this calling thread may open the socket.
    done = queue.Queue(maxsize=1)

    def lookup():
        try:
            addresses = socket.getaddrinfo(host + ".", 443, socket.AF_INET, socket.SOCK_STREAM)
            done.put([ipaddress.IPv4Address(a[4][0]) for a in addresses])
        except (OSError, ValueError):
            done.put([])

    threading.Thread(target=lookup, daemon=True).start()
    try:
        addresses = done.get(timeout=_left(deadline))
    except queue.Empty:
        raise Failure("timeout") from None
    if not addresses:
        raise Failure("resolution-failed")
    if any(not a.is_global or a.is_multicast or a.is_reserved for a in addresses):
        raise Failure("nonpublic-endpoint")
    return str(addresses[0])


@contextmanager
def _post(host, address, path, deadline, body, headers):
    # No ambient proxy, netrc, cookies, client certificate, SSLKEYLOGFILE or second DNS lookup.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
        tcp.settimeout(_left(deadline))
        tcp.connect((address, 443))
        tcp.settimeout(_left(deadline))
        with context.wrap_socket(tcp, server_hostname=host) as tls:
            def expire():
                try:
                    tls.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            # Per-read timeouts alone do not bound a peer that trickles bytes.
            timer = threading.Timer(_left(deadline), expire)
            timer.start()
            try:
                with closing(http.client.HTTPSConnection(host, context=context, timeout=_left(deadline))) as conn:
                    conn.sock = tls
                    conn.auto_open = False
                    conn.request("POST", path, body, headers)
                    with conn.getresponse() as response:
                        yield response
            finally:
                timer.cancel()


class HttpWire(Wire):
    def __init__(self, url, deadline):
        self.host, self.path = endpoint(url)
        self.address = _resolve(self.host, deadline)
        self.deadline = deadline
        self.remaining = MAX_BYTES
        self.notifications = 0
        self.session_id = None

    def _read(self, response, *, line=False):
        _left(self.deadline)
        chunk = (response.readline if line else response.read)(self.remaining + 1)
        _left(self.deadline)
        self.remaining -= len(chunk)
        if self.remaining < 0:
            raise Failure("output-limit")
        if not line and response.length:
            raise Failure("unexpected-eof")
        return chunk

    def _events(self, response, request_id):
        # POST response events only. No legacy SSE endpoint, reconnect, retry or URL from a server.
        data = []
        while True:
            line = self._read(response, line=True)
            if not line:
                raise Failure("unexpected-eof")
            line = line.rstrip(b"\r\n")
            if line.startswith(b"data:"):
                data.append(line[5:].lstrip(b" "))
            elif not line and data:
                payload = b"\n".join(data)
                data.clear()
                if payload:
                    result = self.validate(decode(payload), request_id)
                    if result is not None:
                        return result

    def send(self, method, params, request_id=None):
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        if method != "initialize":
            headers["MCP-Protocol-Version"] = PROTOCOL
            if self.session_id:
                headers["MCP-Session-Id"] = self.session_id
        body = json.dumps(message, separators=(",", ":")).encode()
        with _post(self.host, self.address, self.path, self.deadline, body, headers) as response:
            if response.status == 401:
                raise Failure("authorization-required")
            if response.status == 403:
                raise Failure("forbidden")
            if 300 <= response.status < 400:
                raise Failure("redirect-refused")
            if response.status == 404 and self.session_id:
                raise Failure("session-expired")
            if request_id is None:
                require(response.status == 202 and not self._read(response))
                return
            if response.status != 200:
                raise Failure("http-error")
            sessions = response.headers.get_all("MCP-Session-Id", [])
            if sessions:
                require(len(sessions) == 1 and re.fullmatch(r"[!-~]{1,512}", sessions[0])
                        and (method == "initialize" or sessions[0] == self.session_id))
                self.session_id = sessions[0]
            content_type = response.headers.get_content_type()
            if content_type == "text/event-stream":
                return self._events(response, request_id)
            require(content_type == "application/json")
            result = self.validate(decode(self._read(response)), request_id)
            require(result is not None)
            return result

    request = send


@contextmanager
def session(url, deadline):
    try:
        yield HttpWire(url, deadline)
    except (http.client.HTTPException, OSError, ValueError) as exc:
        if isinstance(exc, TimeoutError) or time.monotonic() >= deadline:
            raise Failure("timeout") from None
        raise Failure("transport-error") from None
