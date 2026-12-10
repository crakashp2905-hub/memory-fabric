# Soak — one agent-api process under steady load

Produced by `python -m experiments.soak_api --minutes 10` at commit `808f5d96`; raw numbers in [soak-api.json](../../../research/results/soak-api.json). Machine: Linux x86_64, 4 CPUs, Python 3.13.18. 10 agents as client threads against one `agent-api` server on a SQLite store seeded with 200 memories, rate limiting off, the P12b mix (30% remember, 50% recall, 20% fetch then verify). An operational measurement, not pre-registered.

Overall: 29293 successful operations, 0 errors, p50 178.3 ms, p99 467.3 ms.

| window (60 s) | ok | errors | ops/s | p50 ms | p99 ms | server RSS MiB | store MiB |
|---|---|---|---|---|---|---|---|
| 1 | 3251 | 0 | 54.2 | 161.7 | 630.9 | 67.6 | 20.11 |
| 2 | 3268 | 0 | 54.5 | 173.0 | 406.6 | 63.5 | 37.26 |
| 3 | 3036 | 0 | 50.6 | 182.0 | 466.3 | 87.3 | 52.39 |
| 4 | 2656 | 0 | 44.3 | 200.9 | 497.7 | 109.5 | 66.24 |
| 5 | 2925 | 0 | 48.8 | 178.0 | 532.1 | 125.4 | 80.59 |
| 6 | 2988 | 0 | 49.8 | 172.6 | 430.6 | 157.9 | 95.91 |
| 7 | 2907 | 0 | 48.5 | 176.4 | 450.6 | 180.3 | 110.57 |
| 8 | 2841 | 0 | 47.4 | 178.6 | 439.7 | 210.8 | 124.84 |
| 9 | 2630 | 0 | 43.8 | 188.5 | 485.5 | 228.3 | 138.45 |
| 10 | 2781 | 0 | 46.4 | 179.0 | 443.6 | 225.7 | 152.48 |

**First window to last:** throughput 54.2 → 46.4 ops/s, p99 630.9 → 443.6 ms, server RSS 67.6 → 225.7 MiB (peak 228.3 MiB), store 20.11 → 152.48 MiB.
