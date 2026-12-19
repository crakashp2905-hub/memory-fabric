"""U1 — H4c on real data: when a user's fact changed, does keeping both versions with dates help?

Registration: docs/research/prereg/u1-lme-knowledge-updates.md.

H4c tested, on a planted world, whether preserving a dissenting memory beats
collapsing to the majority. LongMemEval's knowledge-update questions are the
same shape on real data. The user stated a fact on one date and a different
value on a later date, and the authors marked both turns as evidence. Each arm
hands the reader a different treatment of those two (or three) turns:

| arm | the reader sees | role |
|---|---|---|
| `no_memory` | the question only | floor |
| `collapse` | the earliest version only (a store that keeps the incumbent and drops the later, contradicting write) | baseline B, H4c's `collapse` |
| `undated` | every version, shuffled, with no dates (a pooled store with no validity time) | H4c's `keep_unmarked` |
| `preserve` | every version, in date order, with session dates (the fabric's `valid_from`) | under test, H4c's `preserve` |
| `latest` | the latest version only (last-write-wins, which is correct on this data) | ceiling C |

Every turn is cut to 1,000 characters and graded by LongMemEval's own judge
prompt for knowledge updates.

    python -m experiments.u1_lme_updates --phase pilot
    python -m experiments.u1_lme_updates --phase run
    python -m experiments.u1_lme_updates --phase analyse
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L

OUT = pathlib.Path(__file__).resolve().parent.parent / "research" / "results" / "u1-lme-knowledge-updates"
SEEDS = 5
TAG = "u1-lme-v1"
ARMS = ("no_memory", "collapse", "undated", "preserve", "latest")


def eligible(data: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Knowledge-update instances with at least two evidence turns (a visible update)."""
    return [x for x in data if x["question_type"] == "knowledge-update"
            and not x["question_id"].endswith("_abs")
            and sum(t["gold"] for t in L.turns(x)) >= 2]


def plan(data: Sequence[Mapping[str, Any]], pilot: bool) -> list[list[Mapping[str, Any]]]:
    pool = eligible(data)
    if pilot:
        # Three instances, which are then excluded from the registered folds.
        return [pool[:3]]
    rest = pool[3:]
    return L.folds(rest, len(rest), SEEDS, TAG)


def excerpts(arm: str, instance: Mapping[str, Any]) -> str:
    gold = sorted((t for t in L.turns(instance) if t["gold"]), key=lambda t: t["order"])
    if arm == "no_memory":
        return ""
    if arm == "collapse":
        return L.render(gold[:1])
    if arm == "latest":
        return L.render(gold[-1:])
    if arm == "preserve":
        return L.render(gold)
    if arm == "undated":
        shuffled = list(gold)
        random.Random(f"{TAG}:{instance['question_id']}").shuffle(shuffled)
        # render() sorts by order, so render by hand to keep the shuffle.
        return "\n\n".join(f"{t['role']}: {t['content'][:L.TURN_CHARS]}" for t in shuffled)
    raise ValueError(arm)


def run(out: pathlib.Path, pilot: bool) -> None:
    data = L.load_s()
    client = OllamaClient(timeout=1800)
    rows_path = out / "rows.jsonl"
    done = {(r["qid"], r["arm"], r["reader"]) for r in L.read_jsonl(rows_path)}
    for fold, instances in enumerate(plan(data, pilot)):
        for instance in instances:
            for arm in ARMS:
                prompt = L.reader_prompt(instance, excerpts(arm, instance))
                for reader in L.READERS:
                    if (instance["question_id"], arm, reader) in done:
                        continue
                    before = len(client.calls)
                    response = L.ask(client, reader, prompt)
                    correct = L.judge(client, instance, response)
                    usage = client.usage(before)
                    L.append_jsonl(rows_path, {
                        "qid": instance["question_id"], "fold": fold, "arm": arm,
                        "reader": reader, "response": response, "correct": correct,
                        "string_match": L.string_match(instance["answer"], response),
                        "abstention": False, "calls": usage["calls"],
                        "prompt_tokens": usage["prompt_tokens"],
                        "completion_tokens": usage["completion_tokens"],
                        "seconds": round(usage["seconds"], 2), "t": time.time()})
            print(f"{time.strftime('%H:%M:%S')} fold {fold} {instance['question_id']}", flush=True)


def diff(rows: Sequence[dict[str, Any]], a: str, b: str,
         reader: str | None = None) -> list[float]:
    cell = {(r["qid"], r["arm"], r["reader"]): r["correct"] for r in rows}
    clusters: dict[str, list[float]] = defaultdict(list)
    for (qid, arm, rd), ok in cell.items():
        if arm == a and (reader is None or rd == reader) and (qid, b, rd) in cell:
            clusters[qid].append(float(ok) - float(cell[(qid, b, rd)]))
    return [round(x, 4) for x in L.paired_bootstrap(clusters)]


def analyse(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    def acc(arm: str, reader: str | None = None) -> float:
        mine = [r for r in rows if r["arm"] == arm and (reader is None or r["reader"] == reader)]
        return round(sum(r["correct"] for r in mine) / len(mine), 4)

    table = {arm: {"pooled": acc(arm), **{rd: acc(arm, rd) for rd in L.READERS},
                   "n": sum(1 for r in rows if r["arm"] == arm)} for arm in ARMS}
    b, c = table["collapse"]["pooled"], table["latest"]["pooled"]
    h = round(c - b, 4)
    primary = diff(rows, "preserve", "collapse")
    per_reader = {rd: diff(rows, "preserve", "collapse", rd) for rd in L.READERS}
    better = sum(1 for v in per_reader.values() if v[0] > 0)
    degenerate = h <= 0.05
    eight_c = {arm: table[arm]["pooled"] >= c - 0.05 for arm in ("no_memory", "undated")}
    if degenerate:
        verdict = "ABANDONED (degenerate headroom)"
    elif primary[0] >= 0.5 * h and primary[1] > 0 and better >= 2:
        verdict = "SUPPORTED"
    elif primary[2] < 0.5 * h:
        verdict = "NOT SUPPORTED"
    else:
        verdict = "INCONCLUSIVE"
    nonInferior = diff(rows, "preserve", "latest")
    above = {arm: [rd for rd in L.READERS if table[arm][rd] > table["latest"][rd]]
             for arm in ARMS if arm != "latest"}
    checked = [r for r in rows if r["string_match"] is not None]
    return {
        "accuracy": table, "H": h,
        "primary": {"preserve_minus_collapse": primary,
                    "share_of_headroom": round(primary[0] / h, 4) if h > 0 else None,
                    "per_reader": per_reader, "readers_better": better,
                    "verdict": verdict},
        "secondary": {
            "preserve_minus_undated": diff(rows, "preserve", "undated"),
            "preserve_minus_undated_per_reader": {rd: diff(rows, "preserve", "undated", rd)
                                                  for rd in L.READERS},
            "preserve_minus_latest": nonInferior,
            "preserve_non_inferior_to_latest": nonInferior[1] > -0.05,
            "collapse_minus_no_memory": diff(rows, "collapse", "no_memory"),
            "preserve_minus_no_memory": diff(rows, "preserve", "no_memory"),
        },
        "checks": {"8c_arm_within_0.05_of_ceiling": eight_c,
                   "8b_arm_above_ceiling": {k: v for k, v in above.items() if v}},
        "judge": {"checkable": len(checked),
                  "agreement": round(sum(r["string_match"] == r["correct"] for r in checked)
                                     / len(checked), 4) if checked else None},
        "instances": len({r["qid"] for r in rows}),
        "cost": {"calls": sum(r["calls"] for r in rows),
                 "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
                 "completion_tokens": sum(r["completion_tokens"] for r in rows),
                 "model_seconds": round(sum(r["seconds"] for r in rows), 1)},
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--phase", required=True, choices=["pilot", "run", "analyse"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out)
    if args.phase == "pilot":
        run(out / "pilot", pilot=True)
        print(json.dumps(analyse(L.read_jsonl(out / "pilot" / "rows.jsonl"))["accuracy"], indent=2))
    elif args.phase == "run":
        run(out, pilot=False)
    else:
        result = analyse(L.read_jsonl(out / "rows.jsonl"))
        result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                          text=True).stdout.strip()
        (out / "analysis.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
