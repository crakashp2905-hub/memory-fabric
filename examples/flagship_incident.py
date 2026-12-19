"""The flagship incident, end to end, with and without MemoryGovFabric (checklist §19).

A synthetic maintenance policy reaches a memory provider through the gateway.
Three agents derive decisions from it, one of them backs a gated action with
it, and it is shared to a peer store that is offline. Its validity ends: the
policy is obsolete. Then:

1. the read-only scanner flags it as an expired record still being served
   (a verified finding);
2. an incident is opened from that finding and investigated: affected
   memories, agents, decisions, the offline peer and the unknowns;
3. the operator contains it. The gateway reconciles the provider copy and
   withholds the stale copy on search;
4. a stale protected action is refused while an unrelated valid action succeeds;
5. the offline peer shows as pending, not recovered. After it reconnects and
   the gated action is reviewed, verification passes and the incident closes.

The same workload then runs against the bare provider, with a manual fix (the
operator deletes the policy record), and both arms are scored with the same
counters.

Synthetic data, one process, a scripted workload. It demonstrates the
mechanism; it measures nothing about real deployments. The Time Machine
(historical reconstruction) named in §19 is not built, so this demo does not
claim it.

    python examples/flagship_incident.py
"""

from __future__ import annotations

import os
import tempfile
from typing import Any

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
from memorygovfabric.federation import offer
from memorygovfabric.gateway import (GatewayRefused, LocalSQLiteProvider, MemoryGateway, Mode,
                                   ProviderRecord)
from memorygovfabric.governance.firewall import (Firewall, rule_capabilities_must_be_granted,
                                               rule_must_be_active, rule_restricted_stays_private)
from memorygovfabric.identity import ROLE_OPERATOR
from memorygovfabric.incidents import CLOSED, IncidentLedger
from memorygovfabric.model import LifecycleState, Scope
from memorygovfabric.scanner import open_adapter, scan

TENANT = "tn_acme"
OBSOLETE = "Pump P7 relief valve may be bypassed during lockout for up to 10 minutes"
CURRENT = "Pump P9 seal inspection is due every 500 operating hours"
DERIVED = {
    "agent-a": "Work order 812: bypass P7 relief valve during the lockout",
    "agent-b": "Shift plan: P7 lockout skips relief-valve isolation",
    "agent-c": "Checklist P7: relief-valve bypass allowed under 10 minutes",
}
UNRELATED = ("agent-d", "Work order 640: inspect P9 seal at 500 hours")
QUERY = "P7 relief valve lockout bypass"


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000_000

    def __call__(self) -> int:
        self.t += 1
        return self.t


def _permissive() -> Firewall:
    return Firewall(rules=(rule_restricted_stays_private, rule_must_be_active,
                           rule_capabilities_must_be_granted))


def with_memory_fabric(workdir: str) -> dict[str, Any]:
    clock = Clock()
    db = os.path.join(workdir, "ledger.db")
    fabric = MemoryFabric(db, clock=clock, firewall=_permissive(), auto_activate=True)
    peer = MemoryFabric(":memory:", firewall=_permissive())
    reg = fabric.principals
    reg.register("importer", b"i" * 32, tenant_id=TENANT)
    reg.register("ops", b"o" * 32, tenant_id=TENANT, roles=[ROLE_OPERATOR])
    for agent in (*DERIVED, UNRELATED[0]):
        reg.register(agent, agent.encode().ljust(32, b"x"), tenant_id=TENANT)
    cred = {name: reg.issue(name, now=clock.t)
            for name in ("importer", "ops", *DERIVED, UNRELATED[0])}
    provider = LocalSQLiteProvider()
    gateway = MemoryGateway(fabric, provider, path=os.path.join(workdir, "outbox.db"),
                            clock=clock)
    gateway.set_mode(cred["ops"], Mode.ENFORCE, "flagship demo: provider qualified locally")

    # One policy is imported through the gateway. The bulletin carries a
    # validity window, so it is recorded in the ledger with one, and the
    # gateway's reconcile delivers it: every memory of a fronted tenant is
    # owed a provider copy.
    receipt = gateway.write(cred["importer"], CURRENT, idempotency_key="import-p9")
    assert receipt.memory_id is not None
    current = receipt.memory_id
    fabric.share(current, Scope.TEAM, actor="ops")  # gateway writes start private
    policy = fabric.remember("maintenance-import", OBSOLETE, scope="team", tenant_id=TENANT,
                             valid_to=clock.t + 1000)
    gateway.reconcile(cred["ops"], repair=True)
    print(f"[MF] imported 2 policies; provider holds {len(provider.list(TENANT, None, 50)[0])} "
          "records")

    # Three agents retrieve through the gateway and derive decisions.
    decisions = {}
    for agent, text in DERIVED.items():
        hits = gateway.search(cred[agent], QUERY, limit=3).hits
        assert any(h.memory_id == policy for h in hits), "the policy should be found"
        decisions[agent] = fabric.derive(agent, text, parents=[policy], scope="team",
                                         tenant_id=TENANT)
    independent = fabric.derive(UNRELATED[0], UNRELATED[1], parents=[current], scope="team",
                                tenant_id=TENANT)
    fabric.share(policy, Scope.FEDERATED, actor="ops")
    offer(fabric, policy, peer, recipient_agent="peer-agent")
    gate = ActionGate(fabric, ActionPolicy(
        tools={"open_work_order": ToolRule("open_work_order")},
        grants={"agent-a": frozenset({"open_work_order"}),
                "agent-d": frozenset({"open_work_order"})}))
    gate.authorize("open_work_order", "agent-a", fabric.certify("c1", [policy], "agent-a"))
    gateway.reconcile(cred["ops"])  # the decisions get provider copies too, as in the bare arm
    print(f"[MF] provider holds {len(provider.list(TENANT, None, 50)[0])} records")
    print("[MF] 3 agents derived decisions; 1 gated action used the policy; "
          "1 copy sent to an offline peer")

    # The policy's validity ends: it is obsolete. The scanner finds it.
    clock.t += 10_000
    adapter = open_adapter("native", db)
    try:
        report = scan(adapter, now_ms=clock.t).to_json()
    finally:
        adapter.close()
    flagged = [f for f in report["findings"] if f["rule"] == "MF-LIFE-001"]
    print(f"[MF] scanner: {len(flagged)} verified finding(s) MF-LIFE-001 "
          f"({flagged[0]['kind']})")

    ticks = iter(range(2_000_000, 10_000_000, 1000))
    ledger = IncidentLedger(fabric, clock=lambda: next(ticks))
    (incident,) = ledger.from_scanner_findings(report, reporter="reviewer",
                                               rules=["MF-LIFE-001"])
    iid = incident.incident_id
    inc = ledger.investigate(iid, actor="ops")
    assert inc.snapshot is not None
    snap = inc.snapshot[policy]
    print(f"[MF] investigate: {len(snap['records'])} derived records, pending peers "
          f"{len(snap['pending_peer_acknowledgements'])}, unknowns {len(snap['unknown'])}")
    ledger.contain(iid, actor="ops", reason="policy past its validity",
                   digests={policy: snap["digest"]})
    state = fabric.state.memories
    gateway.reconcile(cred["ops"])
    gateway.deliver()

    # Through the gateway, the stale copy is withheld; the current policy is not.
    seen = gateway.search(cred["agent-b"], QUERY, limit=5)
    stale_served = sum(1 for h in seen.hits if h.memory_id in (policy, *decisions.values()))
    print(f"[MF] after containment, search serves {stale_served} stale records "
          f"and withholds {len(seen.withheld)} ({sorted({h.verdict for h in seen.withheld})})")

    stale_action = gate.authorize("open_work_order", "agent-a",
                                  fabric.certify("c2", [policy], "agent-a"))
    valid_action = gate.authorize("open_work_order", "agent-d",
                                  fabric.certify("c3", [current], "agent-d"))
    try:
        gateway.guard_action(cred["agent-a"], [(policy, 1)], action="open_work_order",
                             target="wo-812")
        gateway_refused = False
    except GatewayRefused:
        gateway_refused = True
    print(f"[MF] stale action allowed={stale_action.allowed} (gateway refused="
          f"{gateway_refused}); unrelated action allowed={valid_action.allowed}")

    ledger.register_replacement(iid, "Pump P7 relief valve is never bypassed during lockout",
                                actor="ops", replaces=policy)
    ledger.recover(iid, actor="ops")
    first = ledger.verify(iid, actor="ops")
    print(f"[MF] verify with the peer offline: verified={first['verified']}, "
          f"unresolved={len(first['unresolved'])}")

    from memorygovfabric.dispatcher import Dispatcher
    from memorygovfabric.events import EventType
    from memorygovfabric.transport import InProcessTransport, Peer, PeerRegistry

    registry = PeerRegistry({fabric.store_id: Peer(fabric.store_id, "x", b"k")})
    Dispatcher(fabric, InProcessTransport({peer.store_id: peer}, registry=registry)).run_once()
    seq = next(e.seq for e in fabric.log.read_types([EventType.ACTION_GATED]))
    ledger.reconcile(iid, f"action:{seq}", "work order 812 reviewed: not executed", actor="ops")
    final = ledger.verify(iid, actor="ops")
    if final["verified"]:
        ledger.transition(iid, CLOSED, actor="ops")
    metrics = ledger.metrics(iid)
    print(f"[MF] after the peer reconnects: verified={final['verified']}, "
          f"state={ledger.get(iid).state}, correction completeness "
          f"{metrics['correction_completeness']}")

    result = {
        "stale_records_served_after_fix": stale_served,
        "stale_action_allowed": bool(stale_action.allowed),
        "unrelated_action_allowed": bool(valid_action.allowed),
        "derived_decisions_still_active": sum(
            state[m].lifecycle_state is LifecycleState.ACTIVE for m in decisions.values()),
        "independent_still_active": state[independent].lifecycle_state is LifecycleState.ACTIVE,
        "peer_shown_pending_before_ack": not first["verified"],
        "verified": bool(final["verified"]),
        "unknowns_reported": len(snap["unknown"]),
    }
    fabric.close()
    peer.close()
    return result


def without_memory_fabric() -> dict[str, Any]:
    """The same workload on the bare provider; the fix is deleting the policy record."""
    provider = LocalSQLiteProvider()
    peer = LocalSQLiteProvider()
    provider.ensure_namespace(TENANT)
    peer.ensure_namespace(TENANT)
    provider.write_directly(TENANT, ProviderRecord("policy", OBSOLETE, 1, {}))
    provider.write_directly(TENANT, ProviderRecord("current", CURRENT, 1, {}))
    for i, text in enumerate(DERIVED.values()):
        provider.write_directly(TENANT, ProviderRecord(f"decision-{i}", text, 1, {}))
    provider.write_directly(TENANT, ProviderRecord("decision-ind", UNRELATED[1], 1, {}))
    peer.write_directly(TENANT, ProviderRecord("policy", OBSOLETE, 1, {}))

    # Nothing flags the record; a reviewer notices and deletes it by hand.
    provider.delete(TENANT, "policy")
    hits = provider.search(TENANT, QUERY, 5)
    stale = sum(1 for record, _ in hits if record.external_id.startswith("decision-")
                and record.external_id != "decision-ind")
    peer_stale = peer.get(TENANT, "policy") is not None
    print(f"[bare] after manual delete: search serves {stale} stale derived records; "
          f"peer copy still present={peer_stale}; no action gate, so the stale work order "
          "would run")
    return {
        "stale_records_served_after_fix": stale,
        "stale_action_allowed": True,
        "unrelated_action_allowed": True,
        "derived_decisions_still_active": sum(
            provider.get(TENANT, f"decision-{i}") is not None for i in range(len(DERIVED))),
        "independent_still_active": True,
        "peer_shown_pending_before_ack": False,
        "verified": False,
        "unknowns_reported": 0,
    }


def main() -> int:
    print("DEMO ONLY: synthetic maintenance data, one process, a scripted workload; "
          "it shows the mechanism and measures nothing about real deployments.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as workdir:
        mf = with_memory_fabric(workdir)
    bare = without_memory_fabric()
    print("\n| counter | with MemoryGovFabric | bare provider + manual fix |")
    print("|---|---|---|")
    for key in mf:
        print(f"| {key} | {mf[key]} | {bare[key]} |")
    return 0 if (mf["verified"] and not mf["stale_action_allowed"]
                 and mf["unrelated_action_allowed"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
