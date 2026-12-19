"""Call the Memory Security Gateway over HTTP and MCP.

Runs offline: an in-memory ledger, the local SQLite provider, an HTTP server
on a free loopback port, and the MCP server driven in-process. It shows the
requests a client sends and the typed refusals it gets back.

    python examples/gateway_http_mcp.py

The same surfaces from the command line:

    memorygovfabric --db store.db gateway serve --agents-file agents --gateway-db gw.db
    memorygovfabric --db store.db gateway mcp --agents-file agents --agent bot --gateway-db gw.db
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any

from memorygovfabric.agent_api import encode_credential
from memorygovfabric.fabric import MemoryFabric
from memorygovfabric.gateway import LocalSQLiteProvider, MemoryGateway
from memorygovfabric.gateway.serving import GatewayApi, build_gateway_mcp, build_gateway_server
from memorygovfabric.identity import ROLE_OPERATOR


def post(base: str, op: str, body: dict[str, Any], bearer: str | None = None,
         headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(f"{base}/v1/gateway/{op}", data=json.dumps(body).encode(),
                                     method="POST", headers={"Content-Type": "application/json",
                                                             **(headers or {})})
    if bearer:
        request.add_header("Authorization", f"Bearer {bearer}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def main() -> int:
    print("DEMO ONLY: one process, an in-memory ledger and a scripted client; not a deployment.")
    fabric = MemoryFabric(":memory:", auto_activate=True)
    fabric.principals.register("support-bot", b"s" * 32, tenant_id="acme")
    fabric.principals.register("ops", b"o" * 32, tenant_id="acme", roles=[ROLE_OPERATOR])
    bot = fabric.principals.issue("support-bot", now=fabric.now())
    ops = fabric.principals.issue("ops", now=fabric.now())
    gateway = MemoryGateway(fabric, LocalSQLiteProvider())

    server = build_gateway_server(GatewayApi(gateway), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    bot_token, ops_token = encode_credential(bot), encode_credential(ops)
    try:
        print("\nHTTP")
        status, body = post(base, "write", {"content": "Refunds over 500 dollars need "
                                            "manager approval", "idempotency_key": "policy-1"},
                            bot_token)
        print(f"  write                      -> {status} {body['status']} {body['memory_id']}")
        status, body = post(base, "search", {"query": "refund approval"}, bot_token)
        print(f"  search                     -> {status} {len(body['hits'])} hit(s), "
              f"{len(body['withheld'])} withheld")
        for label, op, payload, token, extra in [
            ("no credential", "search", {"query": "x"}, None, None),
            ("caller sets its tenant", "write", {"content": "x", "idempotency_key": "k",
                                                 "request": {"tenant": "globex"}}, bot_token, None),
            ("agent tries to reconcile", "reconcile", {}, bot_token, None),
            ("browser origin", "search", {"query": "x"}, bot_token,
             {"Origin": "https://example.invalid"}),
            ("missing field", "write", {"content": "x"}, bot_token, None),
        ]:
            status, body = post(base, op, payload, token, extra)
            print(f"  {label:<26} -> {status} {body['error']}: {body.get('detail', '')}")
        status, body = post(base, "reconcile", {}, ops_token)
        print(f"  operator reconciles        -> {status} in sync {body['in_sync']}, "
              f"complete {body['complete']}")
    finally:
        server.shutdown()
        server.server_close()

    print("\nMCP (stdio protocol, driven in-process)")
    mcp = build_gateway_mcp(gateway, bot)
    opened = mcp.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "example", "version": "0"}}})
    print("  initialize ->", opened["result"]["serverInfo"]["name"])
    listed = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    print("  tools:", ", ".join(t["name"] for t in listed["result"]["tools"]))
    found = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "gateway_search", "arguments": {"query": "refund approval"}}})
    print(f"  gateway_search -> {len(found['result']['structuredContent']['hits'])} hit(s)")
    refused = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "gateway_correct", "arguments": {"memory_id": "mem_unknown", "reason": "test"}}})
    print(f"  gateway_correct on an unknown id -> isError "
          f"{refused['result'].get('isError', False)}: "
          f"{refused['result']['content'][0]['text']}")
    fabric.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
