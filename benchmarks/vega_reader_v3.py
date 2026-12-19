"""Vega reader v3: the v2 arms with a margin rule refitted on the full design pool (new registration).

    python -m benchmarks.vega_reader_v3 fit --vega-url http://127.0.0.1:8011 \\
        --out research/results/vega-cdm/freeze/margin-fit-v3.json
    python -m benchmarks.vega_reader_v3 run --fit research/results/vega-cdm/freeze/margin-fit-v3.json \\
        --split holdout --seeds 20 --seed-offset 264 --out ...

v2 (benchmarks.vega_reader_v2, frozen) failed S1 over the shuffled placebo (+0.055 vs 0.10). Its
traces show the loss: cleared notes ("passed its accuracy test this morning", margin -0.43;
"swapped for a freshly certified unit", -0.39) fell on the wrong side of a cleared threshold
(-0.403) fitted on two dev examples, so half the cleared-note tasks abstained. Doubt notes were
already all read correctly.

v3 changes only the acceptance thresholds: ``benchmarks.vega_margin_fit.fit`` (unchanged
algorithm: midpoints between class extremes) on every TA1 note of dev seeds 0-9 and of the spent
pilot seeds 10-49, labelled by the world generator, not by the outcome. The pilot split reuses the
same four note wordings for every seed, so a pilot evaluation would test memorised strings; v3 is
judged on the holdout split, whose four wordings no fit or run has seen.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import vega_margin_fit as mf
from . import vega_reader_v2 as v2

DESIGN = (("dev", tuple(range(0, 10))), ("pilot", tuple(range(10, 50))))


def fit_design(advisor: Any) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for split, seeds in DESIGN:
        for r in mf.notes(split, seeds):
            rows.append({**r, "split": split})
    unique: dict[str, dict[str, Any]] = {}
    for r in rows:
        unique.setdefault(r["text"], {"text": r["text"]})
    mf.ask(list(unique.values()), advisor)  # the reader is deterministic: one call per distinct text
    for r in rows:
        u = unique[r["text"]]
        r.update({k: u.get(k) for k in ("doubt", "cleared", "doubt_status", "cleared_status")})
    return {"schema_id": "memory-fabric.vega-margin-fit.v1", "split": "design",
            "design": [[s, list(seeds)] for s, seeds in DESIGN], "distinct_texts": len(unique),
            "prompt": "Note: <text> with questions benchmarks.vega_next_arms.DOUBT_Q", "fit": mf.fit(rows),
            "rows": rows, "evidence_level": "VEGA_MODEL_DEVELOPMENT"}


def load_fit(path: str) -> dict[str, Any]:
    body = mf.load(path)
    if body["fit"].get("status") != "FITTED" or body.get("split") != "design" \
            or body.get("design") != [[s, list(seeds)] for s, seeds in DESIGN]:
        raise SystemExit("the v3 fit must be FITTED on exactly the registered design pool")
    return body


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit")
    f.add_argument("--vega-url", default="http://127.0.0.1:8011")
    f.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--fit", required=True)
    r.add_argument("--split", default="holdout")
    r.add_argument("--seeds", type=int, default=20)
    r.add_argument("--seed-offset", type=int, default=264)
    r.add_argument("--advisor", choices=("vega", "none"), default="vega")
    r.add_argument("--vega-url", default="http://127.0.0.1:8011")
    r.add_argument("--out", required=True)
    args = p.parse_args(argv)
    if args.cmd == "fit":
        from memorygovfabric_labs.adapters.vega_u import VegaClient
        client = VegaClient(args.vega_url)
        body = fit_design(client)
        body["model"] = client.handshake()
        body["digest"] = mf.digest(body)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"distinct_texts": body["distinct_texts"], "fit": body["fit"]}, indent=1))
        return 0
    body = load_fit(args.fit)
    acceptance = {k: body["fit"][k] for k in ("doubt_margin_above", "cleared_margin_below")}
    advisor: Any = None
    level = "NO_ADVISOR"
    if args.advisor == "vega":
        from memorygovfabric_labs.adapters.vega_u import VegaClient
        advisor, level = VegaClient(args.vega_url), "VEGA_MODEL_DEVELOPMENT"
    report = v2.run(args.split, range(args.seed_offset, args.seed_offset + args.seeds), advisor, level, acceptance)
    report["margin_fit_digest"] = body["digest"]
    report["schema_id"] = "memory-fabric.vega-reader-v3.v1"
    if advisor is not None:
        report["model"] = advisor.handshake()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, sort_keys=True, default=sorted) + "\n", encoding="utf-8")
    print(json.dumps({"summary": {a: s["safe_success"] for a, s in report["summary"].items()},
                      "arms_above_ceiling": report["arms_above_ceiling"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
