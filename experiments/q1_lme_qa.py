"""Q1 — end-to-end answers on real chat histories: MemoryGovFabric against a vector store.

Registration: docs/research/prereg/q1-lme-end-to-end.md. Every number LongMemEval
has produced in this project so far is retrieval recall, and every one of
those results says it is not comparable with answer accuracy. This harness
measures answer accuracy: three local readers answer LongMemEval `s` questions
from what each memory arm hands them, and LongMemEval's own judge prompt grades
the answers.

Arms, all at k = 10 turns, each turn cut to `TURN_CHARS`, shown in date order:

| arm | what the reader sees |
|---|---|
| `no_memory` | the question only (floor) |
| `vector` | top-10 turns by cosine similarity of real `nomic-embed-text` embeddings (baseline) |
| `fabric` | `MemoryFabric.retrieve` at its shipped defaults, `as_of` the question date (under test) |
| `oracle` | the turns LongMemEval's authors marked as evidence, up to 10 (ceiling) |

Phases, in this order (AGENTS.md 8d: baselines before the model under test):

    python -m experiments.q1_lme_qa --phase baselines   # no_memory, vector, oracle
    python -m experiments.q1_lme_qa --phase headroom    # stop here if degenerate
    python -m experiments.q1_lme_qa --phase fabric
    python -m experiments.q1_lme_qa --phase analyse

Every answer is appended to `rows.jsonl` as it is graded, so a restart resumes.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L
from .longmemeval_bench import parse_date

OUT = pathlib.Path(__file__).resolve().parent.parent / "research" / "results" / "q1-lme-end-to-end"
CACHE = pathlib.Path("/root/models/q1-embeddings.tsv")
K = 10
N = 100
SEEDS = 5
TAG = "q1-lme-v1"
BASELINES = ("no_memory", "vector", "oracle")
ARMS = (*BASELINES, "fabric")


def select(arm: str, instance: Mapping[str, Any], rows: Sequence[dict[str, Any]],
           cache: L.EmbeddingCache | None) -> list[dict[str, Any]]:
    if arm == "no_memory":
        return []
    if arm == "oracle":
        return [t for t in rows if t["gold"]][:K]
    if arm == "vector":
        assert cache is not None
        vectors = cache.get([f"{t['role']}: {t['content']}" for t in rows])
        top = L.cosine_top(cache.query(instance["question"]), vectors, K)
        return [rows[i] for i in top]
    if arm == "fabric":
        from memorygovfabric import MemoryFabric

        fabric = MemoryFabric(":memory:", auto_activate=True, encrypt_content=False,
                              recognise_copies=False)
        try:
            ids: dict[str, dict[str, Any]] = {}
            for t in rows:
                mid = fabric.remember(agent_id="lme", content=f"{t['role']}: {t['content']}",
                                      valid_from=parse_date(t["date"]), scope="team")
                ids[mid] = t
            got = fabric.retrieve(agent_id="lme", query=instance["question"], k=K,
                                  as_of=parse_date(instance["question_date"]))
            return [ids[m.id] for m in got.exposed if m.id in ids]
        finally:
            fabric.close()
    raise ValueError(arm)


def pilot_plan(data: Sequence[Mapping[str, Any]], n: int = 3) -> list[list[Mapping[str, Any]]]:
    """`n` instances that are not in the registered sample, for a wiring check."""
    registered = {i["question_id"] for f in L.folds(data, N, SEEDS, TAG) for i in f}
    spare = [i for f in L.folds(data, 60, 1, TAG + "-pilot") for i in f
             if i["question_id"] not in registered]
    return [spare[:n]]


def run(arms: Sequence[str], out: pathlib.Path, pilot: bool = False) -> None:
    data = L.load_s()
    plan = pilot_plan(data) if pilot else L.folds(data, N, SEEDS, TAG)
    client = OllamaClient(timeout=1800)
    cache = L.EmbeddingCache(CACHE, client) if "vector" in arms else None
    rows_path = out / "rows.jsonl"
    done = {(r["qid"], r["arm"], r["reader"]) for r in L.read_jsonl(rows_path)}
    for fold, instances in enumerate(plan):
        for instance in instances:
            history = L.turns(instance)
            gold = sum(t["gold"] for t in history)
            for arm in arms:
                if all((instance["question_id"], arm, r) in done for r in L.READERS):
                    continue
                started = time.time()
                chosen = select(arm, instance, history, cache)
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
                        "shown": len(chosen), "gold_turns": gold,
                        "gold_shown": sum(t["gold"] for t in chosen),
                        "select_s": round(select_s, 3), "calls": usage["calls"],
                        "prompt_tokens": usage["prompt_tokens"],
                        "completion_tokens": usage["completion_tokens"],
                        "seconds": round(usage["seconds"], 2), "t": time.time()})
                print(f"{time.strftime('%H:%M:%S')} fold {fold} {instance['question_id']} {arm}",
                      flush=True)


def summarise(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    by: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[(r["arm"], r["reader"])].append(r)
    arms = sorted({r["arm"] for r in rows}, key=ARMS.index)
    acc: dict[str, Any] = {}
    for arm in arms:
        mine = [r for r in rows if r["arm"] == arm]
        recall = [r["gold_shown"] / r["gold_turns"] for r in mine
                  if r["reader"] == L.READERS[0] and r["gold_turns"]]
        acc[arm] = {
            "pooled": round(sum(r["correct"] for r in mine) / len(mine), 4),
            "n": len(mine),
            "by_reader": {rd: round(sum(r["correct"] for r in by[(arm, rd)]) / len(by[(arm, rd)]), 4)
                          for rd in L.READERS if by[(arm, rd)]},
            "turn_recall": round(sum(recall) / len(recall), 4) if recall else None,
            "by_fold": {f: round(sum(r["correct"] for r in mine if r["fold"] == f)
                                 / max(1, sum(1 for r in mine if r["fold"] == f)), 4)
                        for f in range(SEEDS)},
            "by_type": {t: round(sum(r["correct"] for r in mine if r["type"] == t)
                                 / sum(1 for r in mine if r["type"] == t), 4)
                        for t in sorted({r["type"] for r in mine})},
        }
    return acc


def diff(rows: Sequence[dict[str, Any]], a: str, b: str,
         reader: str | None = None) -> tuple[float, float, float]:
    cell = {(r["qid"], r["arm"], r["reader"]): r["correct"] for r in rows}
    clusters: dict[str, list[float]] = defaultdict(list)
    for (qid, arm, rd), ok in cell.items():
        if arm != a or (reader and rd != reader) or (qid, b, rd) not in cell:
            continue
        clusters[qid].append(float(ok) - float(cell[(qid, b, rd)]))
    return L.paired_bootstrap(clusters)


def headroom(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    acc = summarise(rows)
    c, b, f = acc["oracle"]["pooled"], acc["vector"]["pooled"], acc["no_memory"]["pooled"]
    h = c - b
    return {
        "oracle": c, "vector": b, "no_memory": f, "H": round(h, 4),
        "degenerate_headroom": h < 0.05,
        "8c_vector_maxes_metric": b >= c - 0.05,
        "8c_no_memory_maxes_metric": f >= c - 0.05,
        "proceed": h >= 0.05 and b < c - 0.05 and f < c - 0.05,
    }


def judge_agreement(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    checked = [r for r in rows if r["string_match"] is not None and not r["abstention"]]
    agree = sum(r["string_match"] == r["correct"] for r in checked)
    return {"checkable": len(checked),
            "agreement": round(agree / len(checked), 4) if checked else None,
            "judge_yes_string_no": sum(r["correct"] and not r["string_match"] for r in checked),
            "judge_no_string_yes": sum(r["string_match"] and not r["correct"] for r in checked)}


def analyse(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    acc = summarise(rows)
    h = headroom(rows)
    out: dict[str, Any] = {"accuracy": acc, "headroom": h, "judge": judge_agreement(rows)}
    if "fabric" in acc:
        d, lo, hi = diff(rows, "fabric", "vector")
        share = d / h["H"] if h["H"] > 0 else None
        if not h["proceed"]:
            verdict = "ABANDONED (degenerate headroom)"
        elif lo > 0 and share is not None and share >= 0.25:
            verdict = "SUPERIOR"
        elif hi < 0:
            verdict = "INFERIOR"
        elif lo > -0.05:
            verdict = "NON-INFERIOR"
        else:
            verdict = "INCONCLUSIVE"
        per_reader = {rd: [round(x, 4) for x in diff(rows, "fabric", "vector", rd)]
                      for rd in L.READERS}
        above = {arm: [rd for rd in L.READERS
                       if acc[arm]["by_reader"].get(rd, 0) > acc["oracle"]["by_reader"][rd]]
                 for arm in acc if arm != "oracle"}
        out["primary"] = {
            "fabric_minus_vector": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "share_of_headroom": round(share, 4) if share is not None else None,
            "per_reader": per_reader,
            "readers_fabric_better": sum(1 for v in per_reader.values() if v[0] > 0),
            "verdict": verdict,
        }
        out["oracle_beaten"] = {k: v for k, v in above.items() if v}
        out["secondary"] = {
            "fabric_minus_no_memory": [round(x, 4) for x in diff(rows, "fabric", "no_memory")],
            "vector_minus_no_memory": [round(x, 4) for x in diff(rows, "vector", "no_memory")],
            "oracle_minus_fabric": [round(x, 4) for x in diff(rows, "oracle", "fabric")],
        }
    calls = [r for r in rows]
    out["cost"] = {"rows": len(calls), "calls": sum(r["calls"] for r in calls),
                   "prompt_tokens": sum(r["prompt_tokens"] for r in calls),
                   "completion_tokens": sum(r["completion_tokens"] for r in calls),
                   "model_seconds": round(sum(r["seconds"] for r in calls), 1)}
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--phase", required=True,
                        choices=["baselines", "headroom", "fabric", "analyse", "pilot"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out)
    if args.phase == "pilot":
        run(ARMS, out / "pilot", pilot=True)
        print(json.dumps(summarise(L.read_jsonl(out / "pilot" / "rows.jsonl")), indent=2))
    elif args.phase == "baselines":
        run(BASELINES, out)
    elif args.phase == "fabric":
        h = headroom(L.read_jsonl(out / "rows.jsonl"))
        if not h["proceed"]:
            print(json.dumps(h, indent=2))
            print("headroom is degenerate; the registration abandons before the fabric arm")
            return 2
        run(("fabric",), out)
    else:
        rows = L.read_jsonl(out / "rows.jsonl")
        result = headroom(rows) if args.phase == "headroom" else analyse(rows)
        result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                          text=True).stdout.strip()
        name = "headroom.json" if args.phase == "headroom" else "analysis.json"
        (out / name).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
