"""X8 — fact-preserving notes: does a dated claim list keep what a free-text note drops?

Registration: docs/research/prereg/x8-lme-claim-notes.md.

X7 found notes portable across models, at the margin, and found why they cost
accuracy: written without the question, about half of them drop the fact that
is later asked about, and the strongest reader loses 0.15 against the evidence.
X8 changes one thing, the note's form. Each model writes, from the same
evidence turns and under the same 160-token output cap:

- `free`: X7's note, at most three sentences (baseline);
- `claims`: one dated claim per line, values copied verbatim (under test).

Every model reads every note (3 × 3 per format) and the raw evidence. The
ceiling (amendment 1, registration §10) is, per reader and writer, the better of
the raw evidence and a note the same writer wrote knowing the question.
Fresh instances: none of X7's registered sample or pilot.

    python -m experiments.x8_lme_claim_notes --phase pilot
    python -m experiments.x8_lme_claim_notes --phase baselines   # free notes + ceiling arms
    python -m experiments.x8_lme_claim_notes --phase headroom
    python -m experiments.x8_lme_claim_notes --phase claims
    python -m experiments.x8_lme_claim_notes --phase analyse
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
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L
from . import lme_sample_cache as SC
from . import x7_lme_portability as X7
from .x6_cross_model import diagonal_interaction

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "research" / "results" / "x8-lme-claim-notes"
N = 60
SEEDS = 5
TAG = "x8-lme-v1"
ORACLE = "oracle"
QNOTE = "oracle_note"
CEIL = "ceiling"
FORMATS = ("free", "claims")
NUM_PREDICT = 160
H_MIN = 0.05
SHARE_MIN = 1 / 3

PROMPTS = {
    "free": X7.WRITE,
    "claims": ("Below are excerpts from a conversation you had with a user.\n\n{excerpts}\n\n"
               "Write a memory note as a list of facts about the user, one per line, in the "
               "form `DATE: fact`, using the date shown on the excerpt the fact comes from. "
               "Include every specific detail: names, numbers, amounts, places, items, times "
               "and dates. Copy each value exactly as written. Write only the list."),
    # Amendment 1 (registration §10): the ceiling's note. Same writer, same
    # evidence, same cap; the one difference is that it knows the question.
    QNOTE: ("Below are excerpts from a conversation you had with a user.\n\n{excerpts}\n\n"
            "Later the user will ask: \"{question}\"\n\n"
            "Write a memory note of at most three sentences recording the facts about "
            "the user in these excerpts that are needed to answer that question. Keep "
            "names, numbers and dates exact. Write only the note."),
}


def sample(data: Sequence[Mapping[str, Any]], pilot: bool) -> list[list[Mapping[str, Any]]]:
    """Non-abstention instances X7 never used, folded under X8's own tag."""
    x7 = {i["question_id"] for f in X7.sample(data, False) for i in f}
    x7 |= {i["question_id"] for f in X7.sample(data, True) for i in f}
    pool = [x for x in data if not x["question_id"].endswith("_abs")
            and x["question_id"] not in x7]
    registered = L.folds(pool, N, SEEDS, TAG)
    if not pilot:
        return registered
    taken = {i["question_id"] for f in registered for i in f}
    spare = [i for f in L.folds(pool, 40, 1, TAG + "-pilot") for i in f
             if i["question_id"] not in taken]
    return [spare[:3]]


def run(formats: Sequence[str], with_oracle: bool, out: pathlib.Path, pilot: bool) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # Only the sample is loaded (see lme_sample_cache): the parsed file stays
    # resident at ~2 GB and overran the container beside the model server.
    folds = SC.folds("x8_lme_claim_notes", pilot, sample)
    client = OllamaClient(timeout=1800)
    notes_path, rows_path = out / "notes.jsonl", out / "rows.jsonl"
    notes = {(n["qid"], n["format"], n["writer"]): n["note"] for n in L.read_jsonl(notes_path)}
    done = {(r["qid"], r["reader"], r["format"], r["writer"]) for r in L.read_jsonl(rows_path)}
    for fold, instances in enumerate(folds):
        for instance in instances:
            qid = instance["question_id"]
            raw = X7.evidence(instance)
            for fmt in formats:
                for writer in L.READERS:
                    if (qid, fmt, writer) in notes:
                        continue
                    before = len(client.calls)
                    reply = client.chat(writer, [{"role": "user",
                                                  "content": PROMPTS[fmt].format(
                                                      excerpts=raw,
                                                      question=instance["question"])}],
                                        temperature=0.0, num_predict=NUM_PREDICT)
                    note = reply["message"]["content"].strip()
                    notes[(qid, fmt, writer)] = note
                    usage = client.usage(before)
                    L.append_jsonl(notes_path, {
                        "qid": qid, "fold": fold, "format": fmt, "writer": writer, "note": note,
                        "chars": len(note),
                        "carries_answer": L.string_match(instance["answer"], note),
                        "seconds": round(usage["seconds"], 2), "calls": usage["calls"],
                        "prompt_tokens": usage["prompt_tokens"],
                        "completion_tokens": usage["completion_tokens"]})
            cells = [(fmt, w) for fmt in formats for w in L.READERS]
            if with_oracle:
                cells.append((ORACLE, ORACLE))
            for reader in L.READERS:
                for fmt, writer in cells:
                    if (qid, reader, fmt, writer) in done:
                        continue
                    shown = raw if fmt == ORACLE else f"(memory note) {notes[(qid, fmt, writer)]}"
                    before = len(client.calls)
                    response = L.ask(client, reader, L.reader_prompt(instance, shown))
                    correct = L.judge(client, instance, response)
                    usage = client.usage(before)
                    L.append_jsonl(rows_path, {
                        "qid": qid, "fold": fold, "type": instance["question_type"],
                        "reader": reader, "format": fmt, "writer": writer,
                        "response": response, "correct": correct,
                        "string_match": L.string_match(instance["answer"], response),
                        "calls": usage["calls"], "prompt_tokens": usage["prompt_tokens"],
                        "completion_tokens": usage["completion_tokens"],
                        "seconds": round(usage["seconds"], 2), "t": time.time()})
            print(f"{time.strftime('%H:%M:%S')} fold {fold} {qid} {'+'.join(formats)}", flush=True)


def with_ceiling(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add the ceiling's cells (registration §10): per (instance, reader, writer),
    correct if the reader answers from the raw evidence or from that writer's
    question-aware note. Synthesised rows cost nothing and carry no string match."""
    raw = {(r["qid"], r["reader"]): r["correct"] for r in rows if r["format"] == ORACLE}
    qn = {(r["qid"], r["reader"], r["writer"]): r["correct"] for r in rows if r["format"] == QNOTE}
    base = [r for r in rows if r["format"] != CEIL]
    extra = [{"qid": q, "reader": rd, "writer": w, "format": CEIL,
              "correct": bool(raw[(q, rd)] or c), "string_match": None,
              "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "seconds": 0.0}
             for (q, rd, w), c in qn.items() if (q, rd) in raw]
    return base + extra


def cells_above_ceiling(rows: Sequence[dict[str, Any]]) -> dict[str, int]:
    """8b at cell level: note cells correct where their own ceiling cell is not."""
    ceil = {(r["qid"], r["reader"], r["writer"]): r["correct"] for r in rows if r["format"] == CEIL}
    return {f: sum(1 for r in rows if r["format"] == f and r["correct"]
                   and ceil.get((r["qid"], r["reader"], r["writer"])) is False)
            for f in FORMATS}


def by_unit(rows: Sequence[dict[str, Any]], fmt: str) -> dict[str, list[float]]:
    """Per instance, the 0/1 cells of one format (9 for a note format, 3 for the oracle)."""
    out: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["format"] == fmt:
            out[r["qid"]].append(float(r["correct"]))
    return out


def paired(rows: Sequence[dict[str, Any]], a: str, b: str) -> tuple[float, float, float]:
    """Mean over instances of (mean cell of a − mean cell of b), bootstrap over instances."""
    ua, ub = by_unit(rows, a), by_unit(rows, b)
    units = sorted(set(ua) & set(ub))
    diffs = {q: [stats.mean(ua[q]) - stats.mean(ub[q])] for q in units}
    return L.paired_bootstrap(diffs)


def accuracy(rows: Sequence[dict[str, Any]], fmt: str) -> float:
    cells = [float(r["correct"]) for r in rows if r["format"] == fmt]
    return round(sum(cells) / len(cells), 4) if cells else float("nan")


def headroom(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    rows = with_ceiling(rows)
    c, b = accuracy(rows, CEIL), accuracy(rows, "free")
    d, lo, hi = paired(rows, CEIL, "free")
    return {"ceiling": c, "raw_evidence": accuracy(rows, ORACLE),
            "question_aware_note": accuracy(rows, QNOTE), "free": b, "H": round(c - b, 4),
            "H_ci95": [round(lo, 4), round(hi, 4)],
            "8c_free_maxes_metric": b >= c - 0.05,
            "proceed": (c - b) >= H_MIN and b < c - 0.05}


def portability(rows: Sequence[dict[str, Any]], fmt: str, draws: int = 2000) -> dict[str, Any]:
    models = list(L.READERS)
    cells = {(r["qid"], r["reader"], r["writer"]): float(r["correct"])
             for r in rows if r["format"] == fmt}
    units = sorted({q for q, _, _ in cells
                    if all((q, rd, w) in cells for rd in models for w in models)})

    def mat(us: Sequence[str]) -> dict[tuple[str, str], float]:
        return {(rd, w): stats.mean(cells[(q, rd, w)] for q in us) for rd in models for w in models}
    point = mat(units)
    d = diagonal_interaction(point, models)
    rng = random.Random(7)
    boot = sorted(diagonal_interaction(mat([units[rng.randrange(len(units))] for _ in units]),
                                       models) for _ in range(draws))
    lo, hi, d = round(boot[int(0.025 * draws)], 9), round(boot[int(0.975 * draws)], 9), round(d, 9)
    if lo > 0.0 and d >= 0.05:
        v = "NOT PORTABLE"
    elif lo >= -0.05 and hi <= 0.05:
        v = "PORTABLE"
    else:
        v = "INCONCLUSIVE"
    return {"D": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)], "verdict": v,
            "matrix": {f"{rd}<-{w}": round(x, 4) for (rd, w), x in point.items()}}


def analyse(rows: Sequence[dict[str, Any]], notes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    h = headroom(rows)
    rows = with_ceiling(rows)
    shown = (*FORMATS, ORACLE, QNOTE, CEIL)
    out: dict[str, Any] = {"headroom": h,
                           "accuracy": {f: accuracy(rows, f) for f in shown}}
    out["by_reader"] = {f: {rd: round(stats.mean(float(r["correct"]) for r in rows
                                                 if r["format"] == f and r["reader"] == rd), 4)
                            for rd in L.READERS}
                        for f in shown if any(r["format"] == f for r in rows)}
    if any(r["format"] == "claims" for r in rows):
        d, lo, hi = paired(rows, "claims", "free")
        share = d / h["H"] if h["H"] > 0 else None
        if not h["proceed"]:
            v = "ABANDONED (headroom)"
        elif lo > 0 and share is not None and share >= SHARE_MIN:
            v = "SUPERIOR"
        elif lo > 0:
            v = "BETTER, BELOW THE SHARE BAR"
        elif hi < 0:
            v = "INFERIOR"
        else:
            v = "INCONCLUSIVE"
        out["primary"] = {"claims_minus_free": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
                          "share_of_headroom": round(share, 4) if share is not None else None,
                          "verdict": v}
        out["ceiling_minus_claims"] = [round(x, 4) for x in paired(rows, CEIL, "claims")]
        out["portability"] = {f: portability(rows, f) for f in FORMATS}
    carried: dict[str, Any] = {}
    for f in (*FORMATS, QNOTE):
        for w in L.READERS:
            v = [n["carries_answer"] for n in notes
                 if n["format"] == f and n["writer"] == w and n["carries_answer"] is not None]
            carried[f"{f}/{w}"] = [round(sum(v) / len(v), 4) if v else None, len(v)]
    out["note_carries_short_answer"] = carried
    out["note_chars"] = {f: round(stats.mean(n["chars"] for n in notes if n["format"] == f), 1)
                         for f in FORMATS if any(n["format"] == f for n in notes)}
    out["oracle_beaten"] = {f"{f}:{rd}": out["by_reader"][f][rd]
                            for f in FORMATS if f in out["by_reader"] for rd in L.READERS
                            if out["by_reader"][f][rd] > out["by_reader"][CEIL][rd]}
    out["note_cells_above_their_ceiling_cell"] = cells_above_ceiling(rows)
    checked = [r for r in rows if r["string_match"] is not None]
    out["judge"] = {"checkable": len(checked),
                    "agreement": round(stats.mean(float(r["string_match"] == r["correct"])
                                                  for r in checked), 4) if checked else None}
    out["cost"] = {"calls": sum(r["calls"] for r in rows) + sum(n["calls"] for n in notes),
                   "prompt_tokens": sum(r["prompt_tokens"] for r in rows)
                   + sum(n["prompt_tokens"] for n in notes),
                   "completion_tokens": sum(r["completion_tokens"] for r in rows)
                   + sum(n["completion_tokens"] for n in notes),
                   "model_seconds": round(sum(r["seconds"] for r in rows)
                                          + sum(n["seconds"] for n in notes), 1)}
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--phase", required=True,
                        choices=["pilot", "baselines", "headroom", "claims", "analyse"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out)
    if args.phase == "pilot":
        run((*FORMATS, QNOTE), True, out / "pilot", pilot=True)
        rows = with_ceiling(L.read_jsonl(out / "pilot" / "rows.jsonl"))
        print(json.dumps({f: accuracy(rows, f) for f in (*FORMATS, ORACLE, QNOTE, CEIL)},
                         indent=2))
        return 0
    if args.phase == "baselines":
        run(("free", QNOTE), True, out, pilot=False)
        return 0
    if args.phase == "claims":
        h = headroom(L.read_jsonl(out / "rows.jsonl"))
        if not h["proceed"]:
            print(json.dumps(h, indent=2))
            print("headroom is below the registered bar; the registration abandons here")
            return 2
        run(("claims",), False, out, pilot=False)
        return 0
    rows = L.read_jsonl(out / "rows.jsonl")
    result = (headroom(rows) if args.phase == "headroom"
              else analyse(rows, L.read_jsonl(out / "notes.jsonl")))
    result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                      text=True, cwd=ROOT).stdout.strip()
    name = "headroom.json" if args.phase == "headroom" else "analysis.json"
    (out / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
