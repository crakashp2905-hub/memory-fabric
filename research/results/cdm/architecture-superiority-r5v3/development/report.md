# CDM-R5 v3 development architecture comparison

Conceptual first-party baselines only; not official reproductions.

Seeds: 20261901, 20261902, 20261903, 20261904, 20261905

Primary contrast mean: 0.0000; 95% interval: [0.0000, 0.0000]

Oracle headroom: 0.1200; fixed margin: 0.0240 (20% of positive headroom).

Decision: **DOES_NOT_SUPPORT_REGISTERED_SUPERIORITY_HYPOTHESIS**

## Arm utility deltas

| Arm | Mean utility difference | 95% interval | Mean CPU ns | Mean wall ns | Max peak bytes |
|---|---:|---:|---:|---:|---:|
| leave_one_out | -0.1200 | [-0.3100, 0.0700] | 4316855 | 4345349 | 11370 |
| exact_shapley | -0.1200 | [-0.3100, 0.0700] | 19551548 | 20259746 | 36702 |
| sampled_shapley | -0.1200 | [-0.3100, 0.0700] | 930570184 | 942213445 | 272477 |
| random | 0.0000 | [0.0000, 0.0000] | 844967 | 835435 | 3397 |
| recency | -0.1000 | [-0.2960, 0.0960] | 706688 | 701401 | 3409 |
| oracle_one_removal | 0.0000 | [0.0000, 0.0000] | 2237662 | 2235058 | 5643 |

## Scope and limitations

All arms use the same worlds, deterministic policy and one-removal budget. The oracle is evaluator-only and selects among the same legal removals.

- No official reproduction of Shapley, CAR or another external system.
- Normal-approximation intervals are imprecise at these sample sizes.
- No real-world transfer or efficacy claim is supported.
