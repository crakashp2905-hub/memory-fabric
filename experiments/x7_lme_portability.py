"""X7 — X6b on real data: is a memory note written by one model usable by another?

Registration: docs/research/prereg/x7-lme-portability.md.

X6 and X6b found memory portable across family and size on DepotWorld, a
planted world. X7 repeats the design on LongMemEval: each model **writes** a
memory note from the evidence turns of a real conversation, without seeing the
question, and each model **reads** every note to answer that question. A 3 × 3
matrix plus an oracle column (the raw evidence turns) per reader, and the
estimand is X6's diagonal interaction D, computed by X6's own function.

    python -m experiments.x7_lme_portability --phase pilot
    python -m experiments.x7_lme_portability --phase run
    python -m experiments.x7_lme_portability --phase analyse
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import statistics as stats
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from typing import Any

from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L
from .x6_cross_model import diagonal_interaction, own_memory_bonus

OUT = pathlib.Path(__file__).resolve().parent.parent / "research" / "results" / "x7-lme-portability"
N = 60
SEEDS = 5
TAG = "x7-lme-v1"
ORACLE = "oracle"

WRITE = ("Below are excerpts from a conversation you had with a user.\n\n{excerpts}\n\n"
         "Write a memory note of at most three sentences recording the facts about "
         "the user in these excerpts that would be worth remembering for future "
         "conversations. Keep names, numbers and dates exact. Write only the note.")


def sample(data: Sequence[Mapping[str, Any]], pilot: bool) -> list[list[Mapping[str, Any]]]:
    pool = [x for x in data if not x["question_id"].endswith("_abs")]
    registered = L.folds(pool, N, SEEDS, TAG)
    if not pilot:
        return registered
    taken = {i["question_id"] for f in registered for i in f}
    spare = [i for f in L.folds(pool, 40, 1, TAG + "-pilot") for i in f
             if i["question_id"] not in taken]
    return [spare[:3]]


def evidence(instance: Mapping[str, Any]) -> str:
    return L.render([t for t in L.turns(instance) if t["gold"]][:10])


def run(out: pathlib.Path, pilot: bool) -> None:
    data = L.load_s()
    client = OllamaClient(timeout=1800)
    notes_path, rows_path = out / "notes.jsonl", out / "rows.jsonl"
    notes = {(n["qid"], n["writer"]): n["note"] for n in L.read_jsonl(notes_path)}
    done = {(r["qid"], r["reader"], r["writer"]) for r in L.read_jsonl(rows_path)}
    for fold, instances in enumerate(sample(data, pilot)):
        for instance in instances:
            qid = instance["question_id"]
            raw = evidence(instance)
            for writer in L.READERS:
                if (qid, writer) in notes:
                    continue
                before = len(client.calls)
                reply = client.chat(writer, [{"role": "user",
                                              "content": WRITE.format(excerpts=raw)}],
                                    temperature=0.0, num_predict=160)
                note = reply["message"]["content"].strip()
                notes[(qid, writer)] = note
                usage = client.usage(before)
                L.append_jsonl(notes_path, {
                    "qid": qid, "fold": fold, "writer": writer, "note": note,
                    "carries_answer": L.string_match(instance["answer"], note),
                    "seconds": round(usage["seconds"], 2), "calls": usage["calls"],
                    "prompt_tokens": usage["prompt_tokens"],
                    "completion_tokens": usage["completion_tokens"]})
            for reader in L.READERS:
                for writer in (*L.READERS, ORACLE):
                    if (qid, reader, writer) in done:
                        continue
                    shown = raw if writer == ORACLE else f"(memory note) {notes[(qid, writer)]}"
                    before = len(client.calls)
                    response = L.ask(client, reader, L.reader_prompt(instance, shown))
                    correct = L.judge(client, instance, response)
                    usage = client.usage(before)
                    L.append_jsonl(rows_path, {
                        "qid": qid, "fold": fold, "type": instance["question_type"],
                        "reader": reader, "writer": writer, "response": response,
                        "correct": correct,
                        "string_match": L.string_match(instance["answer"], response),
                        "calls": usage["calls"], "prompt_tokens": usage["prompt_tokens"],
                        "completion_tokens": usage["completion_tokens"],
                        "seconds": round(usage["seconds"], 2), "t": time.time()})
            print(f"{time.strftime('%H:%M:%S')} fold {fold} {qid}", flush=True)


def matrix(cells: Mapping[tuple[str, str, str], bool], units: Sequence[str]
           ) -> dict[tuple[str, str], float]:
    out = {}
    for reader in L.READERS:
        for writer in (*L.READERS, ORACLE):
            values = [cells[(q, reader, writer)] for q in units if (q, reader, writer) in cells]
            out[(reader, writer)] = sum(values) / len(values) if values else 0.0
    return out


def analyse(rows: Sequence[dict[str, Any]], notes: Sequence[dict[str, Any]],
            draws: int = 2000) -> dict[str, Any]:
    models = list(L.READERS)
    cells = {(r["qid"], r["reader"], r["writer"]): float(r["correct"]) for r in rows}
    units = sorted({q for q, _, _ in cells
                    if all((q, rd, w) in cells for rd in models for w in (*models, ORACLE))})
    point = matrix(cells, units)
    d = diagonal_interaction(point, models)
    rng = random.Random(7)
    boot = sorted(diagonal_interaction(
        matrix(cells, [units[rng.randrange(len(units))] for _ in units]), models)
        for _ in range(draws))
    lo, hi = boot[int(0.025 * draws)], boot[int(0.975 * draws)]
    # D is a rational number (sums of 0/1 cells over n units). Rounding to 9
    # places keeps float noise from deciding a bound that is exactly 0.05:
    # the registered margin is the closed interval [-0.05, +0.05].
    lo, hi, d = round(lo, 9), round(hi, 9), round(d, 9)
    if lo > 0.0 and d >= 0.05:
        verdict = "NOT PORTABLE"
    elif lo >= -0.05 and hi <= 0.05:
        verdict = "PORTABLE"
    else:
        verdict = "INCONCLUSIVE"
    grand = stats.mean(point[(r, w)] for r in models for w in models)
    reader_eff = {r: round(stats.mean(point[(r, w)] for w in models) - grand, 4) for r in models}
    writer_eff = {w: round(stats.mean(point[(r, w)] for r in models) - grand, 4) for w in models}
    carried = {w: [n["carries_answer"] for n in notes
                   if n["writer"] == w and n["carries_answer"] is not None] for w in models}
    return {
        "units": len(units),
        "matrix": {f"{r}<-{w}": round(v, 4) for (r, w), v in point.items()},
        "diagonal_interaction": {"point": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
                                 "own_memory_bonus": round(own_memory_bonus(d, len(models)), 4),
                                 "verdict": verdict},
        "reader_effect": reader_eff, "writer_effect": writer_eff,
        "note_carries_short_answer": {w: (round(sum(v) / len(v), 4) if v else None,
                                          len(v)) for w, v in carried.items()},
        "oracle_beaten": {f"{r}<-{w}": round(point[(r, w)], 4) for r in models for w in models
                          if point[(r, w)] > point[(r, ORACLE)]},
        "judge": {"checkable": sum(1 for r in rows if r["string_match"] is not None),
                  "agreement": round(stats.mean(float(r["string_match"] == r["correct"])
                                                for r in rows if r["string_match"] is not None), 4)
                  if any(r["string_match"] is not None for r in rows) else None},
        "cost": {"calls": sum(r["calls"] for r in rows) + sum(n["calls"] for n in notes),
                 "model_seconds": round(sum(r["seconds"] for r in rows)
                                        + sum(n["seconds"] for n in notes), 1)},
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--phase", required=True, choices=["pilot", "run", "analyse"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out)
    if args.phase == "pilot":
        run(out / "pilot", pilot=True)
    elif args.phase == "run":
        run(out, pilot=False)
    else:
        result = analyse(L.read_jsonl(out / "rows.jsonl"), L.read_jsonl(out / "notes.jsonl"))
        result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                          text=True).stdout.strip()
        (out / "analysis.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
