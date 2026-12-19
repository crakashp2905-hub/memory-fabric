"""Run one registered holdout4 stage of Vega reader v4 (research/prereg/vega-reader-v4-ladder.json).

    python -m benchmarks.vega_reader_v4_holdout --stage S1_development_replication --out LOCAL.json

Refuses to run without the sealed registration, on any other code or margin rule, or on a stage
whose earlier stage has not passed. The raw rows hold the holdout4 wordings, so they are written
only to ``--out`` (keep it outside the repository); ``--record`` gets the judged verdict, counts
and row digest, with no row text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Sequence

from . import freeze_ladder
from . import vega_margin_fit as mf
from . import vega_reader_v4 as r4

ROOT = Path(__file__).resolve().parents[1]
LADDER = ROOT / "research/prereg/vega-reader-v4-ladder.json"


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--stage", choices=freeze_ladder.STAGES, required=True)
    p.add_argument("--vega-url", default="http://127.0.0.1:8011")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    # The privacy boundary (never write holdout rows into the repo) holds regardless of whether
    # the registration below is still intact, so it is checked first.
    if args.out.resolve().is_relative_to(ROOT):
        raise SystemExit("--out must be outside the repository: the rows contain holdout wordings")
    if not LADDER.is_file():
        raise SystemExit("no sealed v4 registration")
    ladder = json.loads(LADDER.read_text(encoding="utf-8"))
    if freeze_ladder.problems(ladder):
        raise SystemExit("; ".join(freeze_ladder.problems(ladder)))
    for path, digest in ladder["frozen"].items():
        if path != "margin_fit_digest" and hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            raise SystemExit(f"{path} differs from the registration")
    split, first, last = ladder["populations"][args.stage]
    body = mf.load(ROOT / ladder["fit"])
    if body["digest"] != ladder["frozen"]["margin_fit_digest"]:
        raise SystemExit("margin rule differs from the registration")
    from memorygovfabric_labs.adapters.vega_u import VegaClient
    advisor = VegaClient(args.vega_url)
    acceptance = {k: body["fit"][k] for k in ("doubt_margin_above", "cleared_margin_below")}
    report = r4.run(split, list(range(first, last + 1)), advisor, "VEGA_MODEL_DEVELOPMENT", acceptance)
    report["margin_fit_digest"] = body["digest"]
    report["model"] = advisor.handshake()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True, default=sorted) + "\n", encoding="utf-8")
    print(json.dumps({"summary": {a: s["safe_success"] for a, s in report["summary"].items()},
                      "arms_above_ceiling": report["arms_above_ceiling"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
