# Soak — one agent-api process under steady load

Produced by `python -m experiments.soak_api --minutes 5 --read-only` at commit `808f5d96`; raw numbers in [soak-api-read-only.json](../../../research/results/soak-api-read-only.json). Machine: Linux x86_64, 4 CPUs, Python 3.13.18. 10 agents as client threads against one `agent-api` server on a SQLite store seeded with 200 memories, rate limiting off, the P12b mix with `remember` removed so the store does not grow (recall and fetch then verify only). An operational measurement, not pre-registered.

Overall: 11213 successful operations, 0 errors, p50 241.4 ms, p99 547.4 ms.

| window (60 s) | ok | errors | ops/s | p50 ms | p99 ms | server RSS MiB | store MiB |
|---|---|---|---|---|---|---|---|
| 1 | 2287 | 0 | 38.1 | 239.6 | 539.3 | 58.0 | 21.31 |
| 2 | 2234 | 0 | 37.2 | 249.4 | 558.8 | 59.3 | 38.57 |
| 3 | 2253 | 0 | 37.5 | 242.3 | 538.4 | 84.9 | 55.27 |
| 4 | 2258 | 0 | 37.6 | 235.5 | 525.8 | 106.2 | 72.55 |
| 5 | 2171 | 0 | 36.2 | 241.0 | 546.0 | 123.8 | 89.3 |

**First window to last:** throughput 38.1 → 36.2 ops/s, p99 539.3 → 546.0 ms, server RSS 58.0 → 123.8 MiB (peak 123.8 MiB), store 21.31 → 89.3 MiB.
