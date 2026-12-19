"""`memorygovfabric chaos ...`: seeded sandbox resilience runs (checklist §8).

    memorygovfabric chaos list
    memorygovfabric chaos run --scenario stale_context --environment sandbox
    memorygovfabric chaos run --scenario my.json --environment sandbox --out report.json
    memorygovfabric chaos run --scenario copy_amplification --environment sandbox --weaken no_propagation

Exit status: 0 every invariant passed, 1 an invariant failed, 2 the scenario
or the environment was refused, 3 inconclusive (the oracle did not see the
fault in the baseline arm). The command never opens `--db`.
"""

from __future__ import annotations

__stability__ = "experimental"

import json
from pathlib import Path
from typing import Any


def add_parsers(add: Any) -> None:
    p = add("chaos", cmd_chaos,
            "Seeded resilience scenarios in a throwaway sandbox: ordinary retrieval, manual "
            "governance and MemoryGovFabric observe/enforce against one oracle (never opens --db)")
    p.add_argument("action", choices=["list", "run"], help="list the built-in scenarios, or run one")
    p.add_argument("--scenario", help="a built-in scenario kind, or a scenario JSON file")
    p.add_argument("--environment", help="must be 'sandbox'; nothing else is accepted")
    p.add_argument("--seed", type=int, help="override a built-in scenario's seed")
    p.add_argument("--weaken", help="remove one protection from the enforce arm, to check that "
                   "the scenario notices: gate_off, no_propagation, no_reverify, audit_optional")
    p.add_argument("--out", help="write the full JSON report here")


def cmd_chaos(fabric: Any, args: Any) -> int:
    from . import chaos

    if args.action == "list":
        for kind in chaos.KINDS:
            s = chaos.builtin(kind)
            print(f"{kind:20s} seed {s.seed}, {s.units} units, {s.steps} steps")
        return 0
    try:
        if not args.scenario:
            raise chaos.ScenarioError("missing_field", "--scenario is required")
        path = Path(args.scenario)
        if path.suffix == ".json" or path.exists():
            scenario = chaos.parse(path.read_text(encoding="utf-8"))
        else:
            scenario = chaos.builtin(args.scenario, seed=7 if args.seed is None else args.seed)
        report = chaos.run(scenario, environment=args.environment or "", weaken=args.weaken)
    except chaos.ScenarioError as exc:
        print(json.dumps({"refused": {"code": exc.code, "message": str(exc)}}))
        return chaos.EXIT_INVALID
    except OSError as exc:
        print(json.dumps({"refused": {"code": "unreadable", "message": str(exc)}}))
        return chaos.EXIT_INVALID
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, sort_keys=True, default=str),
                                  encoding="utf-8")
    print(f"scenario {scenario.name} ({scenario.kind}), seed {scenario.seed}, "
          f"digest {report['scenario_digest'][:16]}"
          + (f", weakened: {args.weaken}" if args.weaken else ""))
    print(f"{'arm':16s} {'actions':>7s} {'stale':>6s} {'blocked':>7s} {'false-blk':>9s} "
          f"{'unavail':>7s} {'complete':>8s} {'recovery':>10s}")
    for name, arm in report["arms"].items():
        rec = [r for r in arm["time_to_recovery_steps"] if r is not None]
        complete = arm["correction_completeness"]
        print(f"{name:16s} {arm['actions']:7d} {arm['stale_executed']:6d} {arm['blocked']:7d} "
              f"{arm['false_blocks']:9d} {arm['unavailable']:7d} "
              f"{'-' if complete is None else f'{complete:.2f}':>8s} "
              f"{(str(max(rec)) + ' steps') if rec else '-':>10s}")
    for check in report["invariants"]:
        print(f"  {check['verdict']:12s} {check['invariant']}: {check['detail']}")
    print(f"verdict: {report['verdict']}  (no overall safety score; see each invariant)")
    print(f"reproduce: {report['reproduce']}")
    return chaos.exit_code(report)
