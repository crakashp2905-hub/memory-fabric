"""The gateway over HTTP, MCP and the CLI, and the read-only reconciliation snapshot."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from memorygovfabric.agent_api import encode_credential
from memorygovfabric.fabric import MemoryFabric
from memorygovfabric.gateway import FaultInjectingProvider, LocalSQLiteProvider, MemoryGateway
from memorygovfabric.gateway.serving import (GATEWAY_TOOLS, MAX_BODY, GatewayApi,
                                           build_gateway_mcp, build_gateway_server, snapshot)
from memorygovfabric.identity import ROLE_OPERATOR

ROOT = Path(__file__).resolve().parents[1]


def _fabric() -> tuple[MemoryFabric, Any, Any]:
    fabric = MemoryFabric(":memory:", auto_activate=True)
    fabric.principals.register("bot", b"b" * 32, tenant_id="acme")
    fabric.principals.register("ops", b"o" * 32, tenant_id="acme", roles=[ROLE_OPERATOR])
    return (fabric, fabric.principals.issue("bot", now=fabric.now()),
            fabric.principals.issue("ops", now=fabric.now()))


class Http(unittest.TestCase):
    def setUp(self) -> None:
        self.fabric, self.bot, self.ops = _fabric()
        self.gateway = MemoryGateway(self.fabric, LocalSQLiteProvider())
        self.server = build_gateway_server(GatewayApi(self.gateway), "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1/gateway"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.fabric.close()

    def call(self, op: str, body: dict[str, Any] | None = None, cred: Any = None, *,
             method: str = "POST", raw: bytes | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any], str]:
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None
                                            else None)
        request = urllib.request.Request(f"{self.base}/{op}", data=data, method=method,
                                         headers=headers or {})
        if cred is not None:
            request.add_header("Authorization", f"Bearer {encode_credential(cred)}")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                text = response.read().decode()
                return response.status, json.loads(text), text
        except urllib.error.HTTPError as error:
            text = error.read().decode()
            return error.code, json.loads(text), text

    def test_write_then_search_round_trip(self) -> None:
        status, body, _ = self.call("write", {"content": "Refunds over 500 need approval",
                                              "idempotency_key": "k1"}, self.bot)
        self.assertEqual((status, body["status"]), (200, "acknowledged"))
        status, found, _ = self.call("search", {"query": "refunds approval"}, self.bot)
        self.assertEqual(status, 200)
        self.assertEqual([h["memory_id"] for h in found["hits"]], [body["memory_id"]])

    def test_every_authentication_failure_is_the_same_401(self) -> None:
        bad = encode_credential(self.bot)[:-4] + "AAAA"
        replies = [self.call("search", {"query": "x"})]
        request_headers = {"Authorization": f"Bearer {bad}"}
        replies.append(self.call("search", {"query": "x"}, headers=request_headers))
        self.fabric.principals.revoke(self.bot)
        replies.append(self.call("search", {"query": "x"}, self.bot))
        self.assertEqual({r[0] for r in replies}, {401})
        self.assertEqual(len({r[2] for r in replies}), 1, "the 401 bodies differ")

    def test_refusals_are_typed_with_a_remedy(self) -> None:
        status, body, _ = self.call("write", {"content": "x", "idempotency_key": "k",
                                              "request": {"tenant": "globex"}}, self.bot)
        self.assertEqual((status, body["error"]), (403, "authority_field_refused"))
        status, body, _ = self.call("reconcile", {}, self.bot)
        self.assertEqual((status, body["error"]), (403, "permission_denied"))
        self.assertIn("administer", body["remedy"])
        status, body, _ = self.call("correct", {"memory_id": "mem_x", "reason": "r"}, self.ops)
        self.assertEqual((status, body["error"]), (404, "not_found"))
        status, body, _ = self.call("reconcile", {}, self.ops)
        self.assertEqual((status, body["complete"]), (200, True))

    def test_malformed_requests_are_400_and_unknown_routes_are_named(self) -> None:
        cases = [
            ("write", {"content": "x"}, None, 400, "bad_request"),
            ("search", {"query": "x", "limit": 500}, None, 400, "bad_request"),
            ("search", None, b"[1, 2]", 400, "bad_request"),
            ("search", None, b"{not json", 400, "bad_request"),
            ("drop_all", {}, None, 405, "method_not_allowed"),
        ]
        for op, body, raw, want_status, want_error in cases:
            with self.subTest(op=op, body=body, raw=raw):
                status, payload, _ = self.call(op, body, self.bot, raw=raw)
                self.assertEqual((status, payload["error"]), (want_status, want_error))

    def test_browser_origin_and_oversized_bodies_are_refused(self) -> None:
        status, body, _ = self.call("search", {"query": "x"}, self.bot,
                                    headers={"Origin": "https://example.invalid"})
        self.assertEqual((status, body["error"]), (403, "browser_origin_refused"))
        big = json.dumps({"content": "x" * (MAX_BODY + 10), "idempotency_key": "k"}).encode()
        try:
            status, body, _ = self.call("write", None, self.bot, raw=big)
        except (ConnectionError, urllib.error.URLError):
            return  # the server may close the socket before the client finishes sending
        self.assertEqual((status, body["error"]), (413, "body_too_large"))

    def test_get_serves_coverage_and_the_outbox_only_to_an_operator(self) -> None:
        status, cov, _ = self.call("coverage", cred=self.bot, method="GET")
        self.assertEqual(status, 200)
        self.assertIn("unobserved_paths", cov)
        status, body, _ = self.call("outbox", cred=self.bot, method="GET")
        self.assertEqual((status, body["error"]), (403, "permission_denied"))
        status, body, _ = self.call("outbox", cred=self.ops, method="GET")
        self.assertEqual((status, body["rows"]), (200, []))

    def test_a_provider_failure_is_502_with_its_effect(self) -> None:
        fabric, bot, _ = _fabric()
        provider = FaultInjectingProvider(LocalSQLiteProvider())
        gateway = MemoryGateway(fabric, provider)
        gateway.write(bot, "warm up the namespace", idempotency_key="w")
        provider.inject("search", "unavailable")
        status, body = GatewayApi(gateway).call("search", bot, {"query": "x"})
        self.assertEqual((int(status), body["error"], body["applied"]),
                         (502, "provider_unavailable", "no"))
        fabric.close()

    def test_refuses_plain_http_off_loopback(self) -> None:
        with self.assertRaises(Exception):
            build_gateway_server(GatewayApi(self.gateway), "0.0.0.0", 0)


class Mcp(unittest.TestCase):
    def setUp(self) -> None:
        self.fabric, self.bot, self.ops = _fabric()
        self.gateway = MemoryGateway(self.fabric, LocalSQLiteProvider())

    def tearDown(self) -> None:
        self.fabric.close()

    def rpc(self, server: Any, method: str, params: dict[str, Any], rid: int = 1) -> Any:
        return server.handle({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})

    def open(self, cred: Any) -> Any:
        server = build_gateway_mcp(self.gateway, cred)
        opened = self.rpc(server, "initialize", {"protocolVersion": "2025-06-18",
                                                 "capabilities": {}, "clientInfo": {}})
        self.assertIn("result", opened)
        return server

    def test_three_tools_and_no_administrative_ones(self) -> None:
        tools = self.rpc(self.open(self.bot), "tools/list", {})["result"]["tools"]
        self.assertEqual([t["name"] for t in tools],
                         ["gateway_write", "gateway_search", "gateway_correct"])
        self.assertEqual(tools, GATEWAY_TOOLS)

    def test_write_search_and_correct_through_tools(self) -> None:
        bot, ops = self.open(self.bot), self.open(self.ops)
        written = self.rpc(bot, "tools/call", {"name": "gateway_write", "arguments": {
            "content": "Invoices are paid net 30", "idempotency_key": "i1"}})["result"]
        memory_id = written["structuredContent"]["memory_id"]
        found = self.rpc(bot, "tools/call", {"name": "gateway_search",
                                             "arguments": {"query": "invoices"}})["result"]
        self.assertEqual([h["memory_id"] for h in found["structuredContent"]["hits"]],
                         [memory_id])
        refused = self.rpc(bot, "tools/call", {"name": "gateway_correct", "arguments": {
            "memory_id": memory_id, "reason": "wrong"}})["result"]
        self.assertTrue(refused["isError"])
        self.assertIn("permission_denied", refused["content"][0]["text"])
        done = self.rpc(ops, "tools/call", {"name": "gateway_correct", "arguments": {
            "memory_id": memory_id, "reason": "wrong"}})["result"]
        self.assertNotIn("isError", done)

    def test_schema_violations_are_protocol_errors(self) -> None:
        server = self.open(self.bot)
        for args in ({"content": "x"}, {"content": "x", "idempotency_key": "k", "tenant": "t"}):
            with self.subTest(args=args):
                reply = self.rpc(server, "tools/call", {"name": "gateway_write",
                                                        "arguments": args})
                self.assertEqual(reply["error"]["code"], -32602)
        self.assertIn("error", self.rpc(server, "tools/call", {"name": "gateway_reconcile",
                                                               "arguments": {}}))


class Snapshot(unittest.TestCase):
    def test_dead_letters_and_reconcile_findings_with_their_commands(self) -> None:
        fabric, bot, ops = _fabric()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gw.db")
            provider = FaultInjectingProvider(LocalSQLiteProvider())
            gateway = MemoryGateway(fabric, provider, path=path, max_attempts=1)
            gateway.write(bot, "first fact about invoices", idempotency_key="a")
            provider.inject("put", "unavailable")
            gateway.write(bot, "second fact about invoices", idempotency_key="b")
            gateway.reconcile(ops)
            before = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            snap = snapshot(path)
            after = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            gateway.close()
            fabric.close()
        self.assertEqual(before, after, "reading the snapshot changed the database")
        self.assertTrue(snap["read_only"])
        dead = [r for r in snap["needs_attention"] if r["state"] == "dead_letter"]
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0]["action"], f"memorygovfabric gateway retry --row {dead[0]['row']}")
        (ns,) = snap["namespaces"]
        self.assertEqual(ns["counts"]["missing"], 1)
        self.assertTrue(snap["unobserved_paths"])
        self.assertIn("provider health", snap["not_checked_here"][0])

    def test_the_snapshot_cannot_write(self) -> None:
        fabric, bot, _ = _fabric()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gw.db")
            MemoryGateway(fabric, LocalSQLiteProvider(), path=path).close()
            import sqlite3
            db = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM gw_outbox")
            db.close()
            with self.assertRaises(FileNotFoundError):
                snapshot(os.path.join(tmp, "absent.db"))
            fabric.close()

    def test_the_control_center_route(self) -> None:
        from memorygovfabric.observability.server import Api

        fabric, bot, _ = _fabric()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gw.db")
            gateway = MemoryGateway(fabric, LocalSQLiteProvider(), path=path)
            gateway.write(bot, "a fact", idempotency_key="a")
            gateway.close()
            api = Api(fabric)
            saved = os.environ.pop("MEMORY_FABRIC_GATEWAY_DB", None)
            try:
                self.assertFalse(api.handle("/api/gateway", {})["configured"])
                os.environ["MEMORY_FABRIC_GATEWAY_DB"] = path
                view = api.handle("/api/gateway", {})
            finally:
                os.environ.pop("MEMORY_FABRIC_GATEWAY_DB", None)
                if saved is not None:
                    os.environ["MEMORY_FABRIC_GATEWAY_DB"] = saved
            fabric.close()
        self.assertTrue(view["configured"])
        self.assertEqual(view["outbox"], {"acknowledged": 1})
        html = (ROOT / "src/memorygovfabric/observability/static/dashboard.html").read_text(
            encoding="utf-8")
        self.assertIn('data-tab="gateway"', html)
        self.assertIn('api("/api/gateway")', html)


class Cli(unittest.TestCase):
    """The installed entry point, run as a subprocess, with its exit codes and messages."""

    def run_cli(self, tmp: str, *args: str, stdin: str | None = None
                ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        env.pop("MF_PROVIDER_API_KEY", None)
        return subprocess.run([sys.executable, "-m", "memorygovfabric", "--db",
                               os.path.join(tmp, "s.db"), "--create", "gateway", *args],
                              capture_output=True, text=True, input=stdin, timeout=60,
                              cwd=tmp, env=env)

    def test_commands_exit_codes_and_failure_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agents = os.path.join(tmp, "agents")
            Path(agents).write_text(f"bot:acme:{secrets.token_hex(32)}\n"
                                    f"ops:acme:{secrets.token_hex(32)}:agent,operator\n")
            gw = ["--gateway-db", os.path.join(tmp, "g.db"),
                  "--provider-db", os.path.join(tmp, "p.db")]
            issued = self.run_cli(tmp, "issue", "--agents-file", agents, "--agent", "bot")
            self.assertEqual(issued.returncode, 0, issued.stderr)
            status = self.run_cli(tmp, "status", *gw)
            self.assertEqual(json.loads(status.stdout)["mode"], "observe")
            denied = self.run_cli(tmp, "reconcile", "--agents-file", agents, "--agent", "bot", *gw)
            self.assertEqual(denied.returncode, 4)
            self.assertIn("refused (permission_denied)", denied.stderr)
            self.assertIn("remedy:", denied.stderr)
            ok = self.run_cli(tmp, "reconcile", "--agents-file", agents, "--agent", "ops", *gw)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            enforce = self.run_cli(tmp, "mode", "enforce", "--reason", "go", "--agents-file",
                                   agents, "--agent", "ops", *gw)
            self.assertEqual(enforce.returncode, 0, enforce.stderr)
            bad = self.run_cli(tmp, "status", "--gateway-db", os.path.join(tmp, "g2.db"),
                               "--provider", "qdrant")
            self.assertEqual(bad.returncode, 5)
            self.assertIn("--provider qdrant needs --provider-url", bad.stderr)
            roles = Path(os.path.join(tmp, "bad_agents"))
            roles.write_text(f"x:acme:{secrets.token_hex(32)}:root\n")
            wrong = self.run_cli(tmp, "issue", "--agents-file", str(roles), "--agent", "x")
            self.assertEqual(wrong.returncode, 5)
            self.assertIn("unknown role(s) ['root']", wrong.stderr)

    def test_mcp_over_stdio_keeps_stdout_for_the_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agents = os.path.join(tmp, "agents")
            Path(agents).write_text(f"bot:acme:{secrets.token_hex(32)}\n")
            lines = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                    "name": "gateway_write", "arguments": {"content": "Invoices net 30",
                                                           "idempotency_key": "m1"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                    "name": "gateway_search", "arguments": {"query": "invoices"}}},
            ]
            done = self.run_cli(tmp, "mcp", "--agents-file", agents, "--agent", "bot",
                                "--gateway-db", os.path.join(tmp, "g.db"),
                                stdin="".join(json.dumps(x) + "\n" for x in lines))
        self.assertEqual(done.returncode, 0, done.stderr)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual(len(replies[2]["result"]["structuredContent"]["hits"]), 1)
        self.assertIn("memorygovfabric gateway mcp:", done.stderr)


if __name__ == "__main__":
    unittest.main()
