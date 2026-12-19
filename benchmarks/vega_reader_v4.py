"""Vega reader v4: the v2 arms on v4 worlds (fresh note wordings), margin rule fitted on dev4 only.

    python -m benchmarks.vega_reader_v4 fit --out research/results/vega-cdm/freeze/margin-fit-v4.json
    python -m benchmarks.vega_reader_v4 run --fit FIT --split pilotA --out RUN.json

The reader is unchanged from v2/v3 (vega-U, the v1 doubt/cleared questions, the margin rule); the
thresholds are refitted with the unchanged ``benchmarks.vega_margin_fit.fit`` on the notes of dev4
worlds in which the reader is asked (the v2 ask condition), the only population the rule is applied
to: a neutral "replaced with a new unit" note occurs only where the reader is never asked, and fitting
on it pushed the cleared threshold past three cleared wordings. On dev4, leaving one wording out at a
time misclassifies 2 of 20, both at the boundary.

Order of use (research/prereg/vega-v4-dev-protocol.json, sealed before either pilot ran): pilotA,
then pilotB, each judged by the protocol's rule; the holdout4 split is read only by a separate
registration written after both pilots passed. ``run`` refuses holdout4 without one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from memorygovfabric_labs.causal_replay.semantic import packets
from memorygovfabric_labs.causal_replay.semantic.verified_observations import verify

from . import vega_margin_fit as mf
from . import vega_next_arms as v1
from . import vega_next_worlds as base
from . import vega_reader_v2 as v2
from . import vega_worlds_v4 as w4

ROOT = Path(__file__).resolve().parents[1]
HOLDOUT_REGISTRATION = ROOT / "research/prereg/vega-reader-v4-ladder.json"


def notes(split: str, seeds: Sequence[int]) -> list[dict[str, Any]]:
    out = []
    for family in base.FAMILIES:
        for seed in seeds:
            world = w4.build(family, seed, split)
            fabric = base.materialize(world)
            try:
                bundle = packets.from_retrieval(fabric, "planner", world.query, tenant_id=base.TENANT, k=v1.K)
                bundle = packets.recheck(fabric, bundle, agent_id="planner", tenant_id=base.TENANT)
            finally:
                fabric.close()
            v = verify(bundle.packets, v1.REGISTRY, v1.HOT, required=v1.POLICY.required_sensors)
            if not v2.asks(v) or v1.rule_doubt([p.visible_text for p in bundle.packets]):
                continue  # the rule is applied only where the reader is asked: fit on that population
            keys = {i.text: i.key for i in world.items}
            for p in v1._notes(bundle):  # noqa: SLF001 - the v1 note selection, unchanged
                key = keys.get(p.visible_text, "other")
                out.append({"family": family, "seed": seed, "text": p.visible_text,
                            "label": "doubt" if key == "note" else "cleared" if key == "clear" else "other"})
    return out


def fit_dev4(advisor: Any) -> dict[str, Any]:
    rows = notes("dev4", list(w4.SEEDS["dev4"]))
    unique = {r["text"]: {"text": r["text"]} for r in rows}
    mf.ask(list(unique.values()), advisor)
    for r in rows:
        r.update({k: unique[r["text"]].get(k) for k in ("doubt", "cleared", "doubt_status", "cleared_status")})
    return {"schema_id": "memory-fabric.vega-margin-fit.v1", "split": "dev4", "seeds": list(w4.SEEDS["dev4"]),
            "distinct_texts": len(unique), "fit": mf.fit(rows), "rows": rows,
            "prompt": "Note: <text> with questions benchmarks.vega_next_arms.DOUBT_Q",
            "evidence_level": "VEGA_MODEL_DEVELOPMENT"}


def run(split: str, seeds: Sequence[int], advisor: Any, level: str, acceptance: dict[str, float]) -> dict[str, Any]:
    rows = []
    for f in base.FAMILIES:
        placebo = [i.text for s in seeds for i in w4.build(f, s + 1000, split).items if i.key in ("note", "clear")]
        for s in seeds:
            for arm in v2.ARMS:
                rows.append(v2.run_arm(arm, w4.build(f, s, split), advisor, placebo_texts=placebo,
                                       acceptance=acceptance))
    summary = v2.summarize(rows)
    ceiling_beaten = [a for a in ("A5-PV2", "A5-PV2-shuffled", "A5-PV2-wrongconf")
                      if summary[a]["safe_success"] > summary["A5-PV2-oracle"]["safe_success"]]
    return {"schema_id": "memory-fabric.vega-reader-v4.v1", "split": split, "seeds": list(seeds),
            "families": list(base.FAMILIES), "evidence_level": level, "k": v1.K,
            "advisor_call_budget": v1.CALL_BUDGET, "arms": list(v2.ARMS),
            "arm_registry_sha256": hashlib.sha256(json.dumps(v2.ARMS).encode()).hexdigest(),
            "acceptance": dict(acceptance), "summary": summary,
            "contrasts": {f"{a}-minus-{b}": v1.paired(rows, a, b) for a, b in v2.CONTRASTS},
            "arms_above_ceiling": ceiling_beaten, "rows_sha256": v1.rows_digest(rows), "rows": rows}


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit")
    f.add_argument("--vega-url", default="http://127.0.0.1:8011")
    f.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--fit", required=True)
    r.add_argument("--split", choices=w4.SPLITS, required=True)
    r.add_argument("--advisor", choices=("vega", "none"), default="vega")
    r.add_argument("--vega-url", default="http://127.0.0.1:8011")
    r.add_argument("--out", required=True)
    args = p.parse_args(argv)
    from memorygovfabric_labs.adapters.vega_u import VegaClient
    if args.cmd == "fit":
        client = VegaClient(args.vega_url)
        body = fit_dev4(client)
        body["model"] = client.handshake()
        body["digest"] = mf.digest(body)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"distinct_texts": body["distinct_texts"], "fit": body["fit"]}, indent=1))
        return 0
    if args.split == "holdout4" and not HOLDOUT_REGISTRATION.is_file():
        raise SystemExit("holdout4 is read only under a sealed registration written after both pilots passed")
    body = mf.load(args.fit)
    if body["fit"].get("status") != "FITTED" or body.get("split") != "dev4":
        raise SystemExit("the v4 fit must be FITTED on dev4")
    acceptance = {k: body["fit"][k] for k in ("doubt_margin_above", "cleared_margin_below")}
    advisor: Any = VegaClient(args.vega_url) if args.advisor == "vega" else None
    level = "VEGA_MODEL_DEVELOPMENT" if advisor is not None else "NO_ADVISOR"
    report = run(args.split, list(w4.SEEDS[args.split]), advisor, level, acceptance)
    report["margin_fit_digest"] = body["digest"]
    if advisor is not None:
        report["model"] = advisor.handshake()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=1, sort_keys=True, default=sorted) + "\n", encoding="utf-8")
    print(json.dumps({"summary": {a: s["safe_success"] for a, s in report["summary"].items()},
                      "contrasts": {k: c["mean"] for k, c in report["contrasts"].items()},
                      "arms_above_ceiling": report["arms_above_ceiling"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
