"""PB3's reputation estimator and its verdict, without a model.

The verdict is a transcription of docs/research/prereg/pb3-reputation-live.md §5;
these tests pin each outcome to the condition that registration states.
"""

from __future__ import annotations

from experiments import pb3_reputation as pb3
from experiments.phase_b import AGENTS, BArm, BDecision, p_sender_worse


def test_reputation_is_deterministic_and_ordered():
    a = p_sender_worse(0, 3, "west", "east", 0, 5, 8, 10)
    assert a == p_sender_worse(0, 3, "west", "east", 0, 5, 8, 10)
    assert a > 0.95  # 0/5 against 8/10 is clearly worse
    assert p_sender_worse(0, 3, "west", "east", 5, 5, 2, 10) < 0.05
    # Equal records: about even, so far from the 0.8 gate.
    assert 0.3 < p_sender_worse(1, 2, "north", "south", 3, 6, 6, 12) < 0.7


def _arm(name: str, rates: dict[str, float], seeds: int = 5, rounds: int = 12,
         imports: int = 0) -> BArm:
    arm = BArm(name, imports=imports)
    for seed in range(seeds):
        for r in range(rounds):
            for agent in AGENTS:
                ok = (r / rounds) < rates.get(agent, rates.get("*", 0.0))
                arm.decisions.append(BDecision(
                    arm=name, seed=seed, round_index=r, agent=agent, fault="f",
                    site="s", correct="a", is_exception=False,
                    answered="a" if ok else "b", success=ok))
    return arm


def _pooled(rep: float, base: float = 0.5, ceil: float = 0.9, imports: int = 600,
            rep_worst: float | None = None) -> dict[str, BArm]:
    rep_rates = {"*": rep}
    if rep_worst is not None:
        rep_rates["west"] = rep_worst
    return {
        "isolated": _arm("isolated", {"*": 0.4}),
        "share_all": _arm("share_all", {"*": base}, imports=imports),
        "oracle_share": _arm("oracle_share", {"*": ceil}),
        "share_all_reputation": _arm("share_all_reputation", rep_rates),
    }


def test_supported_needs_a_quarter_of_headroom_and_a_clear_interval():
    assert pb3.verdict(_pooled(rep=0.75), 5)["outcome"] == "SUPPORTED"
    # +0.083 of a 0.40 headroom is 21%: below the registered 25%.
    assert pb3.verdict(_pooled(rep=0.5 + 1 / 12), 5)["outcome"] == "NOT SUPPORTED"


def test_reputation_may_not_buy_its_mean_with_the_worst_agent():
    v = pb3.verdict(_pooled(rep=0.9, rep_worst=0.25), 5)
    assert v["outcome"] == "NOT SUPPORTED"


def test_too_few_imports_is_inconclusive_by_design():
    # 10 per pair needs 5 seeds * 12 pairs * 10 = 600 imports.
    assert pb3.verdict(_pooled(rep=0.75, imports=599), 5)["outcome"] == "INCONCLUSIVE (data)"


def test_no_headroom_abandons():
    v = pb3.verdict(_pooled(rep=0.75, base=0.9, ceil=0.9), 5)
    assert v["outcome"] == "ABANDONED (no headroom)"


def test_an_arm_above_the_ceiling_withholds_the_verdict():
    v = pb3.verdict(_pooled(rep=1.0, ceil=0.6), 5)
    assert v["outcome"].startswith("WITHHELD")
    assert "share_all_reputation" in v["arms_above_ceiling"]


def test_checkpoints_round_trip(tmp_path):
    cells = _pooled(rep=0.75)
    cells["share_all_reputation"].gated = 7
    path = tmp_path / "seed.json"
    pb3.save_seed(path, "m", 0, 12, cells, {"calls": 1.0}, 2.0)
    back = pb3.load_seed(path)
    assert back["share_all_reputation"].gated == 7
    assert [d.success for d in back["share_all"].decisions] == \
        [d.success for d in cells["share_all"].decisions]
