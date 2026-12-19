"""Added latency of the gateway over direct provider access, per operation.

Three arms against the same provider instance and the same workload:

- ``direct``: the client calls the provider itself (no governance at all).
- ``inline``: the matched hand-governed baseline. The client does what the
  gateway does, inline: records the write in the ledger, puts the copy, and on
  read checks each hit's ledger version and lifecycle. No outbox, no
  idempotency table, no audit.
- ``gateway``: the same work through `MemoryGateway` in enforce mode.

Reports p50/p95/p99 per operation and arm, throughput, and provider errors.
Then a recovery measurement: the provider is made unavailable for a window
(fault injection, sandbox only) and the time for the outbox to drain after it
returns is recorded.

Run: ``python -m benchmarks.gateway_latency --provider qdrant --url
http://127.0.0.1:6333`` or ``--provider local``. Writes
research/results/cp06-gateway-latency.json.
"""

from __future__ import annotations

import argparse
import functools
import json
import platform
import random
import statistics
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from memorygovfabric.enforcement import RiskLevel
from memorygovfabric.fabric import MemoryFabric
from memorygovfabric.gateway import (FaultInjectingProvider, LocalSQLiteProvider, MemoryGateway,
                                   Mode, ProviderError, ProviderRecord, QdrantProvider)
from memorygovfabric.identity import ROLE_OPERATOR

OUT = Path("research/results/cp06-gateway-latency.json")
WORDS = ("refund invoice shipping warehouse supplier policy customer account approval limit "
         "discount return receipt manager region tax payment order delivery contract").split()


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return float("nan")
    k = (len(ordered) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def summary(ms: list[float], wall_s: float, errors: int) -> dict[str, Any]:
    return {"n": len(ms), "p50_ms": round(pct(ms, 0.50), 3), "p95_ms": round(pct(ms, 0.95), 3),
            "p99_ms": round(pct(ms, 0.99), 3), "mean_ms": round(statistics.fmean(ms), 3) if ms else None,
            "ops_per_s": round(len(ms) / wall_s, 1) if wall_s else None, "errors": errors}


def timed(fn: Callable[[], Any], out: list[float]) -> Any:
    t = time.perf_counter()
    result = fn()
    out.append((time.perf_counter() - t) * 1000)
    return result


def make_provider(kind: str, url: str) -> Any:
    return QdrantProvider(url) if kind == "qdrant" else LocalSQLiteProvider()


def run(kind: str, url: str, n: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    texts = [" ".join(rng.choice(WORDS) for _ in range(12)) + f" #{i}" for i in range(n)]
    queries = [" ".join(rng.choice(WORDS) for _ in range(3)) for _ in range(n)]
    arms: dict[str, Any] = {}

    for arm in ("direct", "inline", "gateway"):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        tenant = "b" + uuid.uuid4().hex[:8]
        fabric.principals.register("agent", b"a" * 32, tenant_id=tenant)
        fabric.principals.register("op", b"o" * 32, tenant_id=tenant, roles=[ROLE_OPERATOR])
        agent = fabric.principals.issue("agent", now=fabric.now(), ttl_seconds=86_400)
        op = fabric.principals.issue("op", now=fabric.now(), ttl_seconds=86_400)
        provider = make_provider(kind, url)
        provider.ensure_namespace(tenant)
        writes: list[float] = []
        reads: list[float] = []
        errors = 0
        gateway = None
        if arm == "gateway":
            gateway = MemoryGateway(fabric, provider)
            gateway.set_mode(op, Mode.ENFORCE, "benchmark")
        t0 = time.perf_counter()
        for i, text in enumerate(texts):
            try:
                if arm == "direct":
                    timed(lambda: provider.put(tenant, ProviderRecord(f"d{i}", text, 1)), writes)
                elif arm == "inline":
                    def inline_write() -> None:
                        mid = fabric.remember(agent_id="agent", content=text, tenant_id=tenant)
                        provider.put(tenant, ProviderRecord(mid, text, 1, {"memory_id": mid}))
                    timed(inline_write, writes)
                else:
                    assert gateway is not None
                    timed(functools.partial(gateway.write, agent, text, idempotency_key=f"k{i}"), writes)
            except ProviderError:
                errors += 1
        write_wall = time.perf_counter() - t0
        t0 = time.perf_counter()
        for q in queries:
            try:
                if arm == "direct":
                    timed(lambda: provider.search(tenant, q, 5), reads)
                elif arm == "inline":
                    def inline_read() -> list[str]:
                        kept = []
                        for record, _ in provider.search(tenant, q, 5):
                            mid = str(record.metadata.get("memory_id", ""))
                            memory = fabric.state.memories.get(mid)
                            if memory is None or memory.version != record.revision:
                                continue
                            if fabric.use(mid, agent_id="agent", risk=RiskLevel.LOW,
                                          tenant_id=tenant).usable:
                                kept.append(memory.content)
                        return kept
                    timed(inline_read, reads)
                else:
                    assert gateway is not None
                    timed(functools.partial(gateway.search, agent, q, limit=5), reads)
            except ProviderError:
                errors += 1
        read_wall = time.perf_counter() - t0
        arms[arm] = {"write": summary(writes, write_wall, errors),
                     "search": summary(reads, read_wall, 0)}
        drop = getattr(provider, "drop_namespace", None)
        if drop:
            drop(tenant)
        fabric.close()

    # Recovery: 20 writes during an outage, then time until the outbox drains.
    fabric = MemoryFabric(":memory:", auto_activate=True)
    tenant = "r" + uuid.uuid4().hex[:8]
    fabric.principals.register("agent", b"a" * 32, tenant_id=tenant)
    agent = fabric.principals.issue("agent", now=fabric.now(), ttl_seconds=86_400)
    faulty = FaultInjectingProvider(make_provider(kind, url))
    gateway = MemoryGateway(fabric, faulty, backoff_ms=50, max_attempts=20)
    faulty.inject("put", *(["unavailable"] * 20))
    for i in range(20):
        gateway.write(agent, f"written during the outage {i}", idempotency_key=f"r{i}")
    pending = len(gateway.outbox(["pending"]))
    t0 = time.perf_counter()
    while gateway.outbox(["pending", "ambiguous"]):
        gateway.deliver()
        time.sleep(0.01)
        if time.perf_counter() - t0 > 60:
            break
    drained_s = time.perf_counter() - t0
    acked = len(gateway.outbox(["acknowledged"]))
    drop = getattr(faulty.inner, "drop_namespace", None)
    if drop:
        drop(tenant)
    fabric.close()

    def added(op: str, q: str, base: str) -> float:
        return round(arms["gateway"][op][q] - arms[base][op][q], 3)

    return {
        "provider": kind,
        "provider_version": make_provider(kind, url).info().version,
        "n_per_op": n,
        "seed": seed,
        "arms": arms,
        "added_vs_direct_ms": {op: {q: added(op, q, "direct") for q in ("p50_ms", "p95_ms", "p99_ms")}
                               for op in ("write", "search")},
        "added_vs_inline_ms": {op: {q: added(op, q, "inline") for q in ("p50_ms", "p95_ms", "p99_ms")}
                               for op in ("write", "search")},
        "recovery": {"writes_during_outage": 20, "pending_after_outage": pending,
                     "acknowledged_after_drain": acked, "drain_seconds": round(drained_s, 3),
                     "backoff_ms": 50},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", choices=["local", "qdrant"], default="local",
                        help="which provider to measure against")
    parser.add_argument("--url", default="http://127.0.0.1:6333", help="Qdrant URL")
    parser.add_argument("-n", type=int, default=500, help="operations per arm and kind")
    parser.add_argument("--seed", type=int, default=0, help="workload seed")
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the JSON")
    args = parser.parse_args()
    result = run(args.provider, args.url, args.n, args.seed)
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                                check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain"], capture_output=True,
                                    text=True, check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = "unknown", True
    result["environment"] = {"commit": commit, "tree_dirty": dirty, "python": platform.python_version(),
                             "machine": platform.machine(), "command": " ".join(
                                 ["python -m benchmarks.gateway_latency", f"--provider {args.provider}",
                                  f"-n {args.n}", f"--seed {args.seed}"])}
    out: dict[str, Any] = {}
    if args.out.exists():
        out = json.loads(args.out.read_text(encoding="utf-8"))
    out[args.provider] = result
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for arm, ops in result["arms"].items():
        for op, s in ops.items():
            print(f"{arm:8} {op:7} p50 {s['p50_ms']:8.3f}  p95 {s['p95_ms']:8.3f}  "
                  f"p99 {s['p99_ms']:8.3f} ms  {s['ops_per_s']} ops/s  errors {s['errors']}")
    print("recovery", result["recovery"])


if __name__ == "__main__":
    main()
