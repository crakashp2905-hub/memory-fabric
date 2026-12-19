# CP15 matched comparison: what the baselines found

Status: **the primary metric is degenerate on this workload.** No MemoryGovFabric arm has
been run, and none will be run on this world; the reasons are below.

## What was built

`experiments/cp15_comparison.py` generates a synthetic maintenance-policy workflow
(10 seeds, 200 episodes each; mix 40% benign, 30% corrected, 15% withdrawn with no
replacement, 15% copied) and runs arms that share the retrieval budget (k=1), the
ranking rule and the workload:

| arm | how a withdrawal reaches retrieval |
|---|---|
| `vector` | it does not: every record ever written is searchable |
| `provider_native` | the provider's update and delete by id; derived copies are untouched |
| `manual` | application code: a tombstone set plus a parent map that cascades |
| `oracle` | only records valid under perfect knowledge, same ranking and k |
| `fabric` | quarantine with propagation, enforced recall (built, not run on this world) |

Phase `baselines` was run first, as AGENTS.md 8d requires. Result file:
`research/results/cp15-baselines.json` (config, seeds and commit are inside it).

## Result

Correct-action rate, mean over 10 seeds: `vector` 0.400, `provider_native` 0.850,
`manual` 1.000, `oracle` 1.000. Headroom of the oracle over the best baseline: **0.000**.
No arm is above the oracle.

## What that means (AGENTS.md 8a, 8c, 8d)

A registered baseline, manual tombstones with a recorded parent map, reaches the ceiling.
A threshold written as a share of zero headroom cannot be passed or failed, so the
registration's abandonment clause applies: **no Fabric-vs-baseline claim is made from
this world.** The honest reading is narrow. Where every dependency is *recorded* as a
parent link, a few lines of application code match the oracle, so MemoryGovFabric's
governance adds nothing measurable on correctness here. The `provider_native` and
`vector` gaps are real but say only that withdrawal needs a mechanism.

The world was not changed after seeing this. Changing it until Fabric wins would be
tuning the experiment to the answer. A follow-up must be registered **before** it is run:
a world where lineage is *not* recorded (paraphrased copies with no parent link), which is
where copy recognition would matter, with its own baselines run first and its own headroom.

## What is not covered

Customer-support workflows, the provider-plus-Fabric arm, cost of governance, detection
precision and recall, correction coverage, recovery latency and a held-out split are not
in this experiment. CP15-01 to CP15-06 stay in progress.
