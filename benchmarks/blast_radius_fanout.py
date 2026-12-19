"""Blast-radius traversal latency and memory under large fan-out (checklist CP04-11).

    python -m benchmarks.blast_radius_fanout

A synthetic graph per size: one root with fan-out F per level until the edge
count is reached, plus 5% random cross-links (diamonds and cycles). Each size
runs in a fresh subprocess so its peak RSS is its own, and traverses three
ways: under the default node budget (which truncates, visibly), under the hard
maximum, and with an over-limit budget, which must be refused rather than run.
One host; a local measurement, not a capacity guarantee.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from benchmarks.manifest import capture_environment, head

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research" / "results" / "cp04-blast-radius-fanout.json"
SIZES = (10_000, 100_000, 1_000_000)
FANOUT = 20
SEED = 9191
REPEATS = 3


def _child(edges_n: int, seed: int, repeats: int) -> None:
    import resource

    from memorygovfabric.blast_radius import (DEFAULT_MAX_NODES, HARD_MAX_NODES, PROVEN,
                                            BlastGraph, Edge, NodeRef, TraversalRefused)

    rng = random.Random(seed)
    node = [NodeRef("s", "t", "memory", f"m{i}") for i in range(edges_n + 1)]
    g = BlastGraph()
    built = time.perf_counter()
    nxt = 1
    for parent in range(edges_n + 1):
        for _ in range(FANOUT):
            if nxt > edges_n:
                break
            g.add(Edge(node[parent], node[nxt], "derivation", PROVEN))
            nxt += 1
        if nxt > edges_n:
            break
    for _ in range(edges_n // 20):
        g.add(Edge(node[rng.randrange(edges_n)], node[rng.randrange(edges_n)], "derivation",
                   PROVEN))
    build_s = time.perf_counter() - built
    out: dict[str, Any] = {"edges": len(g.edges), "build_s": build_s}
    for label, budget in (("default_budget", DEFAULT_MAX_NODES), ("hard_max", HARD_MAX_NODES)):
        times, last = [], None
        for _ in range(repeats):
            last = g.traverse(node[0], max_nodes=budget, max_depth=10_000)
            times.append(last.elapsed_ms)
        assert last is not None
        out[label] = {"max_nodes": budget, "elapsed_ms": times,
                      "elapsed_ms_median": statistics.median(times),
                      "visited": len(last.nodes), "truncated": last.truncated,
                      "cycle_edges": len(last.cycle_edges)}
    try:
        g.traverse(node[0], max_nodes=HARD_MAX_NODES + 1)
        out["over_limit"] = "ran (unexpected)"
    except TraversalRefused:
        out["over_limit"] = "refused"
    out["peak_rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(json.dumps(out))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=list(SIZES))
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--child", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        _child(args.child, args.seed, args.repeats)
        return 0
    rows = []
    for n in args.sizes:
        done = subprocess.run([sys.executable, "-m", "benchmarks.blast_radius_fanout",
                               "--child", str(n), "--seed", str(args.seed),
                               "--repeats", str(args.repeats)],
                              capture_output=True, text=True, cwd=ROOT, check=True)
        row = {"target_edges": n, **json.loads(done.stdout.strip().splitlines()[-1])}
        rows.append(row)
        print(f"{n:>9,} edges  default {row['default_budget']['elapsed_ms_median']:8.1f} ms "
              f"({row['default_budget']['visited']} nodes, {row['default_budget']['truncated'] or 'complete'})  "
              f"hard max {row['hard_max']['elapsed_ms_median']:8.1f} ms "
              f"({row['hard_max']['visited']} nodes, {row['hard_max']['truncated'] or 'complete'})  "
              f"RSS {row['peak_rss_mb']:.0f} MB  over-limit {row['over_limit']}", flush=True)
    result = {"experiment_id": "cp04-blast-radius-fanout", "commit": head(), "seed": args.seed,
              "config": {"sizes": list(args.sizes), "fanout": FANOUT, "cross_links": 0.05,
                         "repeats": args.repeats},
              "environment": capture_environment(), "rows": rows,
              "caveat": "one host; a local measurement, not a capacity guarantee"}
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
