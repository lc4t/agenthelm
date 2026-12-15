"""Exercise Python HTTP framing with a memory-only TLS peer and a selected Claude Agent SDK sample."""
from __future__ import annotations

import io
import json
import socket
import subprocess
from unittest import mock

from test_inventory_observe import Fixture
import agent_pack_capability_probe as probe
import agent_pack_capability_state as state
import agent_pack_mcp_discovery as mcp
import agent_pack_mcp_http as transport
import agent_pack_static_inventory as static

ENDPOINT = "https://docs.example/mcp"


class StreamableTests(Fixture):
    def setUp(self):
        super().setUp()
        self.config = self.project / ".mcp.json"
        self.write_config()
        self.requests = []
        self.mode = "pages"

        def patch(obj, attr, **kwargs):
            manager = mock.patch.object(obj, attr, **kwargs)
            self.addCleanup(manager.stop)
            return manager.start()

        patch(subprocess, "Popen", side_effect=AssertionError)
        self.dns = patch(socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("1.1.1.1", 443))])
        self.tcp = patch(socket, "socket").return_value.__enter__.return_value
        patch(transport.ssl.SSLContext, "load_default_certs")
        self.wrap = patch(transport.ssl.SSLContext, "wrap_socket", side_effect=self.peer)

    def write_config(self, **changes):
        self.write(self.config, {"mcpServers":{"docs":dict({"type":"http", "url":ENDPOINT}, **changes)}})
        report = static.observe_projects(self.home, [self.project], ["claude"])
        row = report["mcps"][0]
        self.binding = dict(project_id=row["project_id"], ref=row["ref"], revision=row["revision"],
                            snapshot_id=report["snapshot_id"])

    def peer(self, tcp, server_hostname):
        self.assertIs(tcp, self.tcp)
        self.assertEqual(server_hostname, "docs.example")
        self.tcp.connect.assert_called_with(("1.1.1.1", 443))
        tls = mock.MagicMock()
        tls.__enter__.return_value = tls
        sent = bytearray()
        tls.sendall.side_effect = sent.extend

        def reply(*args, **kwargs):
            head, raw = sent.split(b"\r\n\r\n", 1)
            headers = head.decode().lower()
            self.assertTrue(headers.startswith("post /mcp http/1.1"))
            self.assertIn("host: docs.example", headers)
            self.assertIn("accept: application/json, text/event-stream", headers)
            for forbidden in ("authorization", "cookie", "x-private", "proxy-", "referer"):
                self.assertNotIn(forbidden, headers)
            msg = json.loads(raw)
            method = msg["method"]
            self.requests.append(method)
            status, additional, mime = 200, "", "application/json"
            if method == "initialize":
                self.assertNotIn("mcp-session-id", headers)
                result = {"capabilities":{"tools":{}}, "protocolVersion":mcp.PROTOCOL,
                          "serverInfo":{"name":"private", "version":"1"}}
                additional = "MCP-Session-Id: private-session\r\nSet-Cookie: private\r\n"
            else:
                self.assertIn("mcp-protocol-version: " + mcp.PROTOCOL, headers)
                self.assertIn("mcp-session-id: private-session", headers)
                if method == "notifications/initialized":
                    return io.BytesIO(b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\n\r\n")
                self.assertEqual(method, "tools/list")
                second = msg["params"].get("cursor") == "private-cursor"
                tool = {"name":"find" if second else "read", "inputSchema":{"type":"object"},
                        "description":"查询文档。" if second else "Cookie: private"}
                result = {"tools":[] if self.mode == "zero" else [tool]}
                if self.mode != "zero" and not second:
                    result["nextCursor"] = "private-cursor"
                if second and self.mode == "partial":
                    status = 401
            if isinstance(self.mode, int):
                status = self.mode
            body = json.dumps({"jsonrpc":"2.0", "id":msg["id"], "result":result})
            if status != 200:
                body = "private"
                additional += "Location: https://private.example/mcp\r\nWWW-Authenticate: Bearer private\r\n"
            elif method == "tools/list":
                mime = "text/event-stream"
                body = ': keepalive\n\ndata: {"jsonrpc":"2.0","method":"notifications/message"}\n\ndata: ' + body + '\n\n'
            return io.BytesIO((f"HTTP/1.1 {status} Status\r\n{additional}Content-Type: {mime}; charset=utf-8\r\n"
                               f"Content-Length: {len(body)}\r\n\r\n" + body).encode())

        if self.mode == "timeout":
            tls.sendall.side_effect = TimeoutError("private")
        tls.makefile.side_effect = reply
        return tls

    def observe(self, **opts):
        return probe.probe(self.home, [self.project], clients=["claude"], **self.binding, **opts)

    def run_probe(self, mode, **opts):
        self.mode = mode
        self.requests.clear()
        review = self.observe(trust_https=ENDPOINT, prepare_probe=True)
        self.assertFalse(self.requests)
        report = self.observe(trust_https=ENDPOINT, expect_target=review["target_digest"], expand_tools=True, **opts)
        for value in ("private", "docs.example", "Bearer", "Cookie:"):
            self.assertNotIn(value, json.dumps(report) + probe.render_text(report))
        return report

    def test_post_json_and_event_stream_no_cookies_or_redirects(self):
        report = self.run_probe("pages")
        self.assertEqual(self.requests, ["initialize","notifications/initialized","tools/list","tools/list"])
        self.dns.assert_called_once_with("docs.example.", 443, socket.AF_INET, socket.SOCK_STREAM)
        independent = report["independent"]
        self.assertEqual((independent["count"], independent["state"]), (2, "complete"))
        self.assertIsNone(independent["tools"][0]["description"])
        self.assertEqual(independent["tools"][1]["description"], "查询文档。")
        self.assertEqual(report["status"]["connected"]["state"], "unknown")
        self.assertEqual(self.run_probe("zero")["independent"]["count"], 0)
        for mode, reason in ((401, "authorization-required"), (403, "forbidden"), (307, "redirect-refused"),
                             (500, "http-error"), ("timeout", "timeout"), ("partial", "authorization-required")):
            with self.subTest(mode=mode):
                result = self.run_probe(mode)
                side = result["independent"]
                self.assertEqual((side["reason"], side["count"]), (reason, None))
                self.assertEqual(side["state"], "partial" if mode == "partial" else "unknown")
                self.assertEqual(result["status"]["authorized"]["state"], "unknown")
                if mode not in ("partial", "timeout"):
                    self.assertEqual(self.requests, ["initialize"])

    def test_no_ambient_access_or_endpoint_substitution(self):
        static.observe_projects(self.home, [self.project], ["all"])
        self.observe(trust_https=ENDPOINT, prepare_probe=True)
        for change in (dict(trust_https=ENDPOINT), dict(trust_https=ENDPOINT + "/other"),
                       dict(trust_https=ENDPOINT, expect_target="stale"),
                       dict(trust_https=ENDPOINT, trust_executable="/invalid")):
            with self.assertRaises(probe.Refused):
                self.observe(**change)
        for url in ("http://docs.example/mcp", "https://127.0.0.1/mcp", "https://user@docs.example/mcp",
                    ENDPOINT + "?token=private", ENDPOINT + "#frag", ENDPOINT + "/../other",
                    ENDPOINT + "%0D%0A", "https://docs.local/mcp", ENDPOINT + "/sk-private"):
            with self.assertRaises(mcp.Failure):
                transport.endpoint(url)
        self.write_config(headers={"Authorization":"Bearer private"})
        denied = self.observe(trust_https=ENDPOINT, prepare_probe=True)
        self.assertEqual((denied["error"], denied["manual_review"]), ("unsupported-http-options", "/mcp"))
        self.dns.assert_not_called()
        self.write_config()
        self.dns.return_value.append((2, 1, 6, "", ("10.0.0.1", 443)))
        result = self.run_probe("pages")
        self.assertEqual(result["independent"]["reason"], "nonpublic-endpoint")
        self.wrap.assert_not_called()

    def record(self, **kwargs):
        server = dict({"name":"docs", "source":"project", "status":"connected"}, **kwargs)
        return dict(self.binding, observed_at=state.now(), mcpServerStatus=[server])

    def test_sdk_source_timestamp_conflicts_and_unverified_status(self):
        tools = [{"name":"search", "description":"Search documents.", "_meta":{"private":1}}]
        record = self.record(tools=tools, error="private")
        report = self.observe(client_record=record)
        self.assertIsNone(report["client_tools"]["tools"][0]["description"])
        self.assertFalse(report["client_tools"]["verified"])
        self.assertEqual(report["status"]["loaded"]["state"], "unknown")
        self.assertNotIn("private", json.dumps(state.readiness(report)))
        self.assertEqual(self.observe(client_record=self.record(tools=[]))["client_tools"]["count"], 0)
        for name in ("pending","needs-auth","failed","disabled","connected"):
            observation = self.observe(client_record=self.record(status=name))
            self.assertIsNone(observation["client_tools"]["count"])
            if name == "needs-auth":
                self.assertEqual(observation["status"]["authorized"]["state"], "required")
            if name == "pending":
                self.assertEqual(observation["status"]["approved"]["state"], "unknown")
        for change in (dict(source="user"), dict(scope="local"), dict(name="other"), dict(config={"url":ENDPOINT}),
                       dict(status="unrecognized"), dict(tools=tools * 2)):
            with self.assertRaises(ValueError):
                self.observe(client_record=self.record(**change))
        self.dns.assert_not_called()
        report = self.run_probe("pages", client_record=record)
        self.assertEqual(report["comparison"], "count-differs")
        self.assertEqual(report["client_tools"]["tools"][0]["description"], "Search documents.")
        self.assertEqual(self.run_probe("pages", client_record=self.record(status="failed"))["comparison"], "connection-differs")
        self.assertEqual(self.run_probe(401, client_record=record)["comparison"], "authorization-differs")
        needs_login = self.record(status="needs-auth")
        self.assertEqual(self.run_probe("pages", client_record=needs_login)["comparison"], "authorization-differs")

    def test_second_page_and_client_both_require_authorization(self):
        result = self.run_probe("partial", client_record=self.record(status="needs-auth"))
        self.assertEqual(result["independent"]["connected"], "yes")
        for side in ("independent", "client_tools"):
            self.assertEqual(result[side]["authorized"], "required")
            self.assertIsNone(result[side]["count"])
        self.assertEqual(result["status"]["loaded"]["state"], "unknown")
        self.assertEqual(result["comparison"], "unknown")

    def test_auth_required_with_a_complete_list_is_not_current_evidence(self):
        for token in ("Needs authentication", "Failed to connect", "Disabled for this project"):
            for tools in ([], ["search"]):
                record = dict(self.binding, observed_at=state.now(), status=token, tools=tools, complete=True)
                with self.subTest(token=token, tools=tools), self.assertRaises(probe.Refused):
                    self.run_probe(401, client_record=record)
                self.assertFalse(self.requests)
        # The SDK can carry cached tools. Discard them when disconnected.
        observed = self.run_probe(401, client_record=self.record(status="needs-auth", tools=[{"name": "cached"}]))
        self.assertEqual(observed["comparison"], "unknown")
        self.assertIsNone(observed["client_tools"]["count"])
        self.assertEqual(observed["status"]["loaded"]["state"], "unknown")
