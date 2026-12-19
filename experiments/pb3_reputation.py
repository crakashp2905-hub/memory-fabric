"""PB3, live: does weighting imports by sender reputation beat uniform weighting?

Pre-registration: docs/research/prereg/pb3-reputation-live.md. Thresholds are read
from there and not from this file's defaults; the verdict function below is a
transcription of its §5.

Four arms on the Phase B harness: `isolated`, `share_all` (uniform),
`oracle_share` (ceiling) and `share_all_reputation`. Per seed they run in that
order, so the baseline and ceiling are measured before the method (8d).

Each finished seed is checkpointed to `<out-dir>/<model>-seed<N>.json`. A rerun
resumes from the checkpoints, so a container restart costs one seed, not the
run.

    python -m experiments.pb3_reputation --pilot          # seed 100, 6 rounds, not counted
    python -m experiments.pb3_reputation                  # qwen2.5:3b, seeds 0-4
    python -m experiments.pb3_reputation --model llama3.1:8b   # secondary
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from memorygovfabric.adapters.ollama import OllamaClient, OllamaEmbedder, OllamaError
from memorygovfabric.cli import configure_output

from . import stats
from .phase_b import AGENTS, BArm, BDecision, _round, run_seed

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("isolated", "share_all", "oracle_share", "share_all_reputation")
HEADROOM_FLOOR = 0.02
SHARE_OF_HEADROOM = 0.25
MIN_IMPORTS_PER_PAIR = 10


def _slug(model: str) -> str:
    return model.replace(":", "-").replace("/", "-")


def save_seed(path: Path, model: str, seed: int, rounds: int,
              cells: dict[str, BArm], usage: dict[str, float], seconds: float) -> None:
    payload = {
        "model": model, "seed": seed, "rounds": rounds, "seconds": seconds,
        "usage": usage,
        "arms": {arm: {"imports": c.imports, "imports_wrong": c.imports_wrong,
                       "gated": c.gated, "gated_correct": c.gated_correct,
                       "decisions": [asdict(d) for d in c.decisions]}
                 for arm, c in cells.items()},
    }
    path.write_text(json.dumps(_round(payload), indent=1) + "\n", encoding="utf-8")


def load_seed(path: Path) -> dict[str, BArm]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for arm, cell in raw["arms"].items():
        b = BArm(arm, imports=cell["imports"], imports_wrong=cell["imports_wrong"],
                 gated=cell["gated"], gated_correct=cell["gated_correct"])
        b.decisions = [BDecision(**d) for d in cell["decisions"]]
        out[arm] = b
    return out


def _paired(a: BArm, b: BArm) -> list[float]:
    """a - b on success, paired by (seed, round, agent)."""
    key = lambda d: (d.seed, d.round_index, d.agent)  # noqa: E731
    bmap = {key(d): d for d in b.decisions}
    return [float(d.success) - float(bmap[key(d)].success)
            for d in a.decisions if key(d) in bmap]


def verdict(pooled: dict[str, BArm], seeds: int) -> dict[str, Any]:
    """§5 of the registration, and nothing else."""
    s = {arm: stats.mean(c.success()) for arm, c in pooled.items()}
    base, ceil = s["share_all"], s["oracle_share"]
    headroom = ceil - base
    diffs = _paired(pooled["share_all_reputation"], pooled["share_all"])
    low, high = stats.bootstrap_ci(diffs)
    gain = stats.mean(diffs)
    share = gain / headroom if headroom > 0 else float("nan")
    worst = {arm: min(c.per_agent().values()) for arm, c in pooled.items()}
    per_pair = pooled["share_all"].imports / (seeds * len(AGENTS) * (len(AGENTS) - 1))

    above = {}
    oracle_dec = pooled["oracle_share"]
    for arm in ARMS:
        if arm == "oracle_share":
            continue
        d = _paired(pooled[arm], oracle_dec)
        lo, _ = stats.bootstrap_ci(d)
        if lo > 0:
            above[arm] = round(stats.mean(d), 4)

    if above:
        outcome = "WITHHELD (an arm beat the ceiling)"
    elif per_pair < MIN_IMPORTS_PER_PAIR:
        outcome = "INCONCLUSIVE (data)"
    elif headroom <= HEADROOM_FLOOR:
        outcome = "ABANDONED (no headroom)"
    elif (gain >= SHARE_OF_HEADROOM * headroom and low > 0
          and worst["share_all_reputation"] >= worst["share_all"]):
        outcome = "SUPPORTED"
    else:
        outcome = "NOT SUPPORTED"
    return {
        "outcome": outcome, "success": s, "headroom": headroom,
        "gain": gain, "gain_ci": [low, high], "share_of_headroom": share,
        "worst_agent": worst, "imports_per_pair": per_pair,
        "arms_above_ceiling": above,
        "negative_transfer": {a: stats.mean(c.negative_transfer()) for a, c in pooled.items()},
        "gated": pooled["share_all_reputation"].gated,
        "gated_correct": pooled["share_all_reputation"].gated_correct,
        "n": {a: len(c.decisions) for a, c in pooled.items()},
    }


def to_markdown(v: dict[str, Any], model: str, seeds: list[int], rounds: int,
                commit: str, usage: dict[str, float], seconds: float) -> str:
    lines = [
        f"## {model}",
        "",
        f"Seeds {seeds[0]}–{seeds[-1]}, {rounds} rounds, 4 agents; commit `{commit}`. "
        f"{usage.get('calls', 0):.0f} model calls, {usage.get('tokens', 0):.0f} tokens, "
        f"{seconds / 3600:.1f} h of model time.",
        "",
        f"**Outcome: {v['outcome']}**",
        "",
        "| arm | success | negative transfer | worst agent | n |",
        "|---|---|---|---|---|",
    ]
    for arm in ARMS:
        lines.append(f"| `{arm}` | {v['success'][arm]:.3f} | {v['negative_transfer'][arm]:.3f} "
                     f"| {v['worst_agent'][arm]:.3f} | {v['n'][arm]} |")
    lo, hi = v["gain_ci"]
    lines += [
        "",
        f"- Headroom (oracle − uniform): **{v['headroom']:+.3f}**",
        f"- Reputation − uniform: **{v['gain']:+.3f}** [{lo:+.3f}, {hi:+.3f}], "
        f"{v['share_of_headroom']:.0%} of headroom (needs ≥ 25%, interval above zero)",
        f"- Imports per sender pair under `share_all`: {v['imports_per_pair']:.1f} (needs ≥ 10)",
        f"- Gated by reputation: {v['gated']} imports, of which {v['gated_correct']} "
        "were correct for the recipient everywhere (collateral)",
        f"- Arms above the ceiling: {v['arms_above_ceiling'] or 'none'}",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    configure_output()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--model", default="qwen2.5:3b")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--rounds", type=int, default=12)
    p.add_argument("--pilot", action="store_true", help="seed 100, 6 rounds, not counted")
    p.add_argument("--out-dir", default=str(ROOT / "research" / "results" / "pb3-reputation-live"))
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)

    client = OllamaClient()
    try:
        model = OllamaClient.resolve(args.model, client.available())
    except OllamaError as exc:
        print(exc, file=sys.stderr)
        return 2
    if not model:
        print(f"{args.model} is not served", file=sys.stderr)
        return 2
    seeds = [100] if args.pilot else list(range(args.seeds))
    rounds = 6 if args.pilot else args.rounds
    out = Path(args.out_dir) / ("pilot" if args.pilot else "")
    out.mkdir(parents=True, exist_ok=True)
    embedder = OllamaEmbedder(client)

    pooled = {arm: BArm(arm) for arm in ARMS}
    usage_total: dict[str, float] = {}
    seconds_total = 0.0
    for seed in seeds:
        path = out / f"{_slug(model)}-seed{seed}.json"
        if path.exists():
            print(f"seed {seed}: checkpoint found, skipping", flush=True)
            raw = json.loads(path.read_text(encoding="utf-8"))
            cells = load_seed(path)
            usage, secs = raw["usage"], raw["seconds"]
        else:
            before = client.usage()
            started = time.perf_counter()
            cells = run_seed(seed, client, embedder, model, ARMS, rounds, args.verbose)
            secs = time.perf_counter() - started
            after = client.usage()
            usage = {k: after.get(k, 0) - before.get(k, 0) for k in after}
            save_seed(path, model, seed, rounds, cells, usage, secs)
        for arm, cell in cells.items():
            pooled[arm].decisions.extend(cell.decisions)
            pooled[arm].imports += cell.imports
            pooled[arm].imports_wrong += cell.imports_wrong
            pooled[arm].gated += cell.gated
            pooled[arm].gated_correct += cell.gated_correct
        for k, v in usage.items():
            usage_total[k] = usage_total.get(k, 0) + v
        seconds_total += secs

    v = verdict(pooled, len(seeds))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True, cwd=ROOT).stdout.strip()
    text = to_markdown(v, model, seeds, rounds, commit, usage_total, seconds_total)
    print(text)
    (out / f"{_slug(model)}-summary.json").write_text(
        json.dumps(_round({"model": model, "seeds": seeds, "rounds": rounds,
                           "commit": commit, "usage": usage_total,
                           "seconds": seconds_total, **v}), indent=2) + "\n",
        encoding="utf-8")
    (out / f"{_slug(model)}-summary.md").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
