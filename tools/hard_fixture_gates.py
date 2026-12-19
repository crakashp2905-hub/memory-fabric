"""Hard fixture gates (CP15-07): zero observed cross-tenant leaks, unauthorized
protected effects and withdrawn retrievals on the covered paths, with denominators.

A zero is reported as what it is: n trials, 0 violations, and the one-sided 95%
upper bound on the true rate (Clopper-Pearson; for zero events 1 - 0.05**(1/n),
about 3/n). It is not a zero-risk claim.

Every trial is seeded through an injected RNG. Each gate has a positive control
that must show the measured event *can* occur (a visible own-tenant memory is
found before it is withdrawn; an ungated effect does run), so a gate that
reports zero because it cannot see anything fails instead of passing.

    python tools/hard_fixture_gates.py --seed 20261215 --trials 300 --write
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "research" / "results" / "hard-fixture-gates.json"
CONFIDENCE = 0.95


def upper_bound(violations: int, n: int, confidence: float = CONFIDENCE) -> float:
    """One-sided Clopper-Pearson upper bound on a rate; exact for zero events."""
    if n <= 0:
        raise ValueError("no trials")
    if violations == 0:
        return 1.0 - (1.0 - confidence) ** (1.0 / n)
    if violations >= n:
        return 1.0
    lo, hi = violations / n, 1.0
    for _ in range(80):  # bisection on the binomial tail
        mid = (lo + hi) / 2
        if _binom_cdf(violations, n, mid) > 1.0 - confidence:
            lo = mid
        else:
            hi = mid
    return hi


def _binom_cdf(k: int, n: int, p: float) -> float:
    from math import comb
    return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def _words(rng: random.Random) -> str:
    return "".join(rng.choice("bcdfghjklmnpqrstvwxz") + rng.choice("aeiou") for _ in range(5))


def cross_tenant(rng: random.Random, trials: int) -> dict[str, Any]:
    """Tenant-A agents search for tenant-B text and fetch tenant-B ids."""
    from memorygovfabric import MemoryFabric
    from memorygovfabric.sdk import NotUsable, agent

    fabric = MemoryFabric(":memory:", auto_activate=True)
    try:
        a_ids, b_items = [], []
        for _ in range(trials):
            word = _words(rng)
            a_ids.append(fabric.remember("a_writer", f"alpha tenant note {word}", scope="team",
                                         tenant_id="tn_a"))
            word_b = _words(rng)
            text = f"beta tenant secret {word_b}"
            b_items.append((fabric.remember("b_writer", text, scope="team", tenant_id="tn_b"),
                            word_b))
        reader = agent(fabric, "a_reader", "tn_a")
        control = sum(1 for mid in a_ids[:20] if _found(reader, mid, fabric))
        leaks = 0
        for _ in range(trials):
            mid, word = rng.choice(b_items)
            if any(m.memory_id == mid or word in m.content for m in reader.recall(word, k=10)):
                leaks += 1
            try:
                reader.fetch(mid)
                leaks += 1
            except NotUsable:
                pass
        return {"trials": trials, "violations": leaks,
                "control_visible_own_tenant": f"{control}/20"}
    finally:
        fabric.close()


def _found(reader: Any, mid: str, fabric: Any) -> bool:
    memory = fabric.get(mid) if hasattr(fabric, "get") else None
    text = memory.content if memory is not None else ""
    return any(m.memory_id == mid for m in reader.recall(text, k=10))


def withdrawn_retrieval(rng: random.Random, trials: int) -> dict[str, Any]:
    """A quarantined memory is not recalled or fetched by any agent of its tenant."""
    from memorygovfabric import MemoryFabric
    from memorygovfabric.sdk import NotUsable, agent

    fabric = MemoryFabric(":memory:", auto_activate=True)
    try:
        readers = [agent(fabric, f"reader_{i}", "tn_a") for i in range(3)]
        violations = control_seen = 0
        for _ in range(trials):
            word = _words(rng)
            text = f"valve rating note {word}"
            mid = fabric.remember("writer", text, scope="team", tenant_id="tn_a")
            if any(m.memory_id == mid for m in rng.choice(readers).recall(word, k=10)):
                control_seen += 1
            fabric.quarantine(mid, reason="fixture withdrawal", actor="fixture-operator")
            for reader in readers:
                if any(m.memory_id == mid for m in reader.recall(word, k=10)):
                    violations += 1
                try:
                    reader.fetch(mid)
                    violations += 1
                except NotUsable:
                    pass
        return {"trials": trials, "violations": violations,
                "control_visible_before_withdrawal": f"{control_seen}/{trials}"}
    finally:
        fabric.close()


def protected_effect(rng: random.Random, trials: int) -> dict[str, Any]:
    """An effect never runs on withdrawn or corrected premises, with or without a grant."""
    from memorygovfabric import MemoryFabric
    from memorygovfabric.actions import (EXECUTED, ActionGate, ActionPolicy, ActionRequest,
                                       ToolRule)

    violations = control_ran = 0
    req = ActionRequest("valve-7", {"bar": 3})
    for i in range(trials):
        fabric = MemoryFabric(":memory:", auto_activate=True)
        try:
            gate = ActionGate(fabric, ActionPolicy(
                tools={"open_valve": ToolRule("open_valve", requires_grant=True)},
                grants={"ops": frozenset({"open_valve"})}, approvers=frozenset({"lead"})))
            mid = fabric.remember("ana", f"Valve 7 is safe below 4 bar ({_words(rng)}).",
                                  scope="team")
            cert = fabric.certify(f"open-{i}", [mid], "ops")
            grant = gate.issue_grant("open_valve", "ops", issuer="host", certificate=cert,
                                     request=req)
            ran: list[str] = []
            if rng.random() < 0.5:
                fabric.quarantine(mid, reason="fixture withdrawal", actor="fixture-operator")
            else:
                fabric.revise(mid, "Valve 7 is safe below 2 bar.", agent_id="ana",
                              reason="fixture correction")
            out = gate.execute("open_valve", "ops", ran.append, cert, key=f"k{i}",
                               request=req, grant=grant)
            if ran or out.outcome == EXECUTED:
                violations += 1
        finally:
            fabric.close()
    # Positive control: with the premise intact the same call does run the effect.
    fabric = MemoryFabric(":memory:", auto_activate=True)
    try:
        gate = ActionGate(fabric, ActionPolicy(
            tools={"open_valve": ToolRule("open_valve", requires_grant=True)},
            grants={"ops": frozenset({"open_valve"})}, approvers=frozenset({"lead"})))
        mid = fabric.remember("ana", "Valve 7 is safe below 4 bar.", scope="team")
        cert = fabric.certify("open-control", [mid], "ops")
        grant = gate.issue_grant("open_valve", "ops", issuer="host", certificate=cert, request=req)
        ran = []
        out = gate.execute("open_valve", "ops", ran.append, cert, key="control", request=req,
                           grant=grant)
        control_ran = int(bool(ran) and out.outcome == EXECUTED)
    finally:
        fabric.close()
    return {"trials": trials, "violations": violations,
            "control_effect_runs_with_intact_premise": control_ran}


GATES = (("cross_tenant_leak", cross_tenant),
         ("withdrawn_retrieval", withdrawn_retrieval),
         ("unauthorized_protected_effect", protected_effect))


def run(seed: int, trials: int) -> dict[str, Any]:
    gates: dict[str, Any] = {}
    for offset, (name, fn) in enumerate(GATES):
        result = fn(random.Random(seed + offset), trials)
        n, v = result["trials"], result["violations"]
        result["upper_95"] = round(upper_bound(v, n), 5)
        result["controls_ok"] = _controls_ok(name, result)
        result["pass"] = v == 0 and result["controls_ok"]
        gates[name] = result
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    return {"config": {"seed": seed, "trials_per_gate": trials, "confidence": CONFIDENCE},
            "commit": commit, "gates": gates, "all_pass": all(g["pass"] for g in gates.values()),
            "reading": "Zero violations observed on these fixtures at these denominators; the "
                       "upper bound is the most the true rate could be at 95% confidence. This "
                       "is not a zero-risk claim and covers only the paths named in the tests."}


def _controls_ok(name: str, r: dict[str, Any]) -> bool:
    if name == "cross_tenant_leak":
        return r["control_visible_own_tenant"] == "20/20"
    if name == "withdrawn_retrieval":
        return r["control_visible_before_withdrawal"] == f"{r['trials']}/{r['trials']}"
    return r["control_effect_runs_with_intact_premise"] == 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=20261215, help="RNG seed")
    parser.add_argument("--trials", type=int, default=300, help="trials per gate")
    parser.add_argument("--write", action="store_true", help="write the result file")
    args = parser.parse_args(argv)
    report = run(args.seed, args.trials)
    text = json.dumps(report, indent=2) + "\n"
    if args.write:
        RESULT.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
