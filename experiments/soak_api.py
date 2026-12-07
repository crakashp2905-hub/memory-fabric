"""Soak: one `agent-api` process under steady load for a fixed duration.

P12b measures throughput and latency for a fixed number of requests, as one
total per run. A total cannot show drift. This holds the same workload (30%
remember, 50% recall, 20% fetch then verify; rate limiting off) for a set
duration and reports it in time windows, so a slow leak or a latency climb as
the log grows shows up as a trend rather than vanishing into an average.

Per window: successful operations, throughput, p50 / p99 latency, errors,
server RSS and the size of the SQLite store.

    python -m experiments.soak_api                         # 10 min, writes the result
    python -m experiments.soak_api --minutes 1 --no-write  # smoke run

Not pre-registered: an operational measurement on this machine, like P12b.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from experiments.p12b_api_load import (
    CLI, ROOT, TOPICS, create_seed_database, free_port, post, subprocess_env,
)


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def worker(port: int, bearer: str, seed: int, stop: threading.Event,
           out: list[tuple[float, str, float, int]], read_only: bool = False) -> None:
    """The P12b mix, until told to stop. Each record: (t, op, ms, status).

    `read_only` drops `remember`, so the store does not grow: the control that
    separates memory held for new data from memory that leaks."""
    rng = random.Random(seed)
    seen: list[str] = []
    i = 0
    while not stop.is_set():
        roll = rng.random()
        topic = rng.choice(TOPICS)
        started = time.perf_counter()
        if roll < 0.3 and not read_only:
            op = "remember"
            status, _ = post(port, "remember", {
                "content": f"{topic} unit {rng.randrange(100)} at site {seed}: "
                           f"observation {i} on the {topic} seal"}, bearer)
        elif roll < 0.8 or not seen:
            op = "recall"
            status, body = post(port, "recall", {"query": f"{topic} seal site", "k": 5}, bearer)
            seen = (seen + [m["memory_id"] for m in body.get("memories", [])])[-200:]
        else:
            op = "fetch+verify"
            memory_id = rng.choice(seen)
            status, _ = post(port, "fetch", {"memory_id": memory_id}, bearer)
            if status == 200:
                status, _ = post(port, "verify", {"memory_id": memory_id}, bearer)
        out.append((time.perf_counter(), op, (time.perf_counter() - started) * 1000.0, status))
        i += 1


def summarise_windows(records: list[tuple[float, str, float, int]], started: float,
                      window_s: float,
                      samples: list[tuple[float, int | None, int]]) -> list[dict[str, Any]]:
    """Group records and resource samples into consecutive windows."""
    if not records:
        return []
    last = max(r[0] for r in records)
    count = max(1, int((last - started) // window_s) + 1)
    rows = []
    for w in range(count):
        lo, hi = started + w * window_s, started + (w + 1) * window_s
        inside = [r for r in records if lo <= r[0] < hi]
        ok = [r[2] for r in inside if r[3] == 200]
        errors = sum(1 for r in inside if r[3] != 200)
        window_samples = [s for s in samples if lo <= s[0] < hi]
        rss = [s[1] for s in window_samples if s[1] is not None]
        db = [s[2] for s in window_samples]
        rows.append({
            "window": w + 1,
            "ok": len(ok),
            "errors": errors,
            "ops_per_s": round(len(ok) / window_s, 1),
            "p50_ms": round(_pct(ok, 0.50), 1),
            "p99_ms": round(_pct(ok, 0.99), 1),
            "rss_mib": round(max(rss) / 2**20, 1) if rss else None,
            "db_mib": round(max(db) / 2**20, 2) if db else None,
        })
    return rows


def run(minutes: float, agents: int, window_s: float,
        read_only: bool = False) -> dict[str, Any]:
    try:
        import psutil
    except ImportError:
        psutil = None
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "soak.db")
        create_seed_database(db)
        agents_file = os.path.join(tmp, "agents")
        with open(agents_file, "w") as fh:
            for n in range(agents):
                fh.write(f"ag_{n}:tn_default:{secrets.token_hex(32)}\n")
        port = free_port()
        server = subprocess.Popen(
            CLI + ["--db", db, "agent-api", "--agents-file", agents_file,
                   "--port", str(port), "--rate-limit", "0"],
            cwd=ROOT, env=subprocess_env(), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 30
            while time.time() < deadline:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=1)
                    break
                except Exception:  # noqa: BLE001 - polling a server that is starting
                    time.sleep(0.2)
            bearers = []
            for n in range(agents):
                issued = subprocess.run(
                    CLI + ["--db", db, "agent-api-issue", "--agents-file", agents_file,
                           "--agent", f"ag_{n}", "--ttl", str(int(minutes * 60) + 3600)],
                    capture_output=True, text=True, cwd=ROOT, env=subprocess_env())
                if issued.returncode != 0 or not issued.stdout.strip():
                    raise RuntimeError(f"credential issuance failed for ag_{n}: {issued.stderr}")
                bearers.append(issued.stdout.strip().splitlines()[-1])
            process = psutil.Process(server.pid) if psutil is not None else None
            stop = threading.Event()
            records: list[tuple[float, str, float, int]] = []
            samples: list[tuple[float, int | None, int]] = []

            def sample() -> None:
                while not stop.wait(1.0):
                    try:
                        rss = process.memory_info().rss if process is not None else None
                    except Exception:  # noqa: BLE001 - the server may be exiting
                        rss = None
                    size = sum(os.path.getsize(p) for p in Path(tmp).glob("soak.db*"))
                    samples.append((time.perf_counter(), rss, size))

            started = time.perf_counter()
            threads = [threading.Thread(target=worker, args=(port, bearers[n], n, stop, records, read_only))
                       for n in range(agents)]
            threads.append(threading.Thread(target=sample))
            for t in threads:
                t.start()
            time.sleep(minutes * 60)
            stop.set()
            for t in threads:
                t.join()
        finally:
            server.terminate()
            server.wait(timeout=30)
    windows = summarise_windows(records, started, window_s, samples)
    # The last window is cut short by the stop and would understate throughput.
    if len(windows) > 1:
        windows = windows[:-1]
    ok_ms = [r[2] for r in records if r[3] == 200]
    return {
        "minutes": minutes, "agents": agents, "window_s": window_s, "read_only": read_only,
        "ok": len(ok_ms), "errors": sum(1 for r in records if r[3] != 200),
        "p50_ms": round(_pct(ok_ms, 0.5), 1), "p99_ms": round(_pct(ok_ms, 0.99), 1),
        "windows": windows,
    }


def to_markdown(result: dict[str, Any], commit: str, machine: str) -> str:
    stem = "soak-api-read-only" if result.get("read_only") else "soak-api"
    w = result["windows"]
    first, last = w[0], w[-1]
    rss_values = [x["rss_mib"] for x in w if x["rss_mib"] is not None]
    lines = [
        "# Soak — one agent-api process under steady load",
        "",
        f"Produced by `python -m experiments.soak_api --minutes {result['minutes']:g}"
        + (" --read-only" if result.get("read_only") else "")
        + f"` at commit `{commit}`; raw numbers in [{stem}.json]({stem}.json). Machine: {machine}. "
        f"{result['agents']} agents as client threads against one `agent-api` server on a "
        "SQLite store seeded with 200 memories, rate limiting off, "
        + ("the P12b mix with `remember` removed so the store does not grow "
           "(recall and fetch then verify only). "
           if result.get("read_only") else
           "the P12b mix (30% remember, 50% recall, 20% fetch then verify). ")
        + "An operational "
        "measurement, not pre-registered.",
        "",
        f"Overall: {result['ok']} successful operations, {result['errors']} errors, "
        f"p50 {result['p50_ms']} ms, p99 {result['p99_ms']} ms.",
        "",
        f"| window ({result['window_s']:g} s) | ok | errors | ops/s | p50 ms | p99 ms "
        "| server RSS MiB | store MiB |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for x in w:
        lines.append(f"| {x['window']} | {x['ok']} | {x['errors']} | {x['ops_per_s']} | "
                     f"{x['p50_ms']} | {x['p99_ms']} | {x['rss_mib']} | {x['db_mib']} |")
    lines += [
        "",
        f"**First window to last:** throughput {first['ops_per_s']} → {last['ops_per_s']} ops/s, "
        f"p99 {first['p99_ms']} → {last['p99_ms']} ms, server RSS "
        f"{first['rss_mib']} → {last['rss_mib']} MiB"
        + (f" (peak {max(rss_values)} MiB)" if rss_values else "")
        + f", store {first['db_mib']} → {last['db_mib']} MiB.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--minutes", type=float, default=10.0)
    p.add_argument("--agents", type=int, default=10)
    p.add_argument("--window", type=float, default=60.0, help="window length in seconds")
    p.add_argument("--no-write", action="store_true", help="print only")
    p.add_argument("--read-only", action="store_true",
                   help="recall and fetch+verify only: the no-growth control")
    args = p.parse_args(argv)
    if args.minutes <= 0 or args.agents < 1 or args.window <= 0:
        p.error("minutes, agents and window must be positive")
    result = run(args.minutes, args.agents, args.window, args.read_only)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True, cwd=ROOT).stdout.strip()
    machine = (f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, "
               f"Python {platform.python_version()}")
    text = to_markdown(result, commit, machine)
    print(text)
    if not args.no_write:
        out = ROOT / "research" / "results"
        stem = "soak-api-read-only" if args.read_only else "soak-api"
        (out / f"{stem}.json").write_text(
            json.dumps({"commit": commit, "machine": machine, **result}, indent=2) + "\n",
            encoding="utf-8")
        (out / f"{stem}.md").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
