"""`memorygovfabric gateway ...`: run and operate the Memory Security Gateway.

    memorygovfabric --db S gateway issue     --agents-file F --agent ID
    memorygovfabric --db S gateway serve     --agents-file F --gateway-db G [provider]
    memorygovfabric --db S gateway mcp       --agents-file F --agent ID --gateway-db G [provider]
    memorygovfabric --db S gateway status    --gateway-db G [provider]
    memorygovfabric --db S gateway deliver   --gateway-db G [provider]
    memorygovfabric --db S gateway reconcile --agents-file F --agent OP --gateway-db G [--repair]
    memorygovfabric --db S gateway retry     --agents-file F --agent OP --gateway-db G --row N
    memorygovfabric --db S gateway mode      --agents-file F --agent OP --gateway-db G MODE --reason R

Provider options: ``--provider local --provider-db PATH`` (the default) or
``--provider qdrant --provider-url URL``. A Qdrant API key is read from the
environment variable named by ``--provider-key-env`` (``MF_PROVIDER_API_KEY``
by default) and never from the command line, where it would land in shell
history and the process list. ``--allowed-host`` restricts where the provider
may connect.

`reconcile`, `retry` and `mode` act as the named agent and need the operator
role (``agent:tenant:key:operator`` in the agents file); the gateway checks it.
"""

from __future__ import annotations

__stability__ = "experimental"

import argparse
import json
import os
import sys
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:  # pragma: no cover
    from ..fabric import MemoryFabric
    from .gateway import MemoryGateway

EXIT_OK, EXIT_REFUSED, EXIT_PROVIDER, EXIT_CONFIG = 0, 4, 6, 5


def add_parsers(add: Callable[..., argparse.ArgumentParser]) -> None:
    p = add("gateway", cmd_gateway,
            "Run and operate the Memory Security Gateway (serve, mcp, status, deliver, "
            "reconcile, retry, mode, issue)")
    sub = p.add_subparsers(dest="gateway_command", required=True, metavar="ACTION",
                          help="what to do with the gateway")

    def provider_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--gateway-db", required=True,
                        help="the gateway's own database (outbox, audit, mode)")
        sp.add_argument("--provider", choices=("local", "qdrant"), default="local")
        sp.add_argument("--provider-db", default=None,
                        help="local provider: SQLite file (default: in memory)")
        sp.add_argument("--provider-url", default=None, help="qdrant: server URL")
        sp.add_argument("--provider-key-env", default="MF_PROVIDER_API_KEY",
                        help="name of the environment variable holding the provider key")
        sp.add_argument("--allowed-host", action="append", default=None,
                        help="hosts the provider may connect to (repeatable)")

    def who(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--agents-file", required=True,
                        help="agent_id:tenant_id:hex_key[:roles] per line; secret")
        sp.add_argument("--agent", required=True, help="the agent this command acts as")

    sp = sub.add_parser("issue", help="print a signed, expiring credential for one agent")
    who(sp)
    sp.add_argument("--ttl", type=int, default=3600, help="seconds")

    sp = sub.add_parser("serve", help="serve the gateway over authenticated HTTP")
    provider_opts(sp)
    sp.add_argument("--agents-file", required=True)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8767)
    sp.add_argument("--behind-tls", action="store_true",
                    help="allow a non-loopback bind because TLS terminates in front")

    sp = sub.add_parser("mcp", help="serve the gateway to one agent over MCP stdio")
    provider_opts(sp)
    who(sp)

    sp = sub.add_parser("status", help="mode, provider health, outbox and coverage")
    provider_opts(sp)

    sp = sub.add_parser("deliver", help="attempt every due outbox delivery now")
    provider_opts(sp)

    sp = sub.add_parser("reconcile", help="compare the provider with the ledger (operator)")
    provider_opts(sp)
    who(sp)
    sp.add_argument("--repair", action="store_true",
                    help="enqueue repairs for what it finds (default: report only)")

    sp = sub.add_parser("retry", help="retry one dead-lettered delivery (operator)")
    provider_opts(sp)
    who(sp)
    sp.add_argument("--row", type=int, required=True, help="outbox row id from status")

    sp = sub.add_parser("mode", help="change observe/advisory/enforce (operator, audited)")
    provider_opts(sp)
    who(sp)
    sp.add_argument("mode", choices=("observe", "advisory", "enforce"))
    sp.add_argument("--reason", required=True)


def build_provider(args: argparse.Namespace) -> Any:
    """The provider the arguments name. Raises ValueError on an unusable combination."""
    if args.provider == "local":
        from .providers import LocalSQLiteProvider

        if args.provider_url:
            raise ValueError("--provider-url is for --provider qdrant")
        return LocalSQLiteProvider(args.provider_db or ":memory:")
    from .qdrant import QdrantProvider

    if not args.provider_url:
        raise ValueError("--provider qdrant needs --provider-url")
    key = os.environ.get(args.provider_key_env) or None
    return QdrantProvider(args.provider_url, api_key=key,
                          allowed_hosts=set(args.allowed_host) if args.allowed_host else None)


def build_gateway(fabric: "MemoryFabric", args: argparse.Namespace) -> "MemoryGateway":
    from .gateway import MemoryGateway

    return MemoryGateway(fabric, build_provider(args), path=args.gateway_db)


def _credential(fabric: "MemoryFabric", args: argparse.Namespace) -> Any:
    from ..agent_api import load_agents, register_all
    from ..service import MemoryService

    service = MemoryService(fabric=fabric)
    register_all(service, load_agents(args.agents_file))
    return service, service.issue(args.agent, ttl_seconds=getattr(args, "ttl", 3600))


def _print(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


def cmd_gateway(fabric: "MemoryFabric", args: argparse.Namespace) -> int:
    from ..agent_api import ConfigurationError
    from ..identity import IdentityError
    from .contract import GatewayRefused, ProviderError

    command = args.gateway_command
    try:
        if command == "issue":
            from ..agent_api import encode_credential

            _, credential = _credential(fabric, args)
            print(encode_credential(credential))
            return EXIT_OK
        gateway = build_gateway(fabric, args)
        if command == "status":
            _print(gateway.coverage())
            return EXIT_OK
        if command == "deliver":
            _print([r.to_json() for r in gateway.deliver(limit=1000)])
            return EXIT_OK
        if command == "serve":
            return _serve(fabric, gateway, args)
        _, credential = _credential(fabric, args)
        if command == "mcp":
            from ..mcp.stdio import serve
            from .serving import build_gateway_mcp

            print(f"memorygovfabric gateway mcp: agent={args.agent} provider={args.provider} "
                  f"mode={gateway.mode.value}", file=sys.stderr)
            return serve(build_gateway_mcp(gateway, credential))
        if command == "reconcile":
            report = gateway.reconcile(credential, repair=args.repair)
            _print(report.to_json())
            return EXIT_OK if report.complete else EXIT_PROVIDER
        if command == "retry":
            _print(gateway.retry_dead_letter(credential, args.row).to_json())
            return EXIT_OK
        if command == "mode":
            _print({"mode": gateway.set_mode(credential, args.mode, args.reason).value})
            return EXIT_OK
    except GatewayRefused as refused:
        r = refused.refusal
        print(f"refused ({r.code}): {r.detail}" + (f"\n  remedy: {r.remedy}" if r.remedy else ""),
              file=sys.stderr)
        return EXIT_REFUSED
    except ProviderError as exc:
        print(f"provider error ({exc.kind}): {exc}", file=sys.stderr)
        return EXIT_PROVIDER
    except (ConfigurationError, IdentityError, ValueError, OSError) as exc:
        print(f"gateway: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    raise AssertionError(command)  # pragma: no cover


def _serve(fabric: "MemoryFabric", gateway: "MemoryGateway", args: argparse.Namespace) -> int:
    from ..agent_api import load_agents, register_all
    from ..service import MemoryService
    from .serving import GatewayApi, build_gateway_server

    register_all(MemoryService(fabric=fabric), load_agents(args.agents_file))
    server = build_gateway_server(GatewayApi(gateway), args.host, args.port,
                                  behind_tls=args.behind_tls)
    host, port = server.server_address[:2]
    print(f"Memory Security Gateway on http://{host!s}:{port}/v1/gateway/  "
          f"(mode {gateway.mode.value}, provider {args.provider})")
    print("  POST write | update | correct | search | reconcile | retry | mode")
    print("  GET  coverage | outbox        with  Authorization: Bearer <credential>")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return EXIT_OK
