# P12b — many agents through one agent-api process

Produced by `python -m experiments.p12b_api_load` at commit `3f0302d9`; raw numbers
in [cp02-09-api-load.json](cp02-09-api-load.json). Machine: Linux x86_64, 4 CPUs, Python 3.13.18. One `agent-api`
server process on a SQLite store seeded with 200 memories, rate limiting
off. N agents with their own credentials are client threads; the operation count per
agent is shown for each scenario (30% remember, 50% recall, 20% fetch then verify).
An operational measurement, not pre-registered.

Latencies in ms as the client sees them, p50 / p95 / p99, including any wait after
a shed response. Throughput is successful operations per second of wall time (a
fetch+verify counts once). The server admits at most 32 requests at once and
answers the rest with 503 and `Retry-After: 1`; clients honour it and retry, and
the shed column counts those responses.

| agents | ops / agent | ok / ops | ops/s | all ops | remember | recall | fetch+verify | shed (503, retried) | errors |
|---:|---:|---:|---:|---|---|---|---|---:|---|
| 1 | 20 | 20/20 | 403 | 2.4 / 3.2 / 6.5 | 2.3 / 6.5 / 6.5 | 2.6 / 2.9 / 2.9 | 1.6 / 2.1 / 2.1 | 0 | none |
| 1 | 20 | 20/20 | 413 | 2.3 / 2.9 / 6.1 | 1.9 / 6.1 / 6.1 | 2.5 / 2.8 / 2.9 | 1.6 / 1.6 / 1.6 | 0 | none |
| 1 | 20 | 20/20 | 363 | 2.7 / 3.9 / 6.0 | 2.4 / 6.0 / 6.0 | 2.9 / 3.6 / 3.6 | 1.6 / 2.4 / 2.4 | 0 | none |
| 10 | 20 | 200/200 | 435 | 19.1 / 37.0 / 42.8 | 16.9 / 24.2 / 25.6 | 17.8 / 27.0 / 30.1 | 33.4 / 42.8 / 44.3 | 0 | none |
| 10 | 20 | 200/200 | 314 | 28.3 / 50.9 / 60.3 | 26.8 / 32.1 / 32.9 | 27.7 / 33.0 / 34.8 | 46.3 / 60.3 / 63.9 | 0 | none |
| 10 | 20 | 200/200 | 331 | 27.2 / 49.5 / 55.8 | 25.0 / 33.8 / 34.3 | 26.2 / 35.4 / 37.1 | 42.8 / 55.8 / 64.0 | 0 | none |
| 50 | 20 | 1000/1000 | 341 | 72.0 / 160.4 / 2244.6 | 69.1 / 148.9 / 2292.9 | 72.0 / 150.1 / 2309.1 | 118.9 / 171.4 / 1212.3 | 36 | none |
| 50 | 20 | 1000/1000 | 325 | 61.4 / 150.8 / 2340.5 | 59.7 / 116.7 / 2606.9 | 60.7 / 118.1 / 2340.5 | 112.6 / 202.3 / 226.6 | 36 | none |
| 50 | 20 | 1000/1000 | 319 | 63.0 / 143.4 / 2256.7 | 61.5 / 108.3 / 1423.9 | 62.5 / 115.2 / 2459.1 | 115.7 / 198.4 / 1176.2 | 35 | none |
| 100 | 20 | 2000/2000 | 355 | 69.6 / 1046.9 / 2977.6 | 62.4 / 140.1 / 2781.9 | 66.2 / 1260.3 / 3933.9 | 124.7 / 168.3 / 1558.4 | 187 | none |
| 100 | 20 | 2000/2000 | 328 | 74.7 / 1203.3 / 3701.0 | 69.6 / 135.5 / 2671.1 | 71.8 / 1386.1 / 4007.3 | 132.6 / 209.5 / 2664.1 | 200 | none |
| 100 | 20 | 2000/2000 | 371 | 65.8 / 1113.0 / 2802.9 | 59.9 / 147.9 / 2582.6 | 62.9 / 1329.6 / 2900.4 | 119.2 / 197.8 / 1569.6 | 173 | none |
| 200 | 20 | 4000/4000 | 323 | 84.2 / 2778.6 / 6408.4 | 77.2 / 2769.0 / 6645.2 | 77.8 / 2833.7 / 6408.4 | 149.4 / 2756.8 / 5342.4 | 1141 | none |
| 200 | 20 | 4000/4000 | 377 | 71.0 / 2621.1 / 5926.1 | 64.0 / 2558.6 / 5292.1 | 68.2 / 2680.3 / 6204.3 | 126.1 / 2447.4 / 5066.4 | 966 | none |
| 200 | 20 | 4000/4000 | 329 | 81.8 / 2667.7 / 6462.5 | 75.3 / 2642.5 / 6702.1 | 78.0 / 2876.6 / 6592.4 | 147.1 / 1644.0 / 5023.6 | 1016 | none |

## Resource profile

| agents | server CPU seconds | CPU % of one core | mean fabric lock wait µs | mean SQLite append ms | OS read / write bytes | sampled RSS peak bytes | traced Python allocation peak bytes |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.03999999999999998 | 80.55373280106292 | 1.17 | 0.706 | 0 / 827392 | 58490880 | 166570 |
| 1 | 0.04999999999999999 | 103.17691843145106 | 0.94 | 0.624 | 0 / 1028096 | 58646528 | 183478 |
| 1 | 0.02999999999999997 | 54.397814919921096 | 1.10 | 0.578 | 0 / 974848 | 58626048 | 171787 |
| 10 | 0.45000000000000007 | 97.88254922833221 | 14477.70 | 0.918 | 0 / 10747904 | 60891136 | 818258 |
| 10 | 0.64 | 100.49975213379767 | 20895.27 | 1.091 | 0 / 11227136 | 60899328 | 864020 |
| 10 | 0.61 | 100.9123573908062 | 19406.62 | 1.161 | 0 / 10997760 | 60968960 | 810438 |
| 50 | 2.7800000000000002 | 94.85484983150684 | 47783.20 | 1.055 | 0 / 58802176 | 65540096 | 3554358 |
| 50 | 2.69 | 87.50272475023516 | 46122.03 | 1.032 | 0 / 59961344 | 65691648 | 3632878 |
| 50 | 2.9899999999999998 | 95.40317798612196 | 48572.45 | 1.078 | 0 / 59043840 | 65568768 | 3599086 |
| 100 | 5.61 | 99.63723054091517 | 55529.12 | 0.999 | 0 / 117415936 | 68706304 | 6649707 |
| 100 | 5.99 | 98.35484523525322 | 63175.70 | 1.098 | 0 / 122290176 | 69357568 | 6822416 |
| 100 | 5.180000000000001 | 96.16661022207424 | 53223.82 | 0.959 | 0 / 119459840 | 68788224 | 6832681 |
| 200 | 12.53 | 101.1329589301444 | 72333.73 | 1.122 | 0 / 238104576 | 76070912 | 13412423 |
| 200 | 10.51 | 99.06468658670153 | 59912.16 | 0.959 | 0 / 244842496 | 76091392 | 13611825 |
| 200 | 11.979999999999999 | 98.61042895092568 | 71407.47 | 1.082 | 0 / 243961856 | 76230656 | 13440894 |

Latency, CPU, I/O and RSS come from the untraced pass. Allocation peaks come
from a separate `tracemalloc` pass with the same clients and workload size.
Lock wait measures the process-local Memory Fabric lock. OS I/O counters can
omit writes served from the OS cache; RSS is sampled every 10 ms and may miss
shorter peaks.

## Capacity curve across trials

Intervals are 95% normal-approximation confidence intervals across independent
trials; a one-trial point has a zero-width interval and is descriptive only.

| agents | trials | successful / attempted | ops/s mean [CI] | p99 ms mean [CI] |
|---|---:|---:|---:|---:|
| 1 | 3 | 60/60 | 392.7 [362.7, 422.7] | 6.2 [5.9, 6.5] |
| 10 | 3 | 600/600 | 360.0 [285.8, 434.1] | 53.0 [42.7, 63.3] |
| 50 | 3 | 3000/3000 | 328.5 [315.6, 341.4] | 2280.6 [2221.6, 2339.7] |
| 100 | 3 | 6000/6000 | 351.6 [327.1, 376.2] | 3160.5 [2621.7, 3699.3] |
| 200 | 3 | 12000/12000 | 343.0 [309.5, 376.5] | 6265.7 [5931.5, 6599.9] |

Compare [P12](../../docs/research/results/p12-load.md), where each agent was its own process opening the
store: 214 → 31 → 9 → 4 ops/s at 1, 10, 50 and 100 agents on SQLite.

## Analysis (hand-written, 2026-12-14)

Compared with the previous P12b run at `4359625` (one agent-api process, same workload),
which measured 187 / 195 / 169 / 159 ops/s at 1 / 10 / 50 / 100 agents:

- **Throughput roughly doubled, and stays flat from 1 to 200 agents** (about 330–390
  ops/s, with every trial at 100%). The change at `3f0302d9` memoises claim parsing.
  Profiling at 50 agents showed `consensus.support` re-parsing every memory's claim for
  each badged result. That re-parsing took about 94% of server CPU. The parse is now an
  LRU cache keyed by (content, parser version), so a changed parser cannot serve stale
  results.
- **The server is one CPU-bound core.** Server CPU stays near 100% of one core at every
  load from 10 agents up. Mean fabric-lock wait grows from about 1 µs (1 agent) to about
  70 ms (200 agents). Every write and every projection read goes through the process's
  single fabric lock, so one process serialises. More agents add queueing, not
  throughput.
- **Tail latency is admission control working as designed, not failure.** Above 32
  requests in flight the server answers 503 with `Retry-After: 1`. Clients wait 1.0–1.5 s
  and retry, and the shed column counts these responses: about 36 at 50 agents, about 190
  at 100 and about 1,000 at 200. Each retry adds at least a second to that operation, so
  p99 rises to about 2.3 s, 3.2 s and 6.3 s while p50 stays under 85 ms. No operation was
  lost: 21,660 of 21,660 succeeded across all trials. Before the client honoured
  Retry-After, the same shedding surfaced as errors.
- **Known measurement caveat.** The 200-agent trials overlapped with light editing and
  short unit-test runs on the same 4-CPU machine. The 200-agent throughput interval
  (309–377 ops/s) overlaps the 100-agent interval, so any effect is within trial noise.
  The run is still not an isolated measurement.

### What this supports, and what it does not

These numbers support a claim of 200 concurrent agent clients served by one agent-api
process, with no lost operations and about 340 ops/s on this hardware, with a p99 of
seconds above 32 concurrent requests.

They do **not** support lower tail latency at high concurrency, or throughput beyond one
core per store. There are three ways to scale past this, all of them deployment choices
and none of them measured here:

- run several agent-api processes, each with its own tenant store, since the lock is per
  process and per store;
- use the PostgreSQL backend, which removes the single SQLite writer but not the
  per-process projection lock;
- raise the admission limit, which trades shed responses for queueing inside the server.
