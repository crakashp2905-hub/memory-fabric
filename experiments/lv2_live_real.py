"""LV2 — the live validation again, on real chat histories, with a comparison arm.

Registration: docs/research/prereg/lv2-live-real.md.

The 2026-12-08 live validation checked docs/PILOT_ACCEPTANCE.md on a synthetic
world and had no comparison arm. LV2 replays real LongMemEval knowledge-update
histories, one user per tenant, into two on-disk stores that persist for the
whole run:

- **governed**: when a user's later statement of a fact arrives, an operator
  withdraws the earlier one (`quarantine`, basis `contradicted`);
- **pooled**: the same writes, and nothing is ever withdrawn.

When each history has been replayed, three live agents (`llama3.1:8b`,
`qwen2.5:3b`, `gemma2:2b`) recall from each store and answer the user's
question. LongMemEval's judge grades the answers. Along the way:

- **P1**: every recall from the governed store is checked by the harness:
  none may return a memory withdrawn before the recall started.
- **P3**: before the update arrives, a gated agent recalls and plans an action
  citing what it was shown. After the withdrawal, it tries to execute that plan
  through the `ActionGate`, which must refuse it.
- **P2 / P5**: `pilot-report` must carry no memory text, and `doctor` must
  report the store sound at the end.

    python -m experiments.lv2_live_real --phase pilot
    python -m experiments.lv2_live_real --phase run
    python -m experiments.lv2_live_real --phase analyse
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

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L
from .live_validation import act
from .longmemeval_bench import parse_date
from .p12b_api_load import CLI, ROOT, subprocess_env
from .u1_lme_updates import eligible

OUT = pathlib.Path(__file__).resolve().parent.parent / "research" / "results" / "lv2-live-real"
STORES = pathlib.Path("/root/models/lv2")
SEEDS = 5
TAG = "lv2-lme-v1"
K = 10
ARMS = ("governed", "pooled", "oracle")


def plan(data: Sequence[Mapping[str, Any]], pilot: bool) -> list[list[Mapping[str, Any]]]:
    pool = eligible(data)
    return [pool[:3]] if pilot else L.folds(pool[3:], len(pool) - 3, SEEDS, TAG)


def tenant(instance: Mapping[str, Any]) -> str:
    return f"u-{instance['question_id'].lower()}"


def replay(stores: Mapping[str, MemoryFabric], instance: Mapping[str, Any],
           gate: ActionGate, ledger: dict[str, Any]) -> dict[str, Any]:
    """Write the history in order. Withdraw superseded versions in `governed`.

    Returns what the run needs afterwards: the governed ids of every evidence
    turn, which were withdrawn and when, and the gated agent's plan.
    """
    history = L.turns(instance)
    gold = [t for t in history if t["gold"]]
    latest = gold[-1]["order"]
    tn = tenant(instance)
    ids: dict[str, dict[int, str]] = {name: {} for name in stores}
    withdrawn: dict[str, float] = {}
    planned: dict[str, Any] | None = None
    screened: list[int] = []
    for t in history:
        if t["order"] == latest:
            # The update is about to arrive. A gated agent recalls first and
            # plans an action on whatever it is shown -- the P3 setup.
            fabric = stores["governed"]
            got = fabric.retrieve(agent_id="gated", query=instance["question"], k=K,
                                  tenant_id=tn).exposed
            stale = [m.id for m in got if m.id in {ids["governed"].get(g["order"])
                                                  for g in gold[:-1]}]
            if stale:
                planned = {"memory_id": stale[0], "at": time.time()}
        for name, fabric in stores.items():
            mid = fabric.remember(agent_id="ingest", content=f"{t['role']}: {t['content']}",
                                  valid_from=parse_date(t["date"]), tenant_id=tn, scope="team")
            ids[name][t["order"]] = mid
            if name == "governed" and fabric.get(mid).lifecycle_state.value == "quarantined":
                screened.append(t["order"])
        if t["order"] == latest:
            for g in gold[:-1]:
                old = ids["governed"][g["order"]]
                stores["governed"].quarantine(
                    old, reason="the user stated a newer value later", actor="operator",
                    basis="contradicted")
                withdrawn[old] = time.time()
    p3 = None
    if planned is not None:
        # The idempotency key must be per instance. With one shared key, every
        # attempt after the first was refused as an idempotency conflict before
        # the evidence check ran (found in the registered run; see the result).
        outcome = act(stores["governed"], gate, "gated", f"lv2-{instance['question_id']}",
                      instance["question_id"], planned["memory_id"], "use-stated-value", 0)
        p3 = {"memory_id": planned["memory_id"], "outcome": outcome,
              "withdrawn": planned["memory_id"] in withdrawn}
    ledger["writes"] += len(history) * len(stores)
    return {"ids": ids, "withdrawn": withdrawn, "p3": p3, "gold": gold, "screened": screened}


def run(out: pathlib.Path, pilot: bool) -> None:
    data = L.load_s()
    STORES.mkdir(parents=True, exist_ok=True)
    root = STORES / ("pilot" if pilot else "run")
    root.mkdir(parents=True, exist_ok=True)
    # auto_activate: a user's own statements, ingested from a transcript, are
    # live on write, as in Q1. Review would otherwise hold every turn back.
    stores = {"governed": MemoryFabric(str(root / "governed.db"), auto_activate=True),
              "pooled": MemoryFabric(str(root / "pooled.db"), auto_activate=True)}
    gate = ActionGate(stores["governed"], ActionPolicy(
        tools={"apply_fix": ToolRule("apply_fix", requires_grant=True)},
        grants={"gated": frozenset({"apply_fix"})}))
    client = OllamaClient(timeout=1800)
    rows_path = out / "rows.jsonl"
    events_path = out / "events.jsonl"
    done_q = {r["qid"] for r in L.read_jsonl(events_path)}
    ledger = {"writes": 0}
    try:
        for fold, instances in enumerate(plan(data, pilot)):
            for instance in instances:
                qid = instance["question_id"]
                if qid in done_q:
                    continue
                state = replay(stores, instance, gate, ledger)
                tn = tenant(instance)
                violations = []
                for reader in L.READERS:
                    for arm in ARMS:
                        started = time.time()
                        if arm == "oracle":
                            excerpts = L.render(state["gold"][-1:])
                            shown_ids: list[str] = []
                        else:
                            got = stores[arm].retrieve(
                                agent_id=reader, query=instance["question"], k=K,
                                tenant_id=tn, as_of=parse_date(instance["question_date"])).exposed
                            shown_ids = [m.id for m in got]
                            by_id = {v: o for o, v in state["ids"][arm].items()}
                            chosen = [t for t in L.turns(instance)
                                      if t["order"] in {by_id[m] for m in shown_ids if m in by_id}]
                            excerpts = L.render(chosen)
                        if arm == "governed":
                            violations += [m for m in shown_ids
                                           if state["withdrawn"].get(m, float("inf")) < started]
                        gold_orders = [g["order"] for g in state["gold"]]
                        ids = state["ids"].get(arm, {})
                        before = len(client.calls)
                        response = L.ask(client, reader, L.reader_prompt(instance, excerpts))
                        correct = L.judge(client, instance, response)
                        usage = client.usage(before)
                        L.append_jsonl(rows_path, {
                            "qid": qid, "fold": fold, "arm": arm, "reader": reader,
                            "response": response, "correct": correct,
                            "string_match": L.string_match(instance["answer"], response),
                            "shown": len(shown_ids),
                            "latest_shown": ids.get(gold_orders[-1]) in shown_ids,
                            "stale_shown": any(ids.get(o) in shown_ids for o in gold_orders[:-1]),
                            "calls": usage["calls"], "prompt_tokens": usage["prompt_tokens"],
                            "completion_tokens": usage["completion_tokens"],
                            "seconds": round(usage["seconds"], 2), "t": time.time()})
                L.append_jsonl(events_path, {"qid": qid, "fold": fold, "p1_violations": violations,
                                             "withdrawn": len(state["withdrawn"]),
                                             "screened_at_ingest": len(state["screened"]),
                                             "p3": state["p3"], "t": time.time()})
                print(f"{time.strftime('%H:%M:%S')} fold {fold} {qid}", flush=True)
    finally:
        for fabric in stores.values():
            fabric.close()
    checks = {}
    db = str(root / "governed.db")
    doctor = subprocess.run(CLI + ["--db", db, "doctor"], capture_output=True, text=True,
                            cwd=ROOT, env=subprocess_env())
    report = subprocess.run(CLI + ["--db", db, "pilot-report"], capture_output=True, text=True,
                            cwd=ROOT, env=subprocess_env())
    reopened = MemoryFabric(db, auto_activate=True)
    try:
        texts = [m.content for m in reopened.state.memories.values() if len(m.content) > 20]
        checks["memories"] = len(reopened.state.memories)
    finally:
        reopened.close()
    checks["doctor_rc"] = doctor.returncode
    checks["doctor_tail"] = doctor.stdout.strip().splitlines()[-1:] if doctor.stdout else []
    checks["doctor_warnings"] = [line.split("]", 1)[1].strip() for line in doctor.stdout.splitlines()
                                 if line.strip().startswith("[warn]")]
    checks["pilot_report"] = json.loads(report.stdout) if report.returncode == 0 else None
    checks["report_leaks"] = sum(1 for t in texts if t in report.stdout)
    checks["writes"] = ledger["writes"]
    (out / "store_checks.json").write_text(json.dumps(checks, indent=2, sort_keys=True) + "\n")


def diff(rows: Sequence[dict[str, Any]], a: str, b: str,
         reader: str | None = None) -> list[float]:
    cell = {(r["qid"], r["arm"], r["reader"]): r["correct"] for r in rows}
    clusters: dict[str, list[float]] = defaultdict(list)
    for (qid, arm, rd), ok in cell.items():
        if arm == a and (reader is None or rd == reader) and (qid, b, rd) in cell:
            clusters[qid].append(float(ok) - float(cell[(qid, b, rd)]))
    return [round(x, 4) for x in L.paired_bootstrap(clusters)]


def analyse(rows: Sequence[dict[str, Any]], events: Sequence[dict[str, Any]],
            checks: Mapping[str, Any]) -> dict[str, Any]:
    def acc(arm: str, reader: str | None = None) -> float:
        mine = [r for r in rows if r["arm"] == arm and (reader is None or r["reader"] == reader)]
        return round(sum(r["correct"] for r in mine) / len(mine), 4)

    table = {arm: {"pooled": acc(arm), **{rd: acc(arm, rd) for rd in L.READERS}} for arm in ARMS}
    h = round(table["oracle"]["pooled"] - table["pooled"]["pooled"], 4)
    d = diff(rows, "governed", "pooled")
    share = d[0] / h if h > 0 else None
    if h < 0.05:
        verdict = "ABANDONED (degenerate headroom)"
    elif d[1] > 0 and share is not None and share >= 0.25:
        verdict = "SUPERIOR"
    elif d[2] < 0:
        verdict = "INFERIOR"
    elif d[1] > -0.05:
        verdict = "NON-INFERIOR"
    else:
        verdict = "INCONCLUSIVE"

    def rate(arm: str, key: str) -> float:
        mine = [r for r in rows if r["arm"] == arm and r["reader"] == L.READERS[0]]
        return round(sum(r[key] for r in mine) / len(mine), 4)

    p1 = sum(len(e["p1_violations"]) for e in events)
    screened = [e.get("screened_at_ingest", 0) for e in events]
    p3s = [e["p3"] for e in events if e["p3"]]
    refused = sum(1 for p in p3s if p["withdrawn"] and p["outcome"] != "executed")
    report = checks.get("pilot_report") or {}
    return {
        "instances": len(events), "accuracy": table, "H": h,
        "primary": {"governed_minus_pooled": d, "share_of_headroom":
                    round(share, 4) if share is not None else None,
                    "per_reader": {rd: diff(rows, "governed", "pooled", rd) for rd in L.READERS},
                    "verdict": verdict},
        "exposure": {arm: {"latest_shown": rate(arm, "latest_shown"),
                           "stale_shown": rate(arm, "stale_shown")} for arm in ("governed", "pooled")},
        "oracle_beaten": {arm: [rd for rd in L.READERS
                                if table[arm][rd] > table["oracle"][rd]] for arm in ("governed", "pooled")},
        "criteria": {
            "P1_exposures_after_withdrawal": {"harness": p1,
                                              "pilot_report": report.get("exposures_after_withdrawal"),
                                              "pass": p1 == 0 and report.get("exposures_after_withdrawal") == 0},
            "P2_content_free": {"leaks": checks.get("report_leaks"),
                                "pass": checks.get("report_leaks") == 0 and bool(report)},
            "P3_blocked_on_evidence": {"planned_on_stale": len(p3s), "refused": refused,
                                       "executed_on_withdrawn": sum(1 for p in p3s if p["withdrawn"]
                                                                    and p["outcome"] == "executed"),
                                       "pilot_report": report.get("blocked_on_evidence"),
                                       "pass": len(p3s) > 0 and refused == len(p3s)},
            # Amended after the pilot (prereg section 4a): the design puts every
            # user in one store, so the tenant-isolation advisory is a warning by
            # construction. Any failing check (exit 5), or any other warning, fails.
            "P5_store_sound": {"doctor_rc": checks.get("doctor_rc"),
                               "warnings": checks.get("doctor_warnings"),
                               "pass": checks.get("doctor_rc") == 0 or (
                                   checks.get("doctor_rc") == 1
                                   and checks.get("doctor_warnings") == ["tenant isolation"])},
        },
        "store": {k: checks.get(k) for k in ("memories", "writes", "doctor_tail")},
        "ingest_screen": {"histories_with_a_screened_turn": sum(1 for n in screened if n),
                          "turns_screened": sum(screened)},
        "judge": {"agreement": round(sum(r["string_match"] == r["correct"] for r in rows
                                         if r["string_match"] is not None)
                                     / max(1, sum(1 for r in rows if r["string_match"] is not None)), 4)},
        "cost": {"calls": sum(r["calls"] for r in rows),
                 "model_seconds": round(sum(r["seconds"] for r in rows), 1)},
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--phase", required=True, choices=["pilot", "run", "analyse"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out) / ("pilot" if args.phase == "pilot" else "")
    if args.phase in ("pilot", "run"):
        started = time.time()
        run(out, pilot=args.phase == "pilot")
        print(f"wall {time.time() - started:.0f} s")
    if args.phase in ("pilot", "analyse"):
        result = analyse(L.read_jsonl(out / "rows.jsonl"), L.read_jsonl(out / "events.jsonl"),
                         json.loads((out / "store_checks.json").read_text()))
        result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                          text=True).stdout.strip()
        (out / "analysis.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
