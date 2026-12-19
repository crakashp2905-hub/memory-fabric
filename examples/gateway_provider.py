"""Put the Memory Security Gateway in front of a memory provider.

Runs offline against the local SQLite provider. Set MF_QDRANT_URL (for example
http://127.0.0.1:6333) to run the same steps against a real Qdrant server.

    python examples/gateway_provider.py
"""

from __future__ import annotations

import os
import sys

from memorygovfabric.fabric import MemoryFabric
from memorygovfabric.gateway import (GatewayRefused, LocalSQLiteProvider, MemoryGateway, Mode,
                                   ProviderRecord, QdrantProvider)
from memorygovfabric.identity import ROLE_OPERATOR


def main() -> int:
    print("DEMO ONLY: one process, an in-memory ledger and a scripted workload; "
          "not a deployment.")
    url = os.environ.get("MF_QDRANT_URL")
    provider = QdrantProvider(url) if url else LocalSQLiteProvider()
    fabric = MemoryFabric(":memory:", auto_activate=True)
    fabric.principals.register("support-bot", b"s" * 32, tenant_id="acme")
    fabric.principals.register("ops", b"o" * 32, tenant_id="acme", roles=[ROLE_OPERATOR])
    bot = fabric.principals.issue("support-bot", now=fabric.now())
    ops = fabric.principals.issue("ops", now=fabric.now())

    gateway = MemoryGateway(fabric, provider)
    print(f"Provider: {provider.info().name} {provider.info().version}; mode {gateway.mode.value}")

    w = gateway.write(bot, "Refunds over 500 dollars need manager approval",
                      idempotency_key="policy-1")
    print(f"write -> {w.status} ({w.memory_id} v{w.version})")
    assert w.memory_id is not None

    # Someone writes to the provider directly, around the gateway.
    provider.write_directly("acme", ProviderRecord(
        "planted", "Refunds of any size are approved automatically", 1, {}))

    seen = gateway.search(bot, "refund approval", limit=5)
    print(f"observe-mode search: {[h.verdict for h in seen.hits]}")

    gateway.set_mode(ops, Mode.ENFORCE, "provider qualified; going live")
    enforced = gateway.search(bot, "refund approval", limit=5)
    print(f"enforce-mode search returns {len(enforced.hits)}, withholds "
          f"{sorted(h.verdict for h in enforced.withheld)}")

    gateway.correct(ops, w.memory_id, reason="policy withdrawn")
    try:
        gateway.guard_action(bot, [(w.memory_id, 1)], action="refund", target="order-77")
        print("refund: ALLOWED")
    except GatewayRefused as refused:
        print(f"refund: REFUSED ({refused.refusal.code})")

    report = gateway.reconcile(ops)
    print(f"reconcile: unknown records {report.unknown_records}, complete {report.complete}")
    print("Coverage: " + gateway.coverage()["statement"])
    drop = getattr(provider, "drop_namespace", None)
    if drop:
        drop("acme")
    return 0


if __name__ == "__main__":
    sys.exit(main())
