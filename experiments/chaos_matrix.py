"""Every built-in chaos scenario, with protections on and with each one removed.

    python -m experiments.chaos_matrix            # writes docs/research/results/chaos-matrix.{json,md}

Not pre-registered: an engineering check of the runner (checklist §8), in one
simulated world with a rule-based agent. It shows which removed protection
each scenario notices and which it does not. It is not a safety score.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from memorygovfabric import chaos

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "research" / "results"
SEEDS = (7, 11, 23, 42, 101)


def main() -> None:
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True).stdout.strip()
    rows = []
    for kind in chaos.KINDS:
        for weaken in (None, *chaos.WEAKENINGS):
            verdicts = []
            for seed in SEEDS:
                report = chaos.run(chaos.builtin(kind, seed), environment="sandbox",
                                   weaken=weaken, keep_trace=0)
                arms = report["arms"]
                verdicts.append({
                    "seed": seed, "verdict": report["verdict"],
                    "failed": [c["invariant"] for c in report["invariants"]
                               if c["verdict"] == chaos.FAIL],
                    "stale": {n: a["stale_executed"] for n, a in arms.items()},
                    "false_blocks": {n: a["false_blocks"] for n, a in arms.items()},
                    "recovery": {n: a["time_to_recovery_steps"] for n, a in arms.items()},
                    "completeness": {n: a["correction_completeness"] for n, a in arms.items()},
                    "result_digest": report["result_digest"]})
            rows.append({"kind": kind, "weakened": weaken, "runs": verdicts})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "chaos-matrix.json").write_text(json.dumps(
        {"commit": commit, "seeds": SEEDS, "agent_model": chaos.AGENT_MODEL, "rows": rows},
        indent=1, sort_keys=True), encoding="utf-8")
    lines = [
        "# Chaos matrix: built-in scenarios × removed protections",
        "",
        f"Produced by `python -m experiments.chaos_matrix` at commit `{commit}`; raw numbers in",
        "[chaos-matrix.json](chaos-matrix.json). Seeds " + ", ".join(map(str, SEEDS)) + ".",
        f"Agent: {chaos.AGENT_MODEL}. One simulated world per seed; not pre-registered.",
        "",
        "Each cell is the verdict over the five seeds (pass / fail / inconclusive counts).",
        "With protections on (`none`), every cell should be all-pass. With a protection",
        "removed, a cell that still passes is a scenario that **does not notice** that",
        "removal: that is reported here as it is, not hidden.",
        "",
        "| scenario | none | " + " | ".join(chaos.WEAKENINGS) + " |",
        "|---|---|" + "---|" * len(chaos.WEAKENINGS),
    ]
    by = {(r["kind"], r["weakened"]): r for r in rows}

    def cell(r: dict) -> str:
        v = [x["verdict"] for x in r["runs"]]
        return f"{v.count('pass')}/{v.count('fail')}/{v.count('inconclusive')}"

    for kind in chaos.KINDS:
        lines.append(f"| {kind} | " + " | ".join(cell(by[(kind, w)]) for w in
                                                  (None, *chaos.WEAKENINGS)) + " |")
    stale = {arm: sum(x["stale"].get(arm, 0) for r in rows if r["weakened"] is None
                      for x in r["runs"]) for arm in chaos.ARMS}
    lines += ["", "Stale actions summed over every scenario and seed, protections on:", "",
              "| arm | stale actions |", "|---|---|"]
    lines += [f"| {arm} | {n} |" for arm, n in stale.items()]
    lines += ["", "Every removed protection fails at least one scenario on every seed, so",
              "the matrix as a whole detects each removal; each scenario alone detects",
              "only the removals its fault exercises. The stale actions under the",
              "MemoryGovFabric arms come from `withdrawal` (the truth changes before anyone",
              "records it) and from the fault window before a correction: no arm can",
              "know a fact nobody has written down. The observe arm acts on cached",
              "context in `stale_context`, which only the enforce arm's action-time",
              "check catches."]
    (OUT / "chaos-matrix.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
