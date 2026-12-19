"""CP05-13: incident metrics across a seeded scenario set (offline, in-process).

Each scenario spreads one wrong policy (derived by 1-5 agents, optionally cited, used
for 0-3 gated actions, optionally sent to a peer that is offline until delivery) next
to an independent correct branch, then takes it from open to CLOSED the way an operator
would. The metrics are the ledger's own `metrics()`, plus one measured separately:
`independent_withdrawn` (a false block: a record with independent support that was
withdrawn). Times come from the real clock and are what the store spends, with no human
think time; they are not a measure of how long people take. This is a scenario set, not a
pilot, and says nothing about operator workload with real operators.

    python experiments/cp05_incident_scenarios.py --write
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research" / "results" / "cp05-incident-scenarios.json"
SEED = 20261401
SCENARIOS = 30


def run_one(rng: random.Random) -> dict[str, Any]:
    from memorygovfabric import MemoryFabric
    from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
    from memorygovfabric.dispatcher import Dispatcher
    from memorygovfabric.events import EventType
    from memorygovfabric.federation import offer
    from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                                   rule_must_be_active, rule_restricted_stays_private)
    from memorygovfabric.incidents import CLOSED, VERIFIED, IncidentLedger
    from memorygovfabric.model import LifecycleState, Scope
    from memorygovfabric.transport import InProcessTransport, Peer, PeerRegistry

    firewall = Firewall(rules=(rule_restricted_stays_private, rule_must_be_active,
                               rule_capabilities_must_be_granted))
    fabric = MemoryFabric(":memory:", firewall=firewall, auto_activate=True)
    peer = MemoryFabric(":memory:", firewall=firewall)
    try:
        n_derived = rng.randint(1, 5)
        n_actions = rng.randint(0, 3)
        with_peer = rng.random() < 0.6
        n_independent = rng.randint(1, 3)
        bad = fabric.remember("policy-bot", "Refunds over 500 need no approval", scope="team")
        good = fabric.remember("finance", "Refunds over 500 need a manager's approval",
                               scope="team")
        for i in range(n_derived):
            fabric.derive(f"agent-{i}", f"Refund {800 + i} can go out without approval",
                          parents=[bad], scope="team")
        independent = [fabric.derive(f"indep-{i}", f"Refund {600 + i} waits for a manager",
                                     parents=[good], scope="team") for i in range(n_independent)]
        fabric.retrieve("agent-d", "refund approval")
        if rng.random() < 0.5:
            fabric.cite("agent-0", "ep-1", bad)
        if with_peer:
            fabric.share(bad, Scope.FEDERATED, actor="op")
            offer(fabric, bad, peer, recipient_agent="peer-agent")
        gate = ActionGate(fabric, ActionPolicy(
            tools={"refund": ToolRule("refund")},
            grants={**{f"agent-{i}": frozenset({"refund"}) for i in range(n_derived)},
                    "indep-0": frozenset({"refund"})}))
        for i in range(n_actions):
            agent = f"agent-{i % n_derived}"
            gate.authorize("refund", agent, fabric.certify(f"c{i}", [bad], agent))

        ledger = IncidentLedger(fabric)
        inc = ledger.open(reporter="analyst", memory_ids=[bad], trigger={"kind": "operator"},
                          severity="high")
        iid = ledger.investigate(inc.incident_id, actor="analyst").incident_id
        snap = ledger.get(iid).snapshot[bad]
        ledger.contain(iid, actor="analyst", reason="wrong refund policy",
                       digests={bad: snap["digest"]})
        stale = gate.authorize("refund", "agent-0", fabric.certify("stale", [bad], "agent-0"))
        valid = gate.authorize("refund", "indep-0",
                               fabric.certify("valid", [independent[0]], "indep-0"))
        ledger.register_replacement(iid, "Refunds over 500 need a manager's approval (corrected)",
                                    actor="analyst", replaces=bad)
        ledger.recover(iid, actor="analyst")
        if with_peer:
            registry = PeerRegistry({fabric.store_id: Peer(fabric.store_id, "x", b"k")})
            Dispatcher(fabric, InProcessTransport({peer.store_id: peer},
                                                  registry=registry)).run_once()
        report = ledger.verify(iid, actor="analyst")
        reconciled = 0
        for e in fabric.log.read_types([EventType.ACTION_GATED]):
            if not report["verified"]:
                ledger.reconcile(iid, f"action:{e.seq}", "checked: no payout", actor="analyst")
                reconciled += 1
        report = ledger.verify(iid, actor="analyst")
        closed = False
        if report["verified"]:
            closed = ledger.transition(iid, CLOSED, actor="analyst").state == CLOSED
        m = ledger.metrics(iid)
        state = fabric.state.memories
        withdrawn_independent = sum(1 for r in independent + [good]
                                    if state[r].lifecycle_state is not LifecycleState.ACTIVE)
        return {"derived": n_derived, "actions": n_actions, "peer": with_peer,
                "independent": n_independent + 1, "stale_action_refused": not stale.allowed,
                "valid_action_allowed": bool(valid.allowed), "verified": bool(report["verified"]),
                "closed": closed, "reached_verified": m["time_to_recover_ms"] is not None,
                "correction_completeness": m["correction_completeness"],
                "independent_withdrawn": withdrawn_independent,
                "unresolved_at_end": len(m["unresolved"]),
                "operator_steps": m["operator_steps"],
                "detect_ms": m["time_to_detect_ms"], "contain_ms": m["time_to_contain_ms"],
                "recover_ms": m["time_to_recover_ms"], "reconciled_actions": reconciled,
                "unresolved_stages": VERIFIED if report["verified"] else report["unresolved"][:3]}
    finally:
        peer.close()
        fabric.close()


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def stat(key: str) -> dict[str, float | None]:
        xs = [r[key] for r in rows if r[key] is not None]
        if not xs:
            return {"n": 0, "mean": None, "p50": None, "max": None}
        return {"n": len(xs), "mean": round(statistics.mean(xs), 3),
                "p50": round(statistics.median(xs), 3), "max": max(xs)}
    n = len(rows)
    return {"scenarios": n,
            "closed": sum(r["closed"] for r in rows),
            "stale_actions_refused": sum(r["stale_action_refused"] for r in rows),
            "valid_actions_allowed": sum(r["valid_action_allowed"] for r in rows),
            "unresolved_at_end_total": sum(r["unresolved_at_end"] for r in rows),
            "independent_records": sum(r["independent"] for r in rows),
            "independent_withdrawn_total": sum(r["independent_withdrawn"] for r in rows),
            "correction_completeness": stat("correction_completeness"),
            "operator_steps": stat("operator_steps"),
            "detect_ms": stat("detect_ms"), "contain_ms": stat("contain_ms"),
            "recover_ms": stat("recover_ms"),
            "actions_needing_reconciliation": sum(r["reconciled_actions"] for r in rows)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=SEED, help="RNG seed")
    parser.add_argument("--scenarios", type=int, default=SCENARIOS, help="number of scenarios")
    parser.add_argument("--write", action="store_true", help="write the result file")
    args = parser.parse_args(argv)
    rng = random.Random(args.seed)
    rows = [run_one(random.Random(rng.random())) for _ in range(args.scenarios)]
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    report = {"config": {"seed": args.seed, "scenarios": args.scenarios}, "commit": commit,
              "summary": summarise(rows), "rows": rows,
              "reading": "Seeded in-process scenarios. Times are store time on this machine, "
                         "without human think time. This is not a pilot and measures nothing "
                         "about real operators."}
    text = json.dumps(report, indent=2, default=str) + "\n"
    if args.write:
        OUT.write_text(text, encoding="utf-8")
    sys.stdout.write(json.dumps(report["summary"], indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
