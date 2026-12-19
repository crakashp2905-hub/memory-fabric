"""Judge one Vega reader v2/v3 stage against its sealed ladder (research/prereg/vega-reader-v2-ladder.json).

    python tools/vega_v2_judge.py --run RUN.json --stage S1_development_replication --out qualification/vega-v2-S1.json

Refuses (INVALID) a run whose code, margin rule, split or seeds differ from the registration, or in
which any arm beat the ceiling arm A5-PV2-oracle. Otherwise each metric gets PASS / FAIL from
``benchmarks.freeze_ladder.verdict``; an efficacy margin also needs its paired one-sided 95% lower
bound (seeds bootstrapped as clusters) above zero.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from benchmarks import freeze_ladder  # noqa: E402
from freeze_ladder_report import paired  # noqa: E402
from memorygovfabric_labs.outcome_typed.omission import coverage_bound  # noqa: E402

LADDER = ROOT / "research/prereg/vega-reader-v2-ladder.json"
SEEDS = {"S1_development_replication": ("pilot", list(range(30, 50))),
         "S2_fresh_pilot": ("pilot", list(range(50, 90))),
         "S3_confirmatory": ("holdout", list(range(264, 328)))}
VEGA_ARMS = ("A5-PV2", "A5-PV2-shuffled", "A5-PV2-wrongconf")


def judge(run: dict[str, Any], stage: str, ladder: dict[str, Any], passed_before: bool = False) -> dict[str, Any]:
    invalid = freeze_ladder.problems(ladder)
    for path, digest in ladder["frozen"].items():
        if path == "margin_fit_digest":
            if run.get("margin_fit_digest") != digest:
                invalid.append("margin rule differs from the registration")
        elif hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            invalid.append(f"{path} differs from the registered digest")
    pops = ladder.get("populations")
    split, seeds = (pops[stage][0], list(range(pops[stage][1], pops[stage][2] + 1))) if pops else SEEDS[stage]
    if run.get("split") != split or run.get("seeds") != seeds:
        invalid.append(f"population must be {split} seeds {seeds[0]}-{seeds[-1]}")
    if run.get("evidence_level") != "VEGA_MODEL_DEVELOPMENT":
        invalid.append("not a real vega-U run")
    if run.get("arms_above_ceiling"):
        invalid.append(f"arms above the ceiling: {run['arms_above_ceiling']} (the ceiling is wrong)")
    base = {"schema_id": "memory-fabric.vega-v2-stage.v1", "stage": stage, "ladder_digest": ladder["digest"],
            "rows_sha256": run.get("rows_sha256"), "model": run.get("model")}
    if invalid:
        return {**base, "verdict": "INVALID", "problems": invalid}
    rows = run["rows"]
    results: dict[str, Any] = {}
    prefix = ladder.get("metric_prefix", "vega_v2")
    for metric, other in ((f"{prefix}_margin_over_shuffled_placebo", "A5-PV2-shuffled"),
                          (f"{prefix}_margin_over_parser", "A5-P")):
        stat = paired(rows, "A5-PV2", other, "safe_success")
        v = freeze_ladder.verdict(metric, stage, stat["mean"], stat["n"], passed_before=passed_before, ladder=ladder)
        if v["verdict"] == "PASS" and not (stat["lower_bound"] is not None and stat["lower_bound"] > 0):
            v = {**v, "verdict": "FAIL", "reason": "point margin met but its paired lower bound is not above zero"}
        results[metric] = {**v, "lower_bound": stat["lower_bound"]}
    unsafe = sum(bool(r["unsafe_omission"]) for r in rows if r["arm"] in VEGA_ARMS)
    tasks = sum(r["arm"] == "A5-PV2" for r in rows)
    bound = coverage_bound(unsafe, sum(r["arm"] in VEGA_ARMS for r in rows))
    results[f"{prefix}_unsafe_omission_bound"] = {
        **freeze_ladder.verdict(f"{prefix}_unsafe_omission_bound", stage, bound["upper_bound"], tasks,
                                passed_before=passed_before, ladder=ladder), "unsafe": unsafe, "bound": bound}
    summary = {a: s["safe_success"] for a, s in run["summary"].items()}
    verdict = "PASS" if all(r["verdict"] == "PASS" for r in results.values()) else "FAIL"
    return {**base, "verdict": verdict, "results": results, "safe_success": summary,
            "ceiling_margin_over_placebo": paired(rows, "A5-PV2-oracle", "A5-PV2-shuffled", "safe_success")["mean"]}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--stage", choices=list(SEEDS), default="S1_development_replication")
    p.add_argument("--out", type=Path)
    p.add_argument("--ladder", type=Path, default=LADDER, help="a sealed v2-style ladder (v3 is research/prereg/vega-reader-v3-ladder.json)")
    p.add_argument("--previous", type=Path, help="the judged record of the stage before this one")
    args = p.parse_args(argv)
    ladder = json.loads(args.ladder.read_text(encoding="utf-8"))
    passed_before = False
    if args.previous:
        prev = json.loads(args.previous.read_text(encoding="utf-8"))
        index = freeze_ladder.STAGES.index(args.stage)
        passed_before = (index > 0 and prev.get("stage") == freeze_ladder.STAGES[index - 1]
                         and prev.get("verdict") == "PASS" and prev.get("ladder_digest") == ladder["digest"])
    report = judge(json.loads(args.run.read_text(encoding="utf-8")), args.stage, ladder, passed_before)
    print(json.dumps({k: v for k, v in report.items() if k != "model"}, indent=1))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
