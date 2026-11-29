"""Vega v4: fresh, disjoint note wordings; the holdout is refused without a registration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from benchmarks import vega_reader_v4 as r4
from benchmarks import vega_worlds_v4 as w4

ROOT = Path(__file__).resolve().parents[1]


def test_no_wording_is_shared_between_v4_pools_or_with_v1() -> None:
    assert w4.leakage() == []


def test_v4_worlds_keep_the_v1_world_and_change_only_the_note() -> None:
    from benchmarks import vega_next_worlds as base

    for family in base.FAMILIES:
        w = w4.build(family, 600, "pilotA")
        b = base.build(family, 600, "pilot")
        assert (w.truth, w.correct) == (b.truth, b.correct)
        assert [i.key for i in w.items] == [i.key for i in b.items]
        assert all(i.text in w4.DOUBT["pilotA"] + w4.CLEARED["pilotA"]
                   for i in w.items if i.key in ("note", "clear"))


def test_holdout4_is_refused_without_a_registration(tmp_path: Path) -> None:
    if r4.HOLDOUT_REGISTRATION.is_file():
        pytest.skip("a holdout4 registration exists")
    with pytest.raises(SystemExit, match="registration"):
        r4.main(["run", "--fit", "research/results/vega-cdm/freeze/margin-fit-v4.json", "--split", "holdout4",
                 "--advisor", "none", "--out", str(tmp_path / "x.json")])


def test_dev_protocol_is_sealed_and_freezes_the_code() -> None:
    proto = json.loads((ROOT / "research/prereg/vega-v4-dev-protocol.json").read_text(encoding="utf-8"))
    body = {k: v for k, v in proto.items() if k != "digest"}
    assert proto["digest"] == hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert "benchmarks/vega_reader_v4.py" in proto["frozen"]
