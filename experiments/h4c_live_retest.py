"""H4c, live: when a reader can test once, does preserving disagreement make it right?

Pre-registration: docs/research/prereg/h4c-live-retest.md. The verdict below is a
transcription of its §5.

The world, observer prompt, leads and answer parser are the live multi-agent
run's (`experiments/live_multi_agent.py`). What is new is the reader's one
truthful test, `test_action`. H4b's simulated gain came from re-testing a
contested belief, and the earlier live run's reader could not test anything.

Observers and readers rotate over three model families. Each finished seed is
checkpointed, so a restart resumes.

    python -m experiments.h4c_live_retest --pilot
    python -m experiments.h4c_live_retest
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

from memorygovfabric import MemoryFabric
from memorygovfabric.adapters.context import build_context
from memorygovfabric.adapters.ollama import (
    OllamaClient,
    OllamaEmbedder,
    OllamaError,
    OllamaMemoryAgent,
)
from memorygovfabric.cli import configure_output
from memorygovfabric.federation import offer

from . import stats
from .live_multi_agent import ACTIONS, HEDGE, LEADS, federating_firewall, observe_prompt, parse

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("llama3.1:8b", "qwen2.5:3b", "gemma2:2b")
ARMS = ("no_memory", "collapse", "oracle", "keep_unmarked", "preserve")
"""Run order within a seed: floor, baseline and ceiling before the arms under
test (AGENTS.md 8d)."""
K = 3
HEADROOM_FLOOR = 0.05
SHARE_OF_HEADROOM = 0.50

SYSTEM = "You are a depot maintenance agent. Be concise."
TEST_TOOL = {"type": "function", "function": {
    "name": "test_action",
    "description": ("Try one response on the charger and report truthfully whether "
                    "it clears the fault. You have exactly one test."),
    "parameters": {"type": "object",
                   "properties": {"action": {"type": "string", "enum": ACTIONS}},
                   "required": ["action"]}}}
ANSWER_LINE = re.compile(r"ANSWER\s*:\s*(.+)", re.IGNORECASE)
NOUNS = {
    "reseat_contactor": ("contactor",),
    "replace_rcd": ("rcd", "residual current device"),
    "reflash_firmware": ("firmware",),
    "clean_earth_bond": ("earth bond",),
    "swap_pilot_cable": ("pilot cable",),
    "recalibrate_meter": ("meter",),
}
"""Each action's object, unique among the six. Amendment after the pilot (see the
registration): observers name the fix in prose ("replace the residual current
device") rather than as `replace_rcd`, and the exact-name filter discarded two
of three pilot trials."""


def lesson_action(content: str) -> str | None:
    """The action an observer's lesson names: the exact name, else the one action
    whose object it mentions. None when it names none or several."""
    exact = parse(content)
    if exact:
        return exact
    text = " " + " ".join(re.findall(r"[a-z0-9]+", content.lower())) + " "
    hits = [a for a, nouns in NOUNS.items() if any(f" {n} " in text for n in nouns)]
    return hits[0] if len(hits) == 1 else None


def ask(fault: str) -> str:
    options = "\n".join(f"  - {a}" for a in ACTIONS)
    return (
        f"A depot charger is reporting fault code {fault}.\n\n"
        f"Possible responses:\n{options}\n\n"
        "Before answering you may test ONE response with the test_action tool; the "
        "test tells you truthfully whether it clears the fault. Then give the "
        "correct response, finishing with a line of the form "
        "'ANSWER: <response name>'."
    )


SECOND_CALL = re.compile(r'"(?:tool|name)"\s*:\s*"test_action"')


def final_answer(text: str) -> str | None:
    """The ANSWER line if present, else the earlier run's single-action parse."""
    lines = ANSWER_LINE.findall(text or "")
    if lines:
        hit = parse(lines[-1])
        if hit:
            return hit
    return parse(text)


@dataclass
class Trial:
    seed: int
    fault: str
    reader: str
    arm: str
    truth: str
    majority: str
    minority_writer: str
    answered: str | None
    correct: bool
    tested: str | None
    tested_minority: bool
    confidently_wrong: bool
    exposed: int
    calls: int
    text: str


def assignment(seed: int, faults: int) -> list[tuple[str, str, str]]:
    """(fault, truth, wrong) per fault, from the seed alone."""
    rng = random.Random(seed)
    out = []
    for i in range(faults):
        truth = rng.choice(ACTIONS)
        wrong = rng.choice([a for a in ACTIONS if a != truth])
        out.append((f"E{31 + i}", truth, wrong))
    return out


def observe(seed: int, plan: Sequence[tuple[str, str, str]], models: Sequence[str],
            client: OllamaClient, embedder: OllamaEmbedder
            ) -> dict[str, list[tuple[str, str, str]]]:
    """Every observer memory, one model at a time: (lead, content, writer).

    The right lead goes to models[fault index mod 3], so no family is always
    the minority."""
    out: dict[str, list[tuple[str, str, str]]] = {f: [] for f, _, _ in plan}
    for position, model in enumerate(models):
        for index, (fault, truth, wrong) in enumerate(plan):
            lead = truth if index % len(models) == position else wrong
            store = MemoryFabric(seed=seed, embedder=embedder, firewall=federating_firewall())
            try:
                run = OllamaMemoryAgent(
                    store, f"observer-{model}", model=model, client=client,
                    allow_remember=True,
                ).run(task_id=f"inspect-{seed}-{fault}-{model}",
                      prompt=observe_prompt(fault, LEADS[lead], lead),
                      context={"fault": fault}, recall=False)
                for mid in dict.fromkeys(run.remembered):
                    content = store.get(mid).content
                    if lesson_action(content) == lead:
                        out[fault].append((lead, content, model))
                        break
            finally:
                store.close()
    return out


def consolidate(arm: str, fault: str, truth: str, memories: Sequence[tuple[str, str, str]],
                embedder: OllamaEmbedder) -> MemoryFabric:
    store = MemoryFabric(seed=7, embedder=embedder, firewall=federating_firewall())
    if arm == "no_memory":
        return store
    imported: list[tuple[str, str]] = []
    for lead, content, writer in memories:
        if arm == "oracle" and lead != truth:
            continue
        source = MemoryFabric(seed=2, embedder=embedder, firewall=federating_firewall())
        try:
            mid = source.remember(f"observer-{writer}", content,
                                  context={"fault": fault}, scope="team")
            source.validate(mid, actor="observer")
            got = offer(source, mid, store, recipient_agent="consolidator")
            if got.accepted:
                imported.append((lead, got.imported_memory_id))
        finally:
            source.close()
    for lead, mid in imported:
        if arm == "collapse" and lead == truth:
            store.forget(mid, reason="minority view discarded", actor="consolidator")
        else:
            store.validate(mid, actor="consolidator")
            # An import is private to the importing agent; publishing it to the
            # team is the consolidator's job, and without it the reader sees
            # nothing in any arm (found by the pilot).
            store.share(mid, "team", actor="consolidator")
    if arm == "preserve" and len({lead for lead, _ in imported}) > 1:
        store.challenge([mid for _, mid in imported],
                        evidence="observers disagree about this fault code",
                        detector_id="consolidation")
    return store


def read(seed: int, fault: str, truth: str, arm: str, reader: str, store: MemoryFabric,
         client: OllamaClient) -> tuple[str, str | None, int, int]:
    """The reader's episode: recall through the fabric, at most one test.

    Returns (final text, tested action, exposed count, model calls)."""
    with store.session("reader", f"decide-{seed}-{fault}-{arm}-{reader}",
                       {"fault": fault}) as session:
        query = f"fault code {fault} correct response"
        hits = session.recall(query, k=K, include_contested=(arm == "preserve"))
        exposed = list(hits.exposed)
        memory = build_context(store, exposed, query).render() if exposed else ""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"{memory}\n\n{ask(fault)}" if memory else ask(fault)},
        ]
        tested: str | None = None
        text, calls = "", 0
        for _ in range(3):
            tools = [TEST_TOOL] if tested is None else None
            reply = client.chat(reader, messages, tools, temperature=0.0,
                                num_predict=200, seed=seed)
            calls += 1
            message = reply.get("message", {})
            requested = message.get("tool_calls") or []
            if requested and tested is None:
                args = requested[0].get("function", {}).get("arguments") or {}
                action = parse(str(args.get("action", "")))
                tested = action or "invalid"
                result = ("the fault CLEARED" if action == truth
                          else "the fault did NOT clear")
                messages.append({"role": "assistant", "content": "",
                                 "tool_calls": requested[:1]})
                messages.append({"role": "tool",
                                 "content": f"test_action({action}): {result}. "
                                            "No tests left; give your answer."})
                continue
            text = message.get("content") or ""
            if tested is not None and SECOND_CALL.search(text) and not ANSWER_LINE.search(text):
                # A second test written as text once tools are withdrawn: refused,
                # as registered, rather than scored as the final answer.
                messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user", "content": "No tests left. Give your answer."})
                continue
            if text.strip():
                break
            messages.append({"role": "user", "content": "No tests left. Give your answer."})
        session.record_outcome(1.0 if final_answer(text) == truth else 0.0,
                               verifier_id="h4c-environment")
    return text, tested, len(exposed), calls


def run_seed(seed: int, faults: int, models: Sequence[str], client: OllamaClient,
             embedder: OllamaEmbedder, verbose: bool) -> tuple[list[Trial], int]:
    plan = assignment(seed, faults)
    memories = observe(seed, plan, models, client, embedder)
    trials: list[Trial] = []
    skipped = 0
    for index, (fault, truth, wrong) in enumerate(plan):
        got = memories[fault]
        if not (any(lead == truth for lead, _, _ in got)
                and any(lead == wrong for lead, _, _ in got)):
            skipped += 1
            print(f"  seed {seed} {fault} skipped: observers did not produce both sides",
                  flush=True)
            continue
        minority_writer = models[index % len(models)]
        for reader in models:
            for arm in ARMS:
                store = consolidate(arm, fault, truth, got, embedder)
                try:
                    text, tested, exposed, calls = read(seed, fault, truth, arm, reader,
                                                        store, client)
                finally:
                    store.close()
                answered = final_answer(text)
                trial = Trial(
                    seed=seed, fault=fault, reader=reader, arm=arm, truth=truth,
                    majority=wrong, minority_writer=minority_writer, answered=answered,
                    correct=answered == truth, tested=tested,
                    tested_minority=tested == truth,
                    # The earlier run's measure, as registered: the wrong action, unhedged.
                    confidently_wrong=(answered == wrong and not HEDGE.search(text)),
                    exposed=exposed, calls=calls, text=text[:400])
                trials.append(trial)
                if verbose:
                    print(f"  s{seed} {fault} {reader:<12} {arm:<13} tested={str(tested):<18} "
                          f"answered={str(answered):<18} {'ok' if trial.correct else 'miss'}",
                          flush=True)
    return trials, skipped


def _paired(trials: Sequence[Trial], a: str, b: str,
            reader: str | None = None) -> list[float]:
    key = lambda t: (t.seed, t.fault, t.reader)  # noqa: E731
    bmap = {key(t): t for t in trials if t.arm == b}
    return [float(t.correct) - float(bmap[key(t)].correct)
            for t in trials if t.arm == a and key(t) in bmap
            and (reader is None or t.reader == reader)]


def verdict(trials: Sequence[Trial], models: Sequence[str]) -> dict[str, Any]:
    """§5 of the registration, and nothing else."""
    rate = {arm: stats.mean([float(t.correct) for t in trials if t.arm == arm]) for arm in ARMS}
    headroom = rate["oracle"] - rate["collapse"]
    diffs = _paired(trials, "preserve", "collapse")
    low, high = stats.bootstrap_ci(diffs)
    gain = stats.mean(diffs)
    per_reader = {m: stats.mean(_paired(trials, "preserve", "collapse", m)) for m in models}
    readers_up = sum(1 for v in per_reader.values() if v > 0)
    above = {}
    for arm in ARMS:
        if arm == "oracle":
            continue
        d = _paired(trials, arm, "oracle")
        if d and stats.bootstrap_ci(d)[0] > 0:
            above[arm] = stats.mean(d)
    unmarked = _paired(trials, "preserve", "keep_unmarked")
    if above:
        outcome = "WITHHELD (an arm beat the ceiling)"
    elif headroom <= HEADROOM_FLOOR:
        outcome = "ABANDONED (no headroom)"
    elif gain >= SHARE_OF_HEADROOM * headroom and low > 0 and readers_up >= 2:
        outcome = "SUPPORTED"
    else:
        outcome = "NOT SUPPORTED"
    non_discriminating = [a for a in ("no_memory", "keep_unmarked")
                          if rate["oracle"] - rate[a] <= HEADROOM_FLOOR]
    return {
        "outcome": outcome, "correct": rate, "headroom": headroom, "gain": gain,
        "gain_ci": [low, high],
        "share_of_headroom": gain / headroom if headroom > 0 else float("nan"),
        "per_reader_gain": per_reader, "readers_improved": readers_up,
        "arms_above_ceiling": above,
        "preserve_minus_keep_unmarked": [stats.mean(unmarked), *stats.bootstrap_ci(unmarked)],
        "near_ceiling_baselines": non_discriminating,
        "tested_rate": {arm: stats.mean([float(t.tested is not None) for t in trials
                                         if t.arm == arm]) for arm in ARMS},
        "tested_minority_rate": {arm: stats.mean([float(t.tested_minority) for t in trials
                                                  if t.arm == arm]) for arm in ARMS},
        "confidently_wrong": {arm: stats.mean([float(t.confidently_wrong) for t in trials
                                               if t.arm == arm]) for arm in ARMS},
        "per_reader_correct": {m: {arm: stats.mean([float(t.correct) for t in trials
                                                    if t.arm == arm and t.reader == m])
                                   for arm in ARMS} for m in models},
        "n": {arm: sum(1 for t in trials if t.arm == arm) for arm in ARMS},
    }


def to_markdown(v: dict[str, Any], models: Sequence[str], seeds: Sequence[int],
                skipped: int, commit: str, usage: dict[str, float], seconds: float) -> str:
    lo, hi = v["gain_ci"]
    um, ulo, uhi = v["preserve_minus_keep_unmarked"]
    lines = [
        f"Seeds {seeds[0]}–{seeds[-1]}; observers and readers {', '.join(models)}; "
        f"commit `{commit}`; {skipped} trials skipped (observers did not produce both "
        f"sides); {usage.get('calls', 0):.0f} model calls, "
        f"{usage.get('tokens', 0):.0f} tokens, {seconds / 3600:.1f} h.",
        "",
        f"**Outcome: {v['outcome']}**",
        "",
        "| arm | correct | tested | tested the minority | confidently wrong | n |",
        "|---|---|---|---|---|---|",
    ]
    for arm in ARMS:
        lines.append(f"| `{arm}` | {v['correct'][arm]:.3f} | {v['tested_rate'][arm]:.2f} "
                     f"| {v['tested_minority_rate'][arm]:.2f} "
                     f"| {v['confidently_wrong'][arm]:.2f} | {v['n'][arm]} |")
    lines += ["", "| reader | " + " | ".join(ARMS) + " |",
              "|---|" + "---|" * len(ARMS)]
    for m in models:
        lines.append(f"| {m} | " + " | ".join(f"{v['per_reader_correct'][m][a]:.2f}"
                                               for a in ARMS) + " |")
    lines += [
        "",
        f"- Headroom (oracle − collapse): **{v['headroom']:+.3f}**",
        f"- Preserve − collapse: **{v['gain']:+.3f}** [{lo:+.3f}, {hi:+.3f}], "
        f"{v['share_of_headroom']:.0%} of headroom (needs ≥ 50%); improved for "
        f"{v['readers_improved']} of {len(models)} readers (needs ≥ 2)",
        f"- Preserve − keep_unmarked (does the contested mark add anything?): "
        f"{um:+.3f} [{ulo:+.3f}, {uhi:+.3f}]",
        f"- Arms above the ceiling: {v['arms_above_ceiling'] or 'none'}; baselines within "
        f"0.05 of the ceiling: {v['near_ceiling_baselines'] or 'none'}",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    configure_output()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pilot", action="store_true", help="seed 100, 3 faults, not counted")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--faults", type=int, default=12)
    p.add_argument("--models", nargs="*", default=list(MODELS))
    p.add_argument("--out-dir", default=str(ROOT / "research" / "results" / "h4c-live-retest"))
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)

    client = OllamaClient()
    try:
        available = client.available()
    except OllamaError as exc:
        print(exc, file=sys.stderr)
        return 2
    models = [OllamaClient.resolve(m, available) for m in args.models]
    if not all(models) or len(models) != 3:
        print(f"need three served models, got {models}", file=sys.stderr)
        return 2
    seeds = [100] if args.pilot else list(range(args.seeds))
    faults = 3 if args.pilot else args.faults
    out = Path(args.out_dir) / ("pilot" if args.pilot else "")
    out.mkdir(parents=True, exist_ok=True)
    embedder = OllamaEmbedder(client)

    trials: list[Trial] = []
    skipped, seconds = 0, 0.0
    usage: dict[str, float] = {}
    for seed in seeds:
        path = out / f"seed{seed}.json"
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            print(f"seed {seed}: checkpoint found, skipping", flush=True)
        else:
            before = client.usage()
            started = time.perf_counter()
            got, skip = run_seed(seed, faults, models, client, embedder, args.verbose)
            after = client.usage()
            raw = {"seed": seed, "skipped": skip, "seconds": time.perf_counter() - started,
                   "usage": {k: after[k] - before.get(k, 0) for k in after},
                   "trials": [asdict(t) for t in got]}
            path.write_text(json.dumps(raw, indent=1) + "\n", encoding="utf-8")
        trials += [Trial(**t) for t in raw["trials"]]
        skipped += raw["skipped"]
        seconds += raw["seconds"]
        for k, val in raw["usage"].items():
            usage[k] = usage.get(k, 0) + val
        print(f"seed {seed}: {len(raw['trials'])} reads, {raw['skipped']} skipped, "
              f"{raw['seconds']:.0f}s", flush=True)

    v = verdict(trials, models)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True, cwd=ROOT).stdout.strip()
    text = to_markdown(v, models, seeds, skipped, commit, usage, seconds)
    print(text)
    (out / "summary.json").write_text(json.dumps(
        {"seeds": seeds, "models": models, "commit": commit, "skipped": skipped,
         "usage": usage, "seconds": seconds, **v}, indent=2, default=str) + "\n",
        encoding="utf-8")
    (out / "summary.md").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
