"""Memory Health Scanner throughput at 10k / 100k / 1M records (checklist CP03-13).

    python -m benchmarks.scanner_throughput                  # 10k, 100k, 1M; three repeats each
    python -m benchmarks.scanner_throughput --sizes 10000    # one size
    python -m benchmarks.scanner_throughput --providers sqlite jsonl postgres \
        --postgres-url postgresql://...                       # provider overhead

Each size is a synthetic table (SQLite, JSONL or PostgreSQL) built from one seeded RNG: provenance on
most rows, some withdrawn parents with derived children, some duplicates and
same-subject claims, so the cross-record rules have real work to do. Each scan
runs in a fresh subprocess, so its peak RSS is that scan's alone. The scan is
the product path (`open_adapter("sqlite", ...)` then `scan(...)`), with every
rule enabled and the checkpoint off.

It reports wall time, records per second and peak RSS on this host. It is a
local measurement on one machine, not a capacity guarantee for any other.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator

from benchmarks.manifest import capture_environment, head

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research" / "results" / "cp03-scanner-throughput.json"
SIZES = (10_000, 100_000, 1_000_000)
SEED = 4242
REPEATS = 3
NOW_MS = 1_796_000_000_000
COLUMNS = ("id", "rev", "tenant", "text", "agent", "origin", "status", "created_at",
           "updated_at", "derived_from")
MAPPING = {"fields": {"external_id": "id", "revision": "rev", "tenant": "tenant",
                      "content": "text", "created_by": "agent", "source": "origin",
                      "state": "status", "created_at": "created_at",
                      "updated_at": "updated_at", "parents": "derived_from"},
           "namespace": "bench"}


def generate(n: int, seed: int) -> Iterator[tuple[Any, ...]]:
    """n synthetic rows from one seeded RNG, in COLUMNS order."""
    rng = random.Random(seed)
    withdrawn: list[str] = []
    for i in range(n):
        rid = f"m{i:08d}"
        roll = rng.random()
        status = ("quarantined" if roll < 0.01 else "deprecated" if roll < 0.03
                  else "candidate" if roll < 0.10 else "active")
        parents: list[str] = []
        if withdrawn and rng.random() < 0.02:
            parents = [rng.choice(withdrawn)]
        elif i and rng.random() < 0.05:
            parents = [f"m{rng.randrange(i):08d}"]
        subject = rng.randrange(max(1, n // 20))
        text = (f"Line L{subject} pump pressure is set to {rng.randrange(2, 9)} bar"
                if rng.random() < 0.3 else
                f"Note {i}: inspection of asset A{rng.randrange(n)} was completed on schedule.")
        agent = f"agent-{rng.randrange(25)}" if rng.random() > 0.01 else None
        created = NOW_MS - rng.randrange(1, 400) * 86_400_000
        if status in ("quarantined", "deprecated"):
            withdrawn.append(rid)
        yield (rid, "1", f"tn-{rng.randrange(3)}", text, agent, "episode" if agent else None,
               status, created, created + 1000, json.dumps(parents))


def _batches(rows: Iterator[tuple[Any, ...]], h: Any, size: int = 10_000
             ) -> Iterator[list[tuple[Any, ...]]]:
    batch: list[tuple[Any, ...]] = []
    for row in rows:
        h.update(json.dumps(row).encode())
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def build(provider: str, target: str, n: int, seed: int) -> str:
    """Write n rows for `provider` at `target`; return the digest of the rows written.
    The digest is over the generated rows, so it is the same for every provider."""
    h = hashlib.sha256()
    rows = generate(n, seed)
    if provider == "sqlite":
        con = sqlite3.connect(target)
        con.execute(f"CREATE TABLE memories ({', '.join(COLUMNS)})")
        for batch in _batches(rows, h):
            con.executemany(f"INSERT INTO memories VALUES ({','.join('?' * len(COLUMNS))})",
                            batch)
        con.commit()
        con.close()
    elif provider == "jsonl":
        with open(target, "w", encoding="utf-8") as fh:
            for batch in _batches(rows, h):
                fh.writelines(json.dumps(dict(zip(COLUMNS, r))) + "\n" for r in batch)
    elif provider == "postgres":
        import psycopg  # type: ignore[import-not-found]
        with psycopg.connect(target, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS mf_bench_memories")
            conn.execute(f"CREATE TABLE mf_bench_memories ({', '.join(c + ' text' for c in COLUMNS)})")
            with conn.cursor() as cur, cur.copy(
                    f"COPY mf_bench_memories ({', '.join(COLUMNS)}) FROM STDIN") as copy:
                for batch in _batches(rows, h):
                    for r in batch:
                        copy.write_row([None if v is None else str(v) for v in r])
    else:
        raise ValueError(provider)
    return h.hexdigest()


TABLES = {"sqlite": "memories", "jsonl": None, "postgres": "mf_bench_memories"}


def _child(provider: str, source: str, mapping: str, spill: str = "-") -> None:
    import resource

    from memorygovfabric.scanner import open_adapter, scan
    with open(mapping, encoding="utf-8") as fh:
        m = json.load(fh)
    # The benchmark builds its table as the owner, so it accepts that credential
    # explicitly; a real scan is refused one that can write.
    adapter = open_adapter(provider, source, mapping=m, table=TABLES[provider],
                           allow_write_credential=provider == "postgres")
    started = time.perf_counter()
    try:
        report = scan(adapter, now_ms=NOW_MS,
                      spill=None if spill == "-" else spill).to_json()
    finally:
        adapter.close()
    wall = time.perf_counter() - started
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    findings: dict[str, int] = {}
    for f in report["findings"]:
        findings[f["rule"]] = findings.get(f["rule"], 0) + 1
    print(json.dumps({"wall_s": wall, "peak_rss_mb": rss_kb / 1024,
                      "status": report["completeness"]["status"],
                      "records_read": report["completeness"]["records_read"],
                      "findings_by_rule": findings}))


def run(sizes: tuple[int, ...], providers: tuple[str, ...], repeats: int, seed: int,
        postgres_url: str | None, out: Path, resume: bool = False,
        spill: bool = False) -> dict[str, Any]:
    """Write `out` after every row, so a crash keeps what finished. With `resume`,
    rows already in `out` from the same commit, seed and repeats are kept, not rerun."""
    result: dict[str, Any] = {
        "experiment_id": "cp03-scanner-throughput" + ("-spill" if spill else ""),
        "commit": head(), "seed": seed,
        "config": {"sizes": list(sizes), "providers": list(providers), "repeats": repeats,
                   "checkpoint": False, "rules": "all", "spill": spill,
                   "postgres": "local server on the same host" if postgres_url else None},
        "environment": capture_environment(), "rows": [],
        "caveat": "one host; a local measurement, not a capacity guarantee"}
    if resume and out.exists():
        old = json.loads(out.read_text(encoding="utf-8"))
        if (old.get("commit"), old.get("seed"), old["config"].get("repeats")) == (
                result["commit"], seed, repeats):
            result["rows"] = [r for r in old["rows"] if r["provider"] in providers
                              and r["records"] in sizes]
    done_keys = {(r["provider"], r["records"]) for r in result["rows"]}
    rows: list[dict[str, Any]] = result["rows"]
    with tempfile.TemporaryDirectory() as tmp:
        mapping = Path(tmp) / "mapping.json"
        mapping.write_text(json.dumps(MAPPING), encoding="utf-8")
        for provider in providers:
            for n in sizes:
                if (provider, n) in done_keys:
                    continue
                if provider == "postgres":
                    if not postgres_url:
                        raise SystemExit("--providers postgres needs --postgres-url")
                    source = postgres_url
                else:
                    source = str(Path(tmp) / f"bench-{n}.{'db' if provider == 'sqlite' else 'jsonl'}")
                built = time.perf_counter()
                digest = build(provider, source, n, seed)
                build_s = time.perf_counter() - built
                runs = []
                for _ in range(repeats):
                    done = subprocess.run(
                        [sys.executable, "-m", "benchmarks.scanner_throughput", "--child",
                         provider, source, str(mapping),
                         str(Path(tmp) / "spill") if spill else "-"],
                        capture_output=True, text=True, cwd=ROOT, check=True)
                    runs.append(json.loads(done.stdout.strip().splitlines()[-1]))
                walls = [r["wall_s"] for r in runs]
                median = statistics.median(walls)
                rows.append({"provider": provider, "records": n, "dataset_digest": digest,
                             "build_s": round(build_s, 2),
                             "source_bytes": (os.path.getsize(source)
                                              if provider != "postgres" else None),
                             "repeats": repeats, "wall_s": [round(w, 2) for w in walls],
                             "wall_s_median": round(median, 2),
                             "records_per_s_median": round(n / median),
                             "peak_rss_mb_max": round(max(r["peak_rss_mb"] for r in runs), 1),
                             "status": sorted({r["status"] for r in runs}),
                             "records_read": sorted({r["records_read"] for r in runs}),
                             "findings_by_rule": runs[-1]["findings_by_rule"]})
                if provider != "postgres":
                    os.unlink(source)
                rows.sort(key=lambda r: (providers.index(r["provider"]), r["records"]))
                out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
                print(f"{provider:>8} {n:>9,} records  median {median:7.2f}s  "
                      f"{n / median:>9,.0f} rec/s  peak RSS {rows[-1]['peak_rss_mb_max']:.0f} MB",
                      flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=list(SIZES))
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--providers", nargs="+", default=["sqlite"],
                        choices=sorted(TABLES))
    parser.add_argument("--postgres-url", default=os.environ.get("MF_BENCH_POSTGRES_URL"))
    parser.add_argument("--resume", action="store_true",
                        help="keep rows already in --out from this commit and seed")
    parser.add_argument("--spill", action="store_true",
                        help="scan with the cross-record index on disk (scan(spill=...))")
    parser.add_argument("--child", nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        _child(*args.child)
        return 0
    run(tuple(args.sizes), tuple(args.providers), args.repeats, args.seed, args.postgres_url,
        args.out, resume=args.resume, spill=args.spill)
    print(f"wrote {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
