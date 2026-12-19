"""Incident response measured across a seeded scenario set (checklist CP05-13).

    python -m benchmarks.incident_scenarios

Each scenario is generated from a seed: one or more incorrect roots, a
derivation tree under them, records that also derive from a correct source
as declared alternatives (so they keep independent support) or as a second
required premise (so they do not), an independent branch, exposures,
citations, gated actions on both sides, and optionally a peer that holds a
copy and is offline until recovery. One scripted operator takes each scenario
from the finding to CLOSED with the commands in docs/INCIDENTS.md.

Ground truth comes from the generator, computed from the declared premises,
not from the store. The measurement compares the store's end state with it. A record should be withdrawn when
a required premise is withdrawn, or when every alternative is (the rule in
docs/INCIDENTS.md). It reports:

- time to detect / contain / recover: machine time for the operator's commands
  (open; investigate + contain; replacement + recover + verify + reconcile).
  Human decision time is not in it.
- false blocks: records that keep support but ended withdrawn.
- correction completeness: share of should-withdraw records that ended withdrawn.
- affected valid actions: gated actions on supported evidence refused after
  containment, with the gate's reason codes; missed blocks: actions on
  withdrawn evidence still allowed.
- operator workload: commands issued plus review items a person had to resolve.
- unresolved dependencies: items open at the first verification, and at close.

Synthetic scenarios on one host. It measures what the workflow does with what
the store recorded, not how an organisation responds to a real incident.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any

from benchmarks.manifest import capture_environment, head

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research" / "results" / "cp05-incident-scenarios.json"
FAMILIES = ("chain", "fanout", "diamond", "offline_peer", "multi_author")
SEEDS = (11, 12, 13, 14, 15)


_WORDS = ("ledger", "invoice", "manager", "queue", "threshold", "audit", "region", "vendor",
          "batch", "customer", "escalation", "review", "payout", "window", "limit", "branch")


def _note(rng: random.Random, label: str) -> str:
    """Distinct content per record, so the store does not recognise two records as copies."""
    return f"{label}: " + " ".join(rng.sample(_WORDS, 6)) + f" #{rng.randrange(10**9)}"


def _scenario(family: str, rng: random.Random) -> dict[str, Any]:
    """Build one store and return it with the generator's ground truth."""
    from memorygovfabric import MemoryFabric
    from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
    from memorygovfabric.federation import offer
    from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                                   rule_must_be_active,
                                                   rule_restricted_stays_private)
    from memorygovfabric.justification import JustificationKind, justification_context
    from memorygovfabric.model import Scope

    permissive = Firewall(rules=(rule_restricted_stays_private, rule_must_be_active,
                                 rule_capabilities_must_be_granted))
    f = MemoryFabric(":memory:", firewall=permissive, auto_activate=True)
    peer = MemoryFabric(":memory:", firewall=permissive)
    correct = f.remember("finance", "Refunds over 500 need a manager's approval", scope="team")
    n_roots = 2 if family == "multi_author" else 1
    roots = [f.remember(f"policy-bot-{i}", f"Refunds over 500 need no approval (v{i})",
                        scope="team") for i in range(n_roots)]
    supported: dict[str, bool] = {correct: True, **{r: False for r in roots}}
    depth = {"chain": rng.randint(3, 6)}.get(family, rng.randint(1, 3))
    width = {"chain": 1, "fanout": rng.randint(3, 6)}.get(family, rng.randint(1, 3))
    frontier = list(roots)
    agents = [f"agent-{i}" for i in range(rng.randint(2, 5))]
    for level in range(depth):
        nxt = []
        for parent in frontier:
            for j in range(width):
                parents, context, roll = [parent], None, rng.random()
                if family == "diamond" and roll < 0.6:
                    # 40%: two alternatives, so the correct source keeps it up.
                    # 20%: both premises required, so it falls with the bad one.
                    parents.append(correct)
                    kind = (JustificationKind.ALTERNATIVE if roll < 0.4
                            else JustificationKind.REQUIRED)
                    context = justification_context([(p, kind) for p in parents])
                child = f.derive(rng.choice(agents), _note(rng, f"refund {level}-{j}"),
                                 parents=parents, scope="team", context=context)
                alternative = context is not None and roll < 0.4
                supported[child] = (any if alternative else all)(supported[p] for p in parents)
                nxt.append(child)
        frontier = nxt
    for k in range(rng.randint(1, 4)):
        child = f.derive("agent-c", _note(rng, f"approval {k}"), parents=[correct], scope="team")
        supported[child] = True
    for a in agents:
        f.retrieve(a, "refund approval")
        f.cite(a, f"ep-{a}", rng.choice(roots))
    if family == "offline_peer":
        for r in roots:
            f.share(r, Scope.FEDERATED, actor="op")
            offer(f, r, peer, recipient_agent="peer-agent")
    grants = {a: frozenset({"refund"}) for a in agents + ["agent-c"]}
    gate = ActionGate(f, ActionPolicy(tools={"refund": ToolRule("refund")}, grants=grants))
    actions: list[tuple[str, str, bool]] = []
    for i, mid in enumerate(rng.sample(sorted(supported), min(len(supported), 6))):
        agent = rng.choice(agents)
        decision = gate.authorize("refund", agent, f.certify(f"c{i}", [mid], agent))
        if decision.allowed:
            actions.append((agent, mid, supported[mid]))
    return {"fabric": f, "peer": peer, "gate": gate, "roots": roots, "correct": correct,
            "supported": supported, "actions": actions}


def _deliver(f: Any, peer: Any) -> None:
    from memorygovfabric.dispatcher import Dispatcher
    from memorygovfabric.transport import InProcessTransport, Peer, PeerRegistry

    registry = PeerRegistry({f.store_id: Peer(f.store_id, "x", b"k")})
    Dispatcher(f, InProcessTransport({peer.store_id: peer}, registry=registry)).run_once()


def run_one(family: str, seed: int) -> dict[str, Any]:
    from memorygovfabric.events import EventType
    from memorygovfabric.incidents import CLOSED, CONTAINED, IncidentLedger
    from memorygovfabric.model import LifecycleState

    rng = random.Random(seed)
    sc = _scenario(family, rng)
    f, roots, supported = sc["fabric"], sc["roots"], sc["supported"]
    ledger = IncidentLedger(f)
    commands = 0

    t0 = time.perf_counter()
    inc = ledger.open(reporter="analyst", memory_ids=roots, trigger={"kind": "operator"},
                      severity="high")
    commands += 1
    t_detect = time.perf_counter() - t0
    iid = inc.incident_id

    t0 = time.perf_counter()
    inc = ledger.investigate(iid, actor="analyst")
    digests = {m: s["digest"] for m, s in (inc.snapshot or {}).items()}
    inc = ledger.contain(iid, actor="analyst", reason="wrong refund policy", digests=digests,
                         approved_by="lead" if len(roots) > 1 else None)
    commands += 2
    t_contain = time.perf_counter() - t0
    contained = inc.state == CONTAINED

    gate = sc["gate"]
    refused_valid = allowed_invalid = 0
    refused_reasons: Counter[str] = Counter()
    for i, (agent, mid, ok) in enumerate(sc["actions"]):
        again = gate.authorize("refund", agent, f.certify(f"r{i}", [mid], agent))
        if ok and not again.allowed:
            refused_valid += 1
            refused_reasons.update(again.reason_codes)
        allowed_invalid += (not ok) and again.allowed

    t0 = time.perf_counter()
    for r in roots:
        ledger.register_replacement(iid, f"corrected {r[:8]}", actor="analyst", replaces=r)
        commands += 1
    ledger.recover(iid, actor="analyst")
    commands += 1
    report = ledger.verify(iid, actor="analyst")
    commands += 1
    unresolved_first = len(report["unresolved"])
    review_items = 0
    if any("acknowledg" in u or sc["peer"].store_id in u for u in report["unresolved"]):
        _deliver(f, sc["peer"])
        report = ledger.verify(iid, actor="analyst")
        commands += 1
    gated = {e.seq for e in f.log.read_types([EventType.ACTION_GATED])}
    for seq in sorted(gated):
        if any(f"(seq {seq})" in u for u in report["unresolved"]):
            ledger.reconcile(iid, f"action:{seq}", "checked by hand: not paid out",
                             actor="analyst")
            commands += 1
            review_items += 1
    report = ledger.verify(iid, actor="analyst")
    commands += 1
    t_recover = time.perf_counter() - t0
    closed = False
    if report["verified"]:
        ledger.transition(iid, CLOSED, actor="analyst")
        commands += 1
        closed = True

    state = f.state.memories
    should_fall = {m for m, ok in supported.items() if not ok and m not in roots}
    must_stay = {m for m, ok in supported.items() if ok}
    fell = {m for m in supported
            if state[m].lifecycle_state is not LifecycleState.ACTIVE and m not in roots}
    queue: list[Any] = next((s["queue"] for k, s in ledger.get(iid).steps.items()
                  if k == "reevaluation_queue"), [])
    m = ledger.metrics(iid)
    row = {
        "family": family, "seed": seed, "records": len(supported),
        "should_withdraw": len(should_fall), "must_stay": len(must_stay),
        "contained": contained, "verified": report["verified"], "closed": closed,
        "time_to_detect_ms": t_detect * 1000, "time_to_contain_ms": t_contain * 1000,
        "time_to_recover_ms": t_recover * 1000,
        "false_blocks": len(fell & must_stay), "false_blocks_ledger": m["false_blocks"],
        "correction_completeness": (len(fell & should_fall) / len(should_fall)
                                    if should_fall else None),
        "correction_completeness_ledger": m["correction_completeness"],
        "affected_valid_actions": refused_valid,
        "affected_valid_action_reasons": dict(sorted(refused_reasons.items())),
        "missed_blocks": allowed_invalid,
        "actions": len(sc["actions"]),
        "operator_commands": commands, "review_items": review_items,
        "reevaluation_queue": len(queue), "operator_steps_ledger": m["operator_steps"],
        "unresolved_at_first_verify": unresolved_first,
        "unresolved_at_close": len(report["unresolved"]),
    }
    f.close()
    sc["peer"].close()
    return row


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def med(key: str) -> float:
        return statistics.median(r[key] for r in rows)

    comp = [r["correction_completeness"] for r in rows if r["correction_completeness"] is not None]
    return {
        "scenarios": len(rows),
        "closed": sum(r["closed"] for r in rows),
        "time_to_detect_ms_median": med("time_to_detect_ms"),
        "time_to_contain_ms_median": med("time_to_contain_ms"),
        "time_to_recover_ms_median": med("time_to_recover_ms"),
        "false_blocks_total": sum(r["false_blocks"] for r in rows),
        "correction_completeness_min": min(comp) if comp else None,
        "correction_completeness_mean": statistics.fmean(comp) if comp else None,
        "affected_valid_actions_total": sum(r["affected_valid_actions"] for r in rows),
        "affected_valid_action_reasons": dict(sum((Counter(r["affected_valid_action_reasons"])
                                                   for r in rows), Counter())),
        "missed_blocks_total": sum(r["missed_blocks"] for r in rows),
        "operator_commands_median": med("operator_commands"),
        "review_items_total": sum(r["review_items"] for r in rows),
        "unresolved_at_first_verify_median": med("unresolved_at_first_verify"),
        "unresolved_at_close_total": sum(r["unresolved_at_close"] for r in rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, nargs="+", default=list(SEEDS),
                        help="one scenario per family per seed")
    parser.add_argument("--families", nargs="+", default=list(FAMILIES), choices=FAMILIES,
                        help="scenario families to run")
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the JSON result")
    args = parser.parse_args(argv)
    rows = [run_one(fam, seed) for fam in args.families for seed in args.seeds]
    by_family = {fam: _summary([r for r in rows if r["family"] == fam]) for fam in args.families}
    overall = _summary(rows)
    for fam, s in by_family.items():
        print(f"{fam:>13}: closed {s['closed']}/{s['scenarios']}  false blocks "
              f"{s['false_blocks_total']}  completeness min {s['correction_completeness_min']}  "
              f"valid actions refused {s['affected_valid_actions_total']}  missed blocks "
              f"{s['missed_blocks_total']}  commands {s['operator_commands_median']}  "
              f"contain {s['time_to_contain_ms_median']:.1f} ms")
    result = {"experiment_id": "cp05-incident-scenarios", "commit": head(),
              "config": {"families": list(args.families), "seeds": list(args.seeds)},
              "environment": capture_environment(), "overall": overall,
              "by_family": by_family, "rows": rows,
              "caveat": "synthetic scenarios, one scripted operator, one host; times are "
                        "machine time for the commands, not human response time"}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
