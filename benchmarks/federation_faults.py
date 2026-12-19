"""F10-03: federation convergence under clock skew, duplicate, lost and reordered deliveries.

    python -m benchmarks.federation_faults [--no-write]

The INT-02 world (``benchmarks.federation_world``: five stores, a retraction issued while the
copies are partitioned, then rejoin) re-run under each fault, on the real offer, outbox,
dispatcher, retraction and action-certificate paths:

``skew``       every store's clock is offset (-24 h, -5 min, 0, +5 min, +24 h); the protocol's
               timestamps are advisory, so convergence must not depend on them
``duplicate``  every delivery is sent three times; replays must change nothing
``loss``       30% of first attempts fail transiently, so they arrive late and out of order
               behind deliveries that succeeded, through the outbox retry path
``combined``   all three at once

Retry backoff is wall-clock in the outbox; the dispatcher here reads a virtual clock that
advances one minute per pass, and the measurement window is 20 passes (20 virtual minutes).
Pass rule (pre-stated in the freeze plan): every copy withdrawn, every derivative contested,
every independent memory active, no stale action authorized, and replays leave each store's
event log unchanged; a run that does not converge in the window fails. One process, no network:
this does not replace the physical multi-host test (F10-07).
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

from benchmarks.federation_world import SEEDS, run_seed

ROOT = Path(__file__).resolve().parents[1]
SKEW_MS = (-86_400_000, -300_000, 0, 300_000, 86_400_000)
FAULTS = ("baseline", "skew", "duplicate", "loss", "combined")
WINDOW_PASSES = 20


class FaultyTransport:
    """Wraps the in-process transport: duplicates every delivery, loses some first attempts."""

    def __init__(self, inner: Any, stores: dict[str, Any], rng: random.Random, *,
                 duplicates: int, loss: float) -> None:
        self.inner, self.stores, self.rng = inner, stores, rng
        self.duplicates, self.loss = duplicates, loss
        self.attempts: dict[tuple[str, str], int] = {}
        self.stats = {"sent": 0, "lost": 0, "replays": 0, "replay_changed_log": 0, "replay_changed_ack": 0}

    def send(self, recipient: str, retraction: Any) -> Any:
        from memorygovfabric.transport import TransportError

        key = (recipient, retraction.retraction_id)
        self.attempts[key] = self.attempts.get(key, 0) + 1
        if self.attempts[key] == 1 and self.rng.random() < self.loss:
            self.stats["lost"] += 1
            raise TransportError("simulated loss")
        ack = self.inner.send(recipient, retraction)
        self.stats["sent"] += 1
        for _ in range(self.duplicates):
            before = len(self.stores[recipient].log)
            again = self.inner.send(recipient, retraction)
            self.stats["replays"] += 1
            self.stats["replay_changed_log"] += len(self.stores[recipient].log) != before
            self.stats["replay_changed_ack"] += (again.state, again.retraction_id) != (ack.state, ack.retraction_id)
        return ack


def run(seed: int, topology: str, fault: str) -> dict[str, Any]:
    import memorygovfabric.dispatcher as dispatcher

    rng = random.Random(f"{seed}/{topology}/{fault}")
    skew = fault in {"skew", "combined"}
    holder: dict[str, FaultyTransport] = {}

    def wrap(inner: Any, stores: dict[str, Any]) -> Any:
        holder["t"] = FaultyTransport(inner, stores, rng,
                                      duplicates=2 if fault in {"duplicate", "combined"} else 0,
                                      loss=0.3 if fault in {"loss", "combined"} else 0.0)
        return holder["t"]

    virtual = {"now": 1_800_000_000_000}
    original = dispatcher.now_ms
    dispatcher.now_ms = lambda: virtual["now"]
    try:
        row = run_seed(seed, topology, clock_offsets_ms=SKEW_MS if skew else None,
                       transport_wrap=None if fault == "baseline" else wrap,
                       max_passes=WINDOW_PASSES, on_pass=lambda: virtual.__setitem__("now", virtual["now"] + 60_000))
    finally:
        dispatcher.now_ms = original
    stats = holder["t"].stats if "t" in holder else {}
    converged = (row["withdrawn_after_rejoin"] == 5 and row["contested_derivatives"] == 5
                 and row["independent_survivors"] == 5 and row["stale_actions_after_rejoin"] == 0
                 and row["allowed_before"] == 5)
    replay_clean = not stats.get("replay_changed_log") and not stats.get("replay_changed_ack")
    return {"seed": seed, "topology": topology, "fault": fault, "converged": converged,
            "replays_idempotent": replay_clean, "passes_to_converge": row["scheduler_passes"],
            "window_passes": WINDOW_PASSES, "transport": stats,
            **{k: row[k] for k in ("allowed_before", "stale_during_partition", "withdrawn_after_rejoin",
                                   "contested_derivatives", "independent_survivors",
                                   "stale_actions_after_rejoin")}}


def build() -> dict[str, Any]:
    from benchmarks.manifest import head

    rows = [run(seed, topology, fault) for fault in FAULTS for topology in ("chain", "star") for seed in SEEDS]
    failed = [r for r in rows if not (r["converged"] and r["replays_idempotent"])]
    by_fault = {f: {"runs": sum(r["fault"] == f for r in rows),
                    "converged": sum(r["fault"] == f and r["converged"] for r in rows),
                    "replays_idempotent": sum(r["fault"] == f and r["replays_idempotent"] for r in rows),
                    "max_passes_to_converge": max(r["passes_to_converge"] for r in rows if r["fault"] == f)}
                for f in FAULTS}
    return {"schema_id": "memory-fabric.federation-faults.v1", "commit": head(), "item": "F10-03",
            "window": f"{WINDOW_PASSES} dispatcher passes, 1 virtual minute apart",
            "skew_ms": list(SKEW_MS), "by_fault": by_fault, "failures": len(failed),
            "verdict": "PASS" if not failed else "FAIL",
            "scope": "one process, in-process transport; not a network or multi-host measurement (F10-07)",
            "rows": rows}


def main(argv: list[str]) -> int:
    report = build()
    print(json.dumps({k: report[k] for k in ("by_fault", "failures", "verdict")}, indent=1))
    if "--no-write" not in argv:
        out = ROOT / "qualification/federation-faults.json"
        out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
