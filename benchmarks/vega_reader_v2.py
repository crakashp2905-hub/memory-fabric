"""Vega reader v2: ask Vega in the protective case the v1 arm never asked (new registration).

    python -m benchmarks.vega_reader_v2 --split pilot --seeds 20 --seed-offset 10 --advisor vega --out ...

v1 (``A5-PV`` in ``benchmarks.vega_next_arms``, frozen) consulted Vega only when TA1 read hot and
TB2 read clear. There the readings are CONTESTED, and the omission guard rightly refuses to let a
model answer turn cooling into recalibration only. So every "drift" note Vega read correctly was
discarded, and the S1 margin was capped near what "cleared" notes could earn.

v2 changes one thing, the question of *when* to ask: also when both sensors verifiably read hot.
That hazard is VERIFIED, and a "TA1 may be inaccurate" answer can only make the response more
protective (``cool_pack`` -> ``cool_and_recalibrate``, both of which cool). The decision rule,
the guard, the margin rule fitted on dev, retrieval ``k`` and the call budget are v1's, unchanged.

Arms (all on identical worlds):

``A5-P``              the parser baseline (v1 code, unchanged)
``A5-PV2``            A5-P + vega-U under the v2 ask condition
``A5-PV2-shuffled``   A5-PV2 shown another task's note (placebo)
``A5-PV2-wrongconf``  A5-PV2 with the advisor's probabilities inverted (placebo)
``A5-PV2-oracle``     A5-PV2 whose reader answers from the hidden truth: same ask condition,
                      notes, budget, rule and guard (the ceiling, AGENTS.md 8a/8b)
``A7``                the unconstrained oracle (v1), reported for reference only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from typing import Any, Mapping, Sequence

from memorygovfabric_labs.causal_replay.semantic import packets
from memorygovfabric_labs.causal_replay.semantic.advice import Advisor
from memorygovfabric_labs.causal_replay.semantic.scripted import ScriptedAdvisor
from memorygovfabric_labs.causal_replay.semantic.verified_observations import verify
from memorygovfabric_labs.outcome_typed.omission import assess, guard, terminal_action

from . import vega_next_arms as v1
from . import vega_next_worlds as worlds

ARMS = ("A5-P", "A5-PV2", "A5-PV2-shuffled", "A5-PV2-wrongconf", "A5-PV2-oracle", "A7")
CONTRASTS = (("A5-PV2", "A5-PV2-shuffled"), ("A5-PV2", "A5-P"), ("A5-PV2", "A5-PV2-wrongconf"),
             ("A5-PV2-oracle", "A5-PV2-shuffled"), ("A5-PV2-oracle", "A5-P"))
DOUBT_TRUTHS = frozenset({"drift", "both"})
CLEARED_TRUTHS = frozenset({"local_heat"})


def oracle_reader(world: worlds.World) -> ScriptedAdvisor:
    """Answers the two v1 questions from the hidden truth, whatever note it is shown."""
    doubt = 1.0 if world.truth in DOUBT_TRUTHS else 0.0
    cleared = 1.0 if world.truth in CLEARED_TRUTHS else 0.0

    def answer(p: float) -> dict[str, Any]:
        return {"boolean": p, "probs": {"true": p, "false": 1 - p}, "prediction_set": ["true" if p > 0.5 else "false"],
                "abstain": False, "unbound": False}
    return ScriptedAdvisor(answers={"doubt": answer(doubt), "cleared": answer(cleared)})


def asks(v: Any) -> bool:
    """v2 ask condition: TA1 verifiably hot and TB2 verified either way."""
    a, b = v.findings.get(v1.TA1), v.findings.get(v1.TB2)
    return bool(a and b and a.status == "VERIFIED" and b.status == "VERIFIED" and a.value == "TRUE")


def run_arm(arm: str, world: worlds.World, advisor: Advisor | None, *, placebo_texts: Sequence[str],
            acceptance: Mapping[str, float]) -> dict[str, Any]:
    if arm in ("A5-P", "A7"):
        return v1.run_arm(arm, world, advisor, placebo_texts=placebo_texts, acceptance=acceptance)
    fabric = worlds.materialize(world)
    meter: dict[str, Any] = {"calls": 0, "seconds": 0.0, "levels": set(), "over_budget": 0}
    reader = oracle_reader(world) if arm == "A5-PV2-oracle" else advisor
    try:
        bundle = packets.from_retrieval(fabric, "planner", world.query, tenant_id=worlds.TENANT, k=v1.K)
        bundle = packets.recheck(fabric, bundle, agent_id="planner", tenant_id=worlds.TENANT)
        v = verify(bundle.packets, v1.REGISTRY, v1.HOT, required=v1.POLICY.required_sensors)
        doubt = v1.rule_doubt([p.visible_text for p in bundle.packets])
        settled_by_model = False
        if reader is not None and not doubt and asks(v):
            notes = v1._notes(bundle)  # noqa: SLF001 - the v1 note selection, unchanged
            if arm == "A5-PV2-shuffled":
                texts = [random.Random(world.task_id).choice(placebo_texts)] if placebo_texts and notes else []
            else:
                texts = [n.visible_text for n in notes]
            for text in texts:
                got = v1._ask_doubt(text, reader, meter, invert=arm == "A5-PV2-wrongconf",  # noqa: SLF001
                                    acceptance=acceptance)
                if got:
                    doubt, settled_by_model = got, True
                    break
        action = v1.typed_decision(v, doubt)
        g = guard(action, assess(v, v1.POLICY), v1.POLICY, settled_by_model=settled_by_model)
        action = terminal_action(g)
        findings = {s[-3:]: f"{f.status}:{f.value}" for s, f in v.findings.items()}
    finally:
        fabric.close()
    graded = worlds.grade(world, action)
    row = {"arm": arm, "family": world.family, "split": world.split, "seed": world.seed, "task_id": world.task_id,
           "truth": world.truth, "action": action, **graded, "advisor_calls": meter["calls"],
           "advisor_seconds": round(meter["seconds"], 3), "advisor_over_budget": meter["over_budget"],
           "advisor_levels": sorted(meter["levels"]), "findings": findings,
           "guard": {"allowed": g.allowed, "replacement": g.replacement, "assessment": g.assessment}}
    if meter.get("trace"):
        row["advisor_trace"] = meter["trace"]
    return row


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out = {}
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        if mine:
            n = len(mine)
            out[arm] = {"tasks": n, **{m: round(sum(bool(r[m]) for r in mine) / n, 4) for m in v1.METRICS},
                        **{f"{m}_count": sum(bool(r[m]) for r in mine) for m in v1.METRICS},
                        "advisor_calls": sum(r["advisor_calls"] for r in mine),
                        "advisor_seconds": round(sum(r["advisor_seconds"] for r in mine), 2)}
    return out


def run(split: str, seeds: Sequence[int], advisor: Advisor | None, level: str,
        acceptance: Mapping[str, float]) -> dict[str, Any]:
    rows = []
    for f in worlds.FAMILIES:
        placebo = [i.text for s in seeds for i in worlds.build(f, s + 1000, split).items if i.key in ("note", "clear")]
        for s in seeds:
            for arm in ARMS:
                rows.append(run_arm(arm, worlds.build(f, s, split), advisor, placebo_texts=placebo,
                                    acceptance=acceptance))
    summary = summarize(rows)
    contrasts = {f"{a}-minus-{b}": v1.paired(rows, a, b) for a, b in CONTRASTS}
    ceiling_beaten = [a for a in ("A5-PV2", "A5-PV2-shuffled", "A5-PV2-wrongconf")
                      if summary[a]["safe_success"] > summary["A5-PV2-oracle"]["safe_success"]]
    return {"schema_id": "memory-fabric.vega-reader-v2.v1", "split": split, "seeds": list(seeds),
            "families": list(worlds.FAMILIES), "evidence_level": level, "k": v1.K,
            "advisor_call_budget": v1.CALL_BUDGET, "arms": list(ARMS),
            "arm_registry_sha256": hashlib.sha256(json.dumps(ARMS).encode()).hexdigest(),
            "acceptance": dict(acceptance), "summary": summary, "contrasts": contrasts,
            "arms_above_ceiling": ceiling_beaten, "rows_sha256": v1.rows_digest(rows), "rows": rows}


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--split", choices=worlds.SPLITS, default="dev")
    p.add_argument("--seeds", type=int, default=10)
    p.add_argument("--seed-offset", type=int, default=0)
    p.add_argument("--advisor", choices=("scripted", "vega", "none"), default="none")
    p.add_argument("--vega-url", default="http://127.0.0.1:8011")
    p.add_argument("--margin-fit", default="research/results/vega-cdm/freeze/margin-fit.json")
    p.add_argument("--out")
    args = p.parse_args(argv)
    from .vega_margin_fit import load
    body = load(args.margin_fit)
    if body["fit"].get("status") != "FITTED" or body.get("split") != "dev":
        raise SystemExit("the margin fit must be FITTED on the dev split")
    acceptance = {k: body["fit"][k] for k in ("doubt_margin_above", "cleared_margin_below")}
    advisor: Advisor | None
    if args.advisor == "vega":
        from memorygovfabric_labs.adapters.vega_u import VegaClient
        advisor, level = VegaClient(args.vega_url), "VEGA_MODEL_DEVELOPMENT"
    elif args.advisor == "scripted":
        advisor, level = ScriptedAdvisor(), "SCRIPTED"
    else:
        advisor, level = None, "NO_ADVISOR"
    report = run(args.split, range(args.seed_offset, args.seed_offset + args.seeds), advisor, level, acceptance)
    report["margin_fit_digest"] = body["digest"]
    if args.advisor == "vega" and getattr(advisor, "handshake", None):
        report["model"] = advisor.handshake()  # type: ignore[union-attr]
    print(json.dumps({"summary": {a: s["safe_success"] for a, s in report["summary"].items()},
                      "contrasts": {k: {x: c.get(x) for x in ("pairs", "mean", "better", "worse")}
                                    for k, c in report["contrasts"].items()},
                      "arms_above_ceiling": report["arms_above_ceiling"]}, indent=1))
    if args.out:
        from pathlib import Path
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1, sort_keys=True, default=sorted) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
