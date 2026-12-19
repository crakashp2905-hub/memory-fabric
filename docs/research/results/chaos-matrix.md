# Chaos matrix: built-in scenarios × removed protections

Produced by `python -m experiments.chaos_matrix` at commit `9294c3e0`; raw numbers in
[chaos-matrix.json](chaos-matrix.json). Seeds 7, 11, 23, 42, 101.
Agent: simulated-agent/1 (deterministic rule; no language model). One simulated world per seed; not pre-registered.

Each cell is the verdict over the five seeds (pass / fail / inconclusive counts).
With protections on (`none`), every cell should be all-pass. With a protection
removed, a cell that still passes is a scenario that **does not notice** that
removal: that is reported here as it is, not hidden.

| scenario | none | gate_off | no_propagation | no_reverify | audit_optional |
|---|---|---|---|---|---|
| control | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| incorrect_memory | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| delayed_correction | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| copy_amplification | 5/0/0 | 5/0/0 | 0/5/0 | 5/0/0 | 5/0/0 |
| conflicting_sources | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| withdrawal | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| partition | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| restart | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| model_change | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| stale_context | 5/0/0 | 0/5/0 | 5/0/0 | 0/5/0 | 5/0/0 |
| source_compromise | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 |
| storage_failure | 5/0/0 | 5/0/0 | 5/0/0 | 5/0/0 | 0/5/0 |
| provider_timeout | 5/0/0 | 0/5/0 | 5/0/0 | 5/0/0 | 5/0/0 |

Stale actions summed over every scenario and seed, protections on:

| arm | stale actions |
|---|---|
| ordinary | 323 |
| manual | 252 |
| fabric_observe | 37 |
| fabric_enforce | 6 |

Every removed protection fails at least one scenario on every seed, so
the matrix as a whole detects each removal; each scenario alone detects
only the removals its fault exercises. The stale actions under the
MemoryGovFabric arms come from `withdrawal` (the truth changes before anyone
records it) and from the fault window before a correction: no arm can
know a fact nobody has written down. The observe arm acts on cached
context in `stale_context`, which only the enforce arm's action-time
check catches.
