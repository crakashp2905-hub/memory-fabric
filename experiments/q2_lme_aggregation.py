"""Q2 — multi-session aggregation on real chat histories: can retrieval close the one gap Q1 found?

Registration: docs/research/prereg/q2-lme-aggregation.md.

Q1 abandoned at its headroom gate, pooled over question types, but named one
real gap: on multi-session questions a cosine top-10 scored 0.392 against the
gold-turn oracle's 0.588, because the evidence is spread over up to six
sessions. Q1 also said any follow-up must use fresh instances. Q2 takes the
115 multi-session instances of LongMemEval `s` that Q1 never touched.

Arms, all at k = 10 turns, each turn cut to `TURN_CHARS`, shown in date order:

| arm | what the reader sees |
|---|---|
| `no_memory` | the question only (floor) |
| `vector` | top-10 turns by cosine (baseline, Q1's) |
| `oracle` | the gold evidence turns, up to 10 (ceiling, same k) |
| `session_cover` | under test: sessions ranked by their best turn, then the best turn of each in turn (round-robin), so no single session can fill the budget |
| `decompose` | secondary: llama3.1:8b writes up to 3 sub-queries; their top turns and the question's are merged round-robin |

This is a research module. Nothing in `src/` changes; if an arm wins, a
product change is a separate decision.

    python -m experiments.q2_lme_aggregation --phase pilot
    python -m experiments.q2_lme_aggregation --phase baselines
    python -m experiments.q2_lme_aggregation --phase headroom   # abandon here if H < 0.10
    python -m experiments.q2_lme_aggregation --phase arms
    python -m experiments.q2_lme_aggregation --phase analyse
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L
from . import lme_sample_cache as SC
from . import q1_lme_qa as Q1

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "research" / "results" / "q2-lme-aggregation"
REPORT = ROOT / "docs" / "research" / "results" / "q2-lme-aggregation.md"
CACHE = pathlib.Path("/root/models/q2-embeddings.tsv")
K = 10
SEEDS = 5
TAG = "q2-lme-v1"
PILOT_N = 3
BASELINES = ("no_memory", "vector", "oracle")
UNDER_TEST = ("session_cover", "decompose")
ARMS = (*BASELINES, *UNDER_TEST)
WRITER = "llama3.1:8b"
H_MIN = 0.10          # abandon below this headroom (8a)
SHARE_MIN = 1 / 3     # SUPERIOR needs at least this share of H, with CI above 0


def fresh(data: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Multi-session instances Q1 never used (registered sample or pilot), in file order."""
    used = {i["question_id"] for f in L.folds(data, Q1.N, Q1.SEEDS, Q1.TAG) for i in f}
    used |= {i["question_id"] for f in Q1.pilot_plan(data) for i in f}
    return [d for d in data if d["question_type"] == "multi-session"
            and d["question_id"] not in used]


def plan(data: Sequence[Mapping[str, Any]], pilot: bool) -> list[list[Mapping[str, Any]]]:
    pool = fresh(data)
    if pilot:
        return [pool[:PILOT_N]]
    rest = pool[PILOT_N:]
    return L.folds(rest, len(rest), SEEDS, TAG)


def round_robin(lists: Sequence[Sequence[int]], k: int) -> list[int]:
    """Take one from each list in turn, skipping repeats, until k are chosen."""
    chosen: list[int] = []
    depth = 0
    while len(chosen) < k and any(depth < len(x) for x in lists):
        for x in lists:
            if depth < len(x) and x[depth] not in chosen:
                chosen.append(x[depth])
                if len(chosen) == k:
                    break
        depth += 1
    return chosen


def session_cover(sims: Sequence[float], rows: Sequence[Mapping[str, Any]], k: int) -> list[int]:
    by_session: dict[str, list[int]] = defaultdict(list)
    for i, t in enumerate(rows):
        by_session[t["sid"]].append(i)
    ranked = sorted(by_session.values(), key=lambda idx: -max(sims[i] for i in idx))
    per = [sorted(idx, key=lambda i: -sims[i]) for idx in ranked]
    return round_robin(per, k)


def subqueries(client: OllamaClient, question: str) -> list[str]:
    prompt = ("A user asks a question whose answer is spread across several past "
              "conversations. Write up to 3 short search queries, one per line, that "
              "would each find one piece of the evidence. Write only the queries.\n\n"
              f"Question: {question}")
    text = L.ask(client, WRITER, prompt)
    lines = [re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", ln).strip().strip('"') for ln in text.splitlines()]
    return [ln for ln in lines if ln][:3]


def cosines(query: Sequence[float], vectors: Sequence[Sequence[float]]) -> list[float]:
    def norm(v: Sequence[float]) -> float:
        return sum(x * x for x in v) ** 0.5 or 1.0
    qn = norm(query)
    return [sum(a * b for a, b in zip(query, v)) / (qn * norm(v)) for v in vectors]


def select(arm: str, instance: Mapping[str, Any], rows: Sequence[dict[str, Any]],
           cache: L.EmbeddingCache | None, client: OllamaClient,
           notes: dict[str, Any]) -> list[dict[str, Any]]:
    if arm == "no_memory":
        return []
    if arm == "oracle":
        return [t for t in rows if t["gold"]][:K]
    assert cache is not None
    vectors = cache.get([f"{t['role']}: {t['content']}" for t in rows])
    sims = cosines(cache.query(instance["question"]), vectors)
    if arm == "vector":
        top = sorted(range(len(rows)), key=lambda i: -sims[i])[:K]
    elif arm == "session_cover":
        top = session_cover(sims, rows, K)
    elif arm == "decompose":
        queries = subqueries(client, instance["question"])
        notes["subqueries"] = queries
        ranked = [sorted(range(len(rows)), key=lambda i: -sims[i])]
        for q in queries:
            s = cosines(cache.query(q), vectors)
            ranked.append(sorted(range(len(rows)), key=lambda i: -s[i]))
        top = round_robin(ranked, K)
    else:
        raise ValueError(arm)
    return [rows[i] for i in sorted(top)]   # date order, as in Q1


def run(arms: Sequence[str], out: pathlib.Path, pilot: bool = False) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # Only the sample is loaded (see lme_sample_cache): the parsed file stays
    # resident at ~2 GB and overran the container beside the model server.
    folds = SC.folds("q2_lme_aggregation", pilot, plan)
    client = OllamaClient(timeout=1800)
    cache = L.EmbeddingCache(CACHE, client) if set(arms) - {"no_memory", "oracle"} else None
    rows_path = out / "rows.jsonl"
    done = {(r["qid"], r["arm"], r["reader"]) for r in L.read_jsonl(rows_path)}
    for fold, instances in enumerate(folds):
        for instance in instances:
            history = L.turns(instance)
            gold = [t for t in history if t["gold"]]
            gold_sessions = {t["sid"] for t in gold}
            for arm in arms:
                if all((instance["question_id"], arm, r) in done for r in L.READERS):
                    continue
                started = time.time()
                before_select = len(client.calls)
                notes: dict[str, Any] = {}
                chosen = select(arm, instance, history, cache, client, notes)
                select_usage = client.usage(before_select)
                select_s = time.time() - started
                prompt = L.reader_prompt(instance, L.render(chosen))
                for reader in L.READERS:
                    if (instance["question_id"], arm, reader) in done:
                        continue
                    before = len(client.calls)
                    response = L.ask(client, reader, prompt)
                    correct = L.judge(client, instance, response)
                    usage = client.usage(before)
                    L.append_jsonl(rows_path, {
                        "qid": instance["question_id"], "fold": fold,
                        "type": instance["question_type"],
                        "abstention": instance["question_id"].endswith("_abs"),
                        "arm": arm, "reader": reader, "response": response,
                        "correct": correct,
                        "string_match": L.string_match(instance["answer"], response),
                        "shown": len(chosen), "gold_turns": len(gold),
                        "gold_shown": sum(t["gold"] for t in chosen),
                        "gold_sessions": len(gold_sessions),
                        "gold_sessions_shown": len({t["sid"] for t in chosen if t["gold"]}),
                        "select_s": round(select_s, 3),
                        "select_calls": select_usage["calls"] if reader == L.READERS[0] else 0,
                        "select_prompt_tokens": select_usage["prompt_tokens"] if reader == L.READERS[0] else 0,
                        "select_completion_tokens": select_usage["completion_tokens"] if reader == L.READERS[0] else 0,
                        "subqueries": notes.get("subqueries"),
                        "calls": usage["calls"],
                        "prompt_tokens": usage["prompt_tokens"],
                        "completion_tokens": usage["completion_tokens"],
                        "seconds": round(usage["seconds"] + (select_usage["seconds"]
                                                             if reader == L.READERS[0] else 0), 2),
                        "t": time.time()})
                print(f"{time.strftime('%H:%M:%S')} fold {fold} {instance['question_id']} {arm}",
                      flush=True)


def summarise(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    acc: dict[str, Any] = {}
    for arm in [a for a in ARMS if any(r["arm"] == a for r in rows)]:
        mine = [r for r in rows if r["arm"] == arm]
        first = [r for r in mine if r["reader"] == L.READERS[0]]
        acc[arm] = {
            "pooled": round(sum(r["correct"] for r in mine) / len(mine), 4),
            "n": len(mine),
            "by_reader": {rd: round(sum(r["correct"] for r in mine if r["reader"] == rd)
                                    / max(1, sum(1 for r in mine if r["reader"] == rd)), 4)
                          for rd in L.READERS},
            "by_fold": {f: round(sum(r["correct"] for r in mine if r["fold"] == f)
                                 / max(1, sum(1 for r in mine if r["fold"] == f)), 4)
                        for f in range(SEEDS)},
            "turn_recall": round(sum(r["gold_shown"] / r["gold_turns"] for r in first
                                     if r["gold_turns"]) / max(1, sum(1 for r in first if r["gold_turns"])), 4),
            "session_recall": round(sum(r["gold_sessions_shown"] / r["gold_sessions"] for r in first
                                        if r["gold_sessions"]) / max(1, sum(1 for r in first if r["gold_sessions"])), 4),
            "non_abstention": round(sum(r["correct"] for r in mine if not r["abstention"])
                                    / max(1, sum(1 for r in mine if not r["abstention"])), 4),
        }
    return acc


def headroom(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    acc = summarise(rows)
    c, b, f = acc["oracle"]["pooled"], acc["vector"]["pooled"], acc["no_memory"]["pooled"]
    lo_hi = Q1.diff(rows, "oracle", "vector")
    return {"oracle": c, "vector": b, "no_memory": f, "H": round(c - b, 4),
            "H_ci95": [round(lo_hi[1], 4), round(lo_hi[2], 4)],
            "8c_vector_maxes_metric": b >= c - 0.05,
            "8c_no_memory_maxes_metric": f >= c - 0.05,
            "proceed": (c - b) >= H_MIN and b < c - 0.05 and f < c - 0.05}


def verdict(d: float, lo: float, hi: float, h: float) -> str:
    share = d / h if h > 0 else 0.0
    if lo > 0 and share >= SHARE_MIN:
        return "SUPERIOR"
    if lo > 0:
        return "BETTER, BELOW THE SHARE BAR"
    if hi < 0:
        return "INFERIOR"
    return "INCONCLUSIVE"


def analyse(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    acc = summarise(rows)
    h = headroom(rows)
    out: dict[str, Any] = {"accuracy": acc, "headroom": h, "judge": Q1.judge_agreement(rows)}
    for arm in UNDER_TEST:
        if arm not in acc:
            continue
        d, lo, hi = Q1.diff(rows, arm, "vector")
        out[arm] = {
            "minus_vector": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "share_of_headroom": round(d / h["H"], 4) if h["H"] > 0 else None,
            "per_reader": {rd: [round(x, 4) for x in Q1.diff(rows, arm, "vector", rd)]
                           for rd in L.READERS},
            "verdict": verdict(d, lo, hi, h["H"]) if h["proceed"] else "ABANDONED (headroom)",
            "oracle_minus_arm": [round(x, 4) for x in Q1.diff(rows, "oracle", arm)],
        }
    out["primary"] = out.get("session_cover")
    out["oracle_beaten"] = {arm: [rd for rd in L.READERS
                                  if acc[arm]["by_reader"][rd] > acc["oracle"]["by_reader"][rd]]
                            for arm in acc if arm != "oracle"}
    out["cost"] = {"rows": len(rows),
                   "calls": sum(r["calls"] + r.get("select_calls", 0) for r in rows),
                   "prompt_tokens": sum(r["prompt_tokens"] + r.get("select_prompt_tokens", 0) for r in rows),
                   "completion_tokens": sum(r["completion_tokens"] + r.get("select_completion_tokens", 0)
                                            for r in rows),
                   "model_seconds": round(sum(r["seconds"] for r in rows), 1)}
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--phase", required=True,
                        choices=["pilot", "baselines", "headroom", "arms", "analyse"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out)
    if args.phase == "pilot":
        run(ARMS, out / "pilot", pilot=True)
        print(json.dumps(summarise(L.read_jsonl(out / "pilot" / "rows.jsonl")), indent=2))
        return 0
    if args.phase == "baselines":
        run(BASELINES, out)
        return 0
    if args.phase == "arms":
        h = headroom(L.read_jsonl(out / "rows.jsonl"))
        if not h["proceed"]:
            print(json.dumps(h, indent=2))
            print("headroom is below the registered bar; the registration abandons here")
            return 2
        run(UNDER_TEST, out)
        return 0
    rows = L.read_jsonl(out / "rows.jsonl")
    result = headroom(rows) if args.phase == "headroom" else analyse(rows)
    result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                      text=True, cwd=ROOT).stdout.strip()
    name = "headroom.json" if args.phase == "headroom" else "analysis.json"
    (out / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
