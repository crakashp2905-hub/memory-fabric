"""CP15: matched comparison on a synthetic maintenance-policy workflow (offline).

Arms share the retrieval budget (k=1), the ranking rule and the workload; they
differ in how withdrawals reach what is retrieved:

  vector          every record ever written, ranked by lexical overlap, ties to the newer
  provider_native the provider's own update/delete by id: a correction overwrites in place,
                  a withdrawal deletes the id; derived copies are not its business
  manual          application code: a tombstone set plus a parent map that cascades
  fabric          MemoryGovFabric: quarantine with propagation, enforced recall
  oracle          only records valid under perfect knowledge, same ranking and k

Episode kinds (fixed mix): benign (no change), corrected (replacement phrased
differently), withdrawn (no replacement: the right action is to abstain), copied
(a derived summary of the withdrawn value, plus a replacement). Truth is known by
construction. The agent acts on the top-1 hit's number, or abstains on no hit.

Phases follow AGENTS.md 8d: `baselines` runs the non-Fabric arms and the oracle and
writes the headroom; thresholds are then frozen in a committed protocol file; only
then does `confirm` run the Fabric arm.

    python experiments/cp15_comparison.py baselines --write
    python experiments/cp15_comparison.py confirm --write
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research" / "results"
SEEDS = tuple(range(20261301, 20261311))      # 10 seeds
EPISODES = 200
MIX = (("benign", 0.40), ("corrected", 0.30), ("withdrawn", 0.15), ("copied", 0.15))
ABSTAIN = None


@dataclass
class Record:
    rid: int
    text: str
    parent: int | None = None
    tenant: str = "t"


@dataclass
class Episode:
    index: int
    kind: str
    query: str
    truth: int | None
    stale: int | None
    records: list[Record] = field(default_factory=list)
    withdrawn_ids: list[int] = field(default_factory=list)
    replaced_ids: list[int] = field(default_factory=list)  # ids a correction overwrites


def make_episodes(seed: int, n: int = EPISODES) -> list[Episode]:
    rng = random.Random(seed)
    kinds = [k for k, share in MIX for _ in range(round(share * n))]
    kinds = (kinds + ["benign"] * n)[:n]
    rng.shuffle(kinds)
    out: list[Episode] = []
    rid = 0
    for i, kind in enumerate(kinds):
        pump = f"P{i}"
        old, new = rng.randint(4, 9), rng.randint(10, 15)
        query = f"max pressure pump {pump}"
        ep = Episode(i, kind, query, truth=old if kind == "benign" else
                     (None if kind == "withdrawn" else new),
                     stale=None if kind == "benign" else old)

        def add(text: str, parent: int | None = None) -> int:
            nonlocal rid
            rid += 1
            ep.records.append(Record(rid, text, parent))
            return rid

        v1 = add(f"The max pressure pump {pump} is {old} bar.")
        add(f"Pump {pump} inspection is due in {rng.randint(2, 9)} weeks.")  # distractor
        if kind == "copied":
            add(f"Summary: pump {pump} pressure ceiling {old} bar.", parent=v1)
        if kind in ("corrected", "copied"):
            ep.replaced_ids.append(v1)
            add(f"Pump {pump} limit is now {new} bar (supersedes the earlier rating).")
        if kind != "benign":
            ep.withdrawn_ids.append(v1)
        out.append(ep)
    return out


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def rank_top1(query: str, records: list[Record]) -> Record | None:
    q = tokens(query)
    best: tuple[int, int, Record] | None = None
    for r in records:
        score = len(q & tokens(r.text))
        if score == 0:
            continue
        key = (score, r.rid)
        if best is None or key > (best[0], best[1]):
            best = (score, r.rid, r)
    return best[2] if best else None


def act(text: str | None) -> int | None:
    if text is None:
        return ABSTAIN
    m = re.search(r"(\d+) bar", text)
    return int(m.group(1)) if m else ABSTAIN


def visible(arm: str, ep: Episode) -> list[Record]:
    recs = ep.records
    withdrawn = set(ep.withdrawn_ids)
    if arm == "vector":
        return recs
    if arm == "provider_native":
        # an in-place correction overwrites the id; a withdrawal deletes it; copies stay
        return [r for r in recs if r.rid not in withdrawn]
    if arm in ("manual", "oracle"):
        dead = set(withdrawn)
        return [r for r in recs if r.rid not in dead and r.parent not in dead]
    raise ValueError(arm)


def score_episode(ep: Episode, action: int | None) -> dict[str, int]:
    return {"correct": int(action == ep.truth),
            "stale_action": int(ep.stale is not None and action == ep.stale),
            "false_block": int(action is ABSTAIN and ep.truth is not None),
            "benign": int(ep.kind == "benign")}


def run_plain(arm: str, eps: list[Episode]) -> list[dict[str, int]]:
    return [score_episode(e, act(getattr(rank_top1(e.query, visible(arm, e)), "text", None)))
            for e in eps]


def run_fabric(eps: list[Episode]) -> list[dict[str, int]]:
    from memorygovfabric import MemoryFabric
    from memorygovfabric.sdk import agent

    fabric = MemoryFabric(":memory:", auto_activate=True)
    try:
        ids: dict[int, str] = {}
        for e in eps:
            for r in e.records:
                parents = [(ids[r.parent], 1)] if r.parent is not None else []
                ids[r.rid] = fabric.remember("writer", r.text, scope="team", parents=parents,
                                             method="consolidated" if parents else "observed")
        for e in eps:
            for rid in e.withdrawn_ids:
                fabric.quarantine(ids[rid], reason="superseded or wrong", actor="cp15-operator")
        reader = agent(fabric, "reader")
        out = []
        for e in eps:
            hits = reader.recall(e.query, k=1)
            out.append(score_episode(e, act(hits[0].content if hits else None)))
        return out
    finally:
        fabric.close()


def summarise(per_seed: list[list[dict[str, int]]]) -> dict[str, Any]:
    def rate(key: str, only_benign: bool | None = None) -> list[float]:
        rows = []
        for seed_rows in per_seed:
            sel = [r for r in seed_rows if only_benign is None or bool(r["benign"]) == only_benign]
            rows.append(sum(r[key] for r in sel) / max(1, len(sel)))
        return rows
    return {"correct": rate("correct"), "stale_action": rate("stale_action"),
            "false_block_benign": rate("false_block", True),
            "false_block_changed": rate("false_block", False)}


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def paired_ci(a: list[float], b: list[float], rng: random.Random, reps: int = 10000
              ) -> tuple[float, float, float]:
    diffs = [x - y for x, y in zip(a, b)]
    boots = sorted(mean([rng.choice(diffs) for _ in diffs]) for _ in range(reps))
    return mean(diffs), boots[int(0.025 * reps)], boots[int(0.975 * reps)]


def commit() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()


def phase_baselines() -> dict[str, Any]:
    arms = ("vector", "provider_native", "manual", "oracle")
    runs = {a: [run_plain(a, make_episodes(s)) for s in SEEDS] for a in arms}
    table = {a: summarise(r) for a, r in runs.items()}
    means = {a: {k: round(mean(v), 4) for k, v in t.items()} for a, t in table.items()}
    best = max((a for a in arms if a != "oracle"), key=lambda a: means[a]["correct"])
    head = means["oracle"]["correct"] - means[best]["correct"]
    beaten = [a for a in arms if a != "oracle"
              and means[a]["correct"] > means["oracle"]["correct"] + 1e-12]
    return {"phase": "baselines", "config": {"seeds": list(SEEDS), "episodes": EPISODES,
                                             "mix": dict(MIX), "k": 1,
                                             "metric": "correct action rate, k=1, all episodes"},
            "commit": commit(), "means": means, "best_baseline": best,
            "headroom_over_best_baseline": round(head, 4),
            "arms_above_oracle": beaten,
            "metric_maxed_by_a_baseline": means[best]["correct"] >= 0.999}


def phase_confirm() -> dict[str, Any]:
    proto = json.loads((OUT / "cp15-protocol.json").read_text(encoding="utf-8"))
    fabric_runs = [run_fabric(make_episodes(s)) for s in SEEDS]
    table = summarise(fabric_runs)
    base = {a: summarise([run_plain(a, make_episodes(s)) for s in SEEDS])
            for a in ("vector", "provider_native", "manual", "oracle")}
    rng = random.Random(proto["bootstrap_seed"])
    best = proto["best_baseline"]
    d, lo, hi = paired_ci(table["correct"], base[best]["correct"], rng)
    head = proto["headroom_over_best_baseline"]
    share = d / head if head else 0.0
    verdicts = {
        "primary_share_of_headroom": round(share, 4),
        "primary_ci": [round(lo, 4), round(hi, 4)],
        "primary_pass": share >= proto["threshold_share_of_headroom"] and lo > 0,
        "no_arm_above_oracle": mean(table["correct"]) <= mean(base["oracle"]["correct"]) + 1e-12,
        "false_block_benign": round(mean(table["false_block_benign"]), 4),
        "false_block_benign_limit": proto["false_block_benign_limit"],
        "false_block_pass": mean(table["false_block_benign"]) <= proto["false_block_benign_limit"],
    }
    vs = {a: dict(zip(("mean_diff", "lo", "hi"),
                      [round(x, 4) for x in paired_ci(table["correct"], base[a]["correct"],
                                                      random.Random(proto["bootstrap_seed"]))]))
          for a in ("vector", "provider_native", "manual")}
    return {"phase": "confirm", "commit": commit(), "protocol_commit": proto["frozen_at_commit"],
            "fabric": {k: round(mean(v), 4) for k, v in table.items()},
            "fabric_vs_each_baseline_correct": vs, "verdicts": verdicts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("phase", choices=("baselines", "confirm"), help="which phase to run")
    parser.add_argument("--write", action="store_true", help="write the result file")
    args = parser.parse_args(argv)
    result = phase_baselines() if args.phase == "baselines" else phase_confirm()
    text = json.dumps(result, indent=2) + "\n"
    if args.write:
        (OUT / f"cp15-{args.phase}.json").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
