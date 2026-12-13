# Gateway latency

What the Memory Security Gateway ([GATEWAY.md](GATEWAY.md)) adds to each
operation. **One host, a local server, 500 operations per arm and
kind; a local measurement, not a capacity guarantee.**

- Command: `python -m benchmarks.gateway_latency --provider qdrant -n 500 --seed 0`,
  then the same with `--provider local`
- Commit: `47bceea88e6e1b12fed9a8ecaaaa0f307e95fc0d`. The worktree's code was unchanged;
  the run records `tree_dirty: true` only because the benchmarks' own output
  files (`cp04-…json`, `cp06-…json`) were untracked in it.
- Qdrant 1.15.1 on the same host; Python 3.13.18
- Raw results: [cp06-gateway-latency.json](../research/results/cp06-gateway-latency.json)

The three arms do the same work on the same seeded workload:

- **direct**: the client calls the provider. No governance.
- **inline**: the matched hand-governed baseline. The client records each
  write in the ledger and checks each hit's ledger version and lifecycle
  itself, with no outbox, idempotency or audit.
- **gateway**: `MemoryGateway` in `enforce` mode.

## Qdrant 1.15.1

| arm | operation | p50 | p95 | p99 | ops/s | errors |
|---|---|---:|---:|---:|---:|---:|
| direct | write | 1.51 ms | 2.18 ms | 3.17 ms | 622.2 | 0 |
| direct | search | 1.22 ms | 1.89 ms | 2.90 ms | 770.1 | 0 |
| inline | write | 2.20 ms | 2.94 ms | 4.23 ms | 422.4 | 0 |
| inline | search | 1.49 ms | 1.81 ms | 2.14 ms | 669.3 | 0 |
| gateway | write | 2.76 ms | 4.03 ms | 6.49 ms | 342.1 | 0 |
| gateway | search | 1.73 ms | 2.27 ms | 3.89 ms | 556.1 | 0 |

Added by the gateway, p50 / p95 / p99:

- over direct access: write +1.25 / +1.85 / +3.31 ms;
  search +0.51 / +0.38 / +0.99 ms
- over the hand-governed client: write +0.56 / +1.10 / +2.25 ms;
  search +0.24 / +0.46 / +1.75 ms

At the median, about half of the write overhead over direct access (0.69 of
1.25 ms) is the ledger write, which the hand-governed client pays too. The
rest (the outbox, idempotency record and audit) is the gateway's own cost,
0.56 ms.

## Local SQLite provider

| arm | operation | p50 | p95 | p99 | ops/s | errors |
|---|---|---:|---:|---:|---:|---:|
| direct | write | 0.01 ms | 0.03 ms | 0.05 ms | 69,775.2 | 0 |
| direct | search | 28.15 ms | 43.70 ms | 44.90 ms | 31.2 | 0 |
| inline | write | 0.45 ms | 0.88 ms | 1.04 ms | 1,766.2 | 0 |
| inline | search | 33.26 ms | 43.66 ms | 46.35 ms | 28.8 | 0 |
| gateway | write | 1.02 ms | 1.36 ms | 1.78 ms | 953.7 | 0 |
| gateway | search | 34.06 ms | 48.73 ms | 49.95 ms | 27.2 | 0 |

Search here is dominated by the local provider's brute-force similarity scan,
which is the same in every arm. The local provider is for offline use and
tests, not a performance target.

## Recovery after an outage

20 writes were made while the provider failed every call (fault injection,
in this process only). Each run then timed how long the outbox took to drain
once the provider came back, with a 50 ms base backoff.

| provider | pending after the outage | acknowledged after draining | drain time |
|---|---:|---:|---:|
| Qdrant | 20 | 20 | 0.113 s |
| local | 20 | 20 | 0.063 s |

Neither run had any provider errors outside the injected outage.
