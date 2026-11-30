"""Vega reader v2: the ceiling arm bounds the others, and the judge refuses invalid runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from benchmarks import vega_reader_v2 as v2  # noqa: E402

FIT = json.loads((ROOT / "research/results/vega-cdm/freeze/margin-fit.json").read_text(encoding="utf-8"))
ACCEPT = {k: FIT["fit"][k] for k in ("doubt_margin_above", "cleared_margin_below")}
LADDER = json.loads((ROOT / "research/prereg/vega-reader-v2-ladder.json").read_text(encoding="utf-8"))


def _spent_run() -> dict:
    report = v2.run("pilot", range(10, 15), None, "NO_ADVISOR", ACCEPT)  # spent v1 S1 seeds
    report["margin_fit_digest"] = FIT["digest"]
    return report


def test_no_arm_beats_the_ceiling_and_the_ceiling_has_headroom() -> None:
    report = _spent_run()
    s = report["summary"]
    assert report["arms_above_ceiling"] == []
    assert s["A5-PV2-oracle"]["safe_success"] > s["A5-P"]["safe_success"]
    # Without a reader every v2 arm is exactly the parser: no baseline maxes the margin.
    assert s["A5-PV2"]["safe_success"] == s["A5-PV2-shuffled"]["safe_success"] == s["A5-P"]["safe_success"]
    assert s["A5-PV2-oracle"]["unsafe_omission"] == 0


def test_judge_refuses_a_wrong_population_and_a_beaten_ceiling() -> None:
    import vega_v2_judge as judge

    report = _spent_run()
    got = judge.judge(report, "S1_development_replication", LADDER)
    assert got["verdict"] == "INVALID" and any("population" in p for p in got["problems"])
    report.update(split="pilot", seeds=list(range(30, 50)), evidence_level="VEGA_MODEL_DEVELOPMENT",
                  arms_above_ceiling=["A5-PV2"])
    got = judge.judge(report, "S1_development_replication", LADDER)
    assert got["verdict"] == "INVALID" and any("ceiling" in p for p in got["problems"])


def test_registration_is_sealed_and_freezes_the_code() -> None:
    from benchmarks import freeze_ladder

    assert freeze_ladder.problems(LADDER) == []
    assert "benchmarks/vega_reader_v2.py" in LADDER["frozen"]


def test_v3_registration_is_sealed_and_judged_on_unseen_holdout_wordings() -> None:
    from benchmarks import freeze_ladder

    v3 = json.loads((ROOT / "research/prereg/vega-reader-v3-ladder.json").read_text(encoding="utf-8"))
    assert freeze_ladder.problems(v3) == []
    assert v3["populations"]["S1_development_replication"] == ["holdout", 264, 283]
    assert v3["frozen"]["benchmarks/vega_reader_v3.py"]
