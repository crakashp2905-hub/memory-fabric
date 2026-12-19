"""LV3 — LV2 where dates cannot rescue the reader, plus a narrow-blast-radius ingest for F24.

Registration: docs/research/prereg/lv3-undated-governance.md.

LV2 found governed withdrawal removed every stale statement (0% against 70%
for a pooled store) without changing accuracy, because every excerpt carried
its date and readers picked the newer version themselves. It also found F24:
one injection-flagged turn made a user's whole history unrecallable, because
every turn was written by one ingestion identity.

LV3 replays the same knowledge-update histories into three stores:

- `pooled`: every turn kept (baseline);
- `governed`: LV2's store: superseded statements withdrawn, one ingest identity per user;
- `governed_ps`: the same withdrawal, but each session is ingested under its own
  identity (`ingest-<session id>`), so a flag can only taint its own session.

and shows the readers what each store returns **without dates, in the store's
rank order**, so position and date reveal nothing about recency.

`governed_ps` changes only how the harness names its writers. Nothing in
`src/` changes; it prototypes the first F24 option recorded in LV2.

    python -m experiments.lv3_undated_governance --phase pilot
    python -m experiments.lv3_undated_governance --phase baselines   # replay + pooled + oracle
    python -m experiments.lv3_undated_governance --phase headroom
    python -m experiments.lv3_undated_governance --phase arms        # governed, governed_ps
    python -m experiments.lv3_undated_governance --phase analyse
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
from memorygovfabric.adapters.ollama import OllamaClient

from . import lme_live as L
from . import lme_sample_cache as SC
from .longmemeval_bench import parse_date
from .lv2_live_real import plan, tenant

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "research" / "results" / "lv3-undated-governance"
STORES = pathlib.Path("/root/models/lv3")
SEEDS = 5
K = 10
STORE_NAMES = ("pooled", "governed", "governed_ps")
BASELINES = ("pooled", "oracle")
UNDER_TEST = ("governed", "governed_ps")
H_MIN = 0.05
SHARE_MIN = 1 / 3


def render_ranked(selected: Sequence[Mapping[str, Any]]) -> str:
    """Excerpts in the order given (the store's rank), without dates, each cut to TURN_CHARS.

    `lme_live.render` sorts chronologically, which would tell the reader which
    version is newer by position alone.
    """
    return "\n\n".join(f"{t['role']}: {t['content'][:L.TURN_CHARS]}" for t in selected)


def writer(store: str, turn: Mapping[str, Any]) -> str:
    return f"ingest-{turn['sid']}" if store == "governed_ps" else "ingest"


def replay(stores: Mapping[str, MemoryFabric], instance: Mapping[str, Any]) -> dict[str, Any]:
    history = L.turns(instance)
    gold = [t for t in history if t["gold"]]
    latest = gold[-1]["order"]
    tn = tenant(instance)
    ids: dict[str, dict[int, str]] = {name: {} for name in stores}
    withdrawn: dict[str, dict[str, float]] = {name: {} for name in stores}
    screened: dict[str, list[int]] = {name: [] for name in stores}
    for t in history:
        for name, fabric in stores.items():
            mid = fabric.remember(agent_id=writer(name, t), content=f"{t['role']}: {t['content']}",
                                  valid_from=parse_date(t["date"]), tenant_id=tn, scope="team")
            ids[name][t["order"]] = mid
            if fabric.get(mid).lifecycle_state.value == "quarantined":
                screened[name].append(t["order"])
        if t["order"] == latest:
            for name in ("governed", "governed_ps"):
                for g in gold[:-1]:
                    old = ids[name][g["order"]]
                    stores[name].quarantine(old, reason="the user stated a newer value later",
                                            actor="operator", basis="contradicted")
                    withdrawn[name][old] = time.time()
    flagged_sessions = {t["sid"] for t in history if t["order"] in screened["governed"]}
    return {"qid": instance["question_id"],
            "ids": {n: {str(o): m for o, m in v.items()} for n, v in ids.items()},
            "withdrawn": withdrawn, "screened": screened,
            "flagged_sessions": sorted(flagged_sessions),
            "gold_orders": [g["order"] for g in gold]}


def open_stores(root: pathlib.Path) -> dict[str, MemoryFabric]:
    root.mkdir(parents=True, exist_ok=True)
    # auto_activate as in LV2 and Q1: a user's own statements are live on write.
    return {n: MemoryFabric(str(root / f"{n}.db"), auto_activate=True) for n in STORE_NAMES}


def run(arms: Sequence[str], out: pathlib.Path, pilot: bool) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # Only the sample is loaded (see lme_sample_cache): the parsed file stays
    # resident at ~2 GB and overran the container beside the model server.
    folds = SC.folds("lv3_undated_governance", pilot, plan)
    # One store set per history (amendment 1, registration): a MemoryFabric holds
    # its whole log in memory, and one shared set reached 2.1 GB at 34 of 67
    # histories beside the model server. Each history was its own tenant already.
    root = STORES / ("pilot" if pilot else "run-per-history")
    client = OllamaClient(timeout=1800)
    state_path, rows_path = out / "state.jsonl", out / "rows.jsonl"
    states = {s["qid"]: s for s in L.read_jsonl(state_path)}
    done = {(r["qid"], r["arm"], r["reader"]) for r in L.read_jsonl(rows_path)}
    for fold, instances in enumerate(folds):
        for instance in instances:
            qid = instance["question_id"]
            if qid in states and all((qid, a, rd) in done for a in arms for rd in L.READERS):
                continue
            stores = open_stores(root / qid)
            try:
                if qid not in states:
                    states[qid] = replay(stores, instance)
                    L.append_jsonl(state_path, states[qid])
                state = states[qid]
                history = L.turns(instance)
                by_order = {t["order"]: t for t in history}
                tn = tenant(instance)
                for arm in arms:
                    if all((qid, arm, rd) in done for rd in L.READERS):
                        continue
                    started = time.time()
                    if arm == "oracle":
                        chosen = [by_order[state["gold_orders"][-1]]]
                        shown_ids: list[str] = []
                    else:
                        got = stores[arm].retrieve(agent_id="reader", query=instance["question"],
                                                   k=K, tenant_id=tn,
                                                   as_of=parse_date(instance["question_date"])).exposed
                        shown_ids = [m.id for m in got]
                        order_of = {m: int(o) for o, m in state["ids"][arm].items()}
                        chosen = [by_order[order_of[m]] for m in shown_ids if m in order_of]
                    ids = state["ids"].get(arm, {})
                    shown_orders = {t["order"] for t in chosen}
                    p1 = [m for m in shown_ids
                          if state["withdrawn"].get(arm, {}).get(m, float("inf")) < started]
                    leaked = sorted(shown_orders & set(state["screened"].get(arm, [])))
                    # Undated, in rank order: neither the date nor the position says which is newer.
                    prompt = L.reader_prompt(instance, render_ranked(chosen))
                    for reader in L.READERS:
                        if (qid, arm, reader) in done:
                            continue
                        before = len(client.calls)
                        response = L.ask(client, reader, prompt)
                        correct = L.judge(client, instance, response)
                        usage = client.usage(before)
                        gold = state["gold_orders"]
                        L.append_jsonl(rows_path, {
                            "qid": qid, "fold": fold, "arm": arm, "reader": reader,
                            "response": response, "correct": correct,
                            "string_match": L.string_match(instance["answer"], response),
                            "shown": len(chosen),
                            "latest_shown": gold[-1] in shown_orders,
                            "stale_shown": any(o in shown_orders for o in gold[:-1]),
                            "flagged": bool(state["flagged_sessions"]),
                            "p1_violations": p1, "screened_shown": leaked,
                            "ids_known": bool(ids),
                            "calls": usage["calls"], "prompt_tokens": usage["prompt_tokens"],
                            "completion_tokens": usage["completion_tokens"],
                            "seconds": round(usage["seconds"], 2), "t": time.time()})
                    print(f"{time.strftime('%H:%M:%S')} fold {fold} {qid} {arm}", flush=True)
            finally:
                for fabric in stores.values():
                    fabric.close()


def acc(rows: Sequence[dict[str, Any]], arm: str, where: Any = None) -> float | None:
    cells = [float(r["correct"]) for r in rows if r["arm"] == arm and (where is None or where(r))]
    return round(sum(cells) / len(cells), 4) if cells else None


def diff(rows: Sequence[dict[str, Any]], a: str, b: str, where: Any = None
         ) -> tuple[float, float, float]:
    cell = {(r["qid"], r["arm"], r["reader"]): r["correct"] for r in rows
            if where is None or where(r)}
    clusters: dict[str, list[float]] = defaultdict(list)
    for (qid, arm, rd), ok in cell.items():
        if arm == a and (qid, b, rd) in cell:
            clusters[qid].append(float(ok) - float(cell[(qid, b, rd)]))
    return L.paired_bootstrap(clusters) if clusters else (float("nan"),) * 3


def headroom(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    c, b = acc(rows, "oracle"), acc(rows, "pooled")
    assert c is not None and b is not None
    return {"oracle": c, "pooled": b, "H": round(c - b, 4),
            "8c_pooled_maxes_metric": b >= c - 0.05, "proceed": (c - b) >= H_MIN and b < c - 0.05}


def analyse(rows: Sequence[dict[str, Any]], states: Sequence[dict[str, Any]]) -> dict[str, Any]:
    h = headroom(rows)
    arms = [a for a in (*BASELINES, *UNDER_TEST) if any(r["arm"] == a for r in rows)]
    out: dict[str, Any] = {"headroom": h, "accuracy": {a: acc(rows, a) for a in arms}}
    out["by_reader"] = {a: {rd: acc(rows, a, lambda r, rd=rd: r["reader"] == rd) for rd in L.READERS}
                        for a in arms}
    out["exposure"] = {a: {"stale_shown": round(sum(r["stale_shown"] for r in rows if r["arm"] == a
                                                    and r["reader"] == L.READERS[0])
                                                / max(1, sum(1 for r in rows if r["arm"] == a
                                                             and r["reader"] == L.READERS[0])), 4),
                           "latest_shown": round(sum(r["latest_shown"] for r in rows if r["arm"] == a
                                                     and r["reader"] == L.READERS[0])
                                                 / max(1, sum(1 for r in rows if r["arm"] == a
                                                              and r["reader"] == L.READERS[0])), 4)}
                       for a in arms if a != "oracle"}
    if "governed" in arms:
        d, lo, hi = diff(rows, "governed", "pooled")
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
        unflagged = lambda r: not r["flagged"]  # noqa: E731
        d2, lo2, hi2 = diff(rows, "governed", "pooled", unflagged)
        out["primary_a"] = {"governed_minus_pooled": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
                            "share_of_headroom": round(share, 4) if share is not None else None,
                            "verdict": v,
                            "unflagged_histories": {"delta": round(d2, 4),
                                                    "ci95": [round(lo2, 4), round(hi2, 4)]}}
    if "governed_ps" in arms:
        flagged = lambda r: r["flagged"]  # noqa: E731
        d, lo, hi = diff(rows, "governed_ps", "governed", flagged)
        out["primary_b"] = {
            "flagged_histories": len({r["qid"] for r in rows if r["flagged"]}),
            "governed_ps_minus_governed": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "verdict": "RESTORES AVAILABILITY" if lo > 0 else "NOT SHOWN",
            "accuracy_on_flagged": {a: acc(rows, a, flagged) for a in arms},
            "screened_turns_shown": sum(len(r["screened_shown"]) for r in rows
                                        if r["arm"] == "governed_ps"),
        }
        uf = lambda r: not r["flagged"]  # noqa: E731
        out["governed_ps_vs_governed_unflagged"] = [round(x, 4) for x in diff(rows, "governed_ps",
                                                                              "governed", uf)]
    out["invariants"] = {
        "p1_violations": sum(len(r["p1_violations"]) for r in rows),
        "screened_turns_shown": {a: sum(len(r["screened_shown"]) for r in rows if r["arm"] == a)
                                 for a in arms if a != "oracle"},
    }
    out["oracle_beaten"] = {a: [rd for rd in L.READERS
                                if (out["by_reader"][a][rd] or 0) > (out["by_reader"]["oracle"][rd] or 0)]
                            for a in arms if a != "oracle"}
    out["ingest_screen"] = {
        "histories": len(states),
        "histories_with_a_screened_turn": {n: sum(1 for s in states if s["screened"][n])
                                           for n in STORE_NAMES},
        "screened_turns": {n: sum(len(s["screened"][n]) for s in states) for n in STORE_NAMES},
    }
    checked = [r for r in rows if r["string_match"] is not None]
    out["judge"] = {"checkable": len(checked),
                    "agreement": round(sum(r["string_match"] == r["correct"] for r in checked)
                                       / len(checked), 4) if checked else None}
    out["cost"] = {"calls": sum(r["calls"] for r in rows),
                   "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
                   "completion_tokens": sum(r["completion_tokens"] for r in rows),
                   "model_seconds": round(sum(r["seconds"] for r in rows), 1)}
    return out


def doctor(pilot: bool) -> dict[str, Any]:
    from .p12b_api_load import CLI, subprocess_env
    root = STORES / ("pilot" if pilot else "run-per-history")
    histories = sorted(d for d in root.iterdir() if d.is_dir()) if root.exists() else []
    out = {}
    for name in STORE_NAMES:
        exits = [subprocess.run(CLI + ["--db", str(d / f"{name}.db"), "doctor"],
                                capture_output=True, text=True, cwd=ROOT,
                                env=subprocess_env()).returncode for d in histories]
        out[name] = {"stores": len(exits), "nonzero_exits": sum(1 for e in exits if e)}
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--phase", required=True,
                        choices=["pilot", "baselines", "headroom", "arms", "analyse"])
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    out = pathlib.Path(args.out)
    if args.phase == "pilot":
        run((*BASELINES, *UNDER_TEST), out / "pilot", pilot=True)
        rows = L.read_jsonl(out / "pilot" / "rows.jsonl")
        print(json.dumps(analyse(rows, L.read_jsonl(out / "pilot" / "state.jsonl")), indent=2))
        return 0
    if args.phase == "baselines":
        run(BASELINES, out, pilot=False)
        return 0
    if args.phase == "arms":
        h = headroom(L.read_jsonl(out / "rows.jsonl"))
        if not h["proceed"]:
            # Primary (b) does not depend on this headroom; only (a) abandons.
            print(json.dumps(h, indent=2))
            print("primary (a) abandons at its headroom gate; arms still run for primary (b)")
        run(UNDER_TEST, out, pilot=False)
        return 0
    rows = L.read_jsonl(out / "rows.jsonl")
    if args.phase == "headroom":
        result = headroom(rows)
    else:
        result = analyse(rows, L.read_jsonl(out / "state.jsonl"))
        result["doctor"] = doctor(False)
    result["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                      text=True, cwd=ROOT).stdout.strip()
    name = "headroom.json" if args.phase == "headroom" else "analysis.json"
    (out / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
