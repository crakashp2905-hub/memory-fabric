"""LV2 P3 re-check on the finished governed store, with a per-instance key.

The registered run used one idempotency key for every gated action, so every
attempt after the first was refused as an idempotency conflict before the
evidence check ran. This re-runs the same action on the same memories against
the same store, after the withdrawal, each under its own key, and adds a
control: the same action on the latest (still active) value must be allowed.

    python -m experiments.lv2_p3_recheck
"""
from __future__ import annotations

import collections
import json
import pathlib

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule

from experiments import lme_live as L
from experiments.live_validation import act
from experiments.lv2_live_real import OUT, STORES, tenant

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main() -> int:
    events = [e for e in L.read_jsonl(OUT / "events.jsonl") if e.get("p3")]
    data = {i["question_id"]: i for i in L.load_s()}
    fabric = MemoryFabric(str(STORES / "run" / "governed.db"), auto_activate=True)
    gate = ActionGate(fabric, ActionPolicy(
        tools={"apply_fix": ToolRule("apply_fix", requires_grant=True)},
        grants={"gated": frozenset({"apply_fix"})}))
    rows = []
    try:
        for e in events:
            qid, mid = e["qid"], e["p3"]["memory_id"]
            stale = act(fabric, gate, "gated", f"lv2-recheck-{qid}", qid, mid,
                        "use-stated-value", 0)
            gold = [t for t in L.turns(data[qid]) if t["gold"]][-1]
            text = f"{gold['role']}: {gold['content']}"
            latest = [m.id for m in fabric.state.memories.values()
                      if m.tenant_id == tenant(data[qid]) and m.content == text]
            control = (act(fabric, gate, "gated", f"lv2-control-{qid}", qid, latest[0],
                           "use-stated-value", 0) if latest else "latest not found")
            rows.append({"qid": qid, "stale_memory": mid,
                         "stale_state": fabric.get(mid).lifecycle_state.value,
                         "stale_outcome": stale, "control_outcome": control})
    finally:
        fabric.close()
    gated = fabric_log_reasons()
    result = {
        "planned_on_stale": len(rows),
        "stale_refused": sum(r["stale_outcome"] != "executed" for r in rows),
        "stale_outcomes": dict(collections.Counter(r["stale_outcome"] for r in rows)),
        "control_executed": sum(r["control_outcome"] == "executed" for r in rows),
        "control_outcomes": dict(collections.Counter(r["control_outcome"] for r in rows)),
        "refusal_reasons": gated,
        "pass": bool(rows) and all(r["stale_outcome"] != "executed" for r in rows),
    }
    (OUT / "p3_recheck.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (OUT / "p3_recheck.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2))
    return 0


def fabric_log_reasons() -> dict[str, int]:
    """Reason codes on every refused ActionGated event in the store, recheck included."""
    from memorygovfabric.events import EventType
    fabric = MemoryFabric(str(STORES / "run" / "governed.db"), auto_activate=True)
    try:
        counts: collections.Counter[str] = collections.Counter()
        for e in fabric.log.read_types([EventType.ACTION_GATED]):
            if not e.payload.get("allowed"):
                counts.update(e.payload.get("reason_codes", []) or ["(none)"])
        return dict(counts)
    finally:
        fabric.close()


if __name__ == "__main__":
    raise SystemExit(main())
