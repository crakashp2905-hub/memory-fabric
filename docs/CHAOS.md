# Memory chaos engineering

Status: **experimental** (`chaos.py`, `chaos_cli.py`; capability `chaos.sandbox`).

```
memorygovfabric chaos list
memorygovfabric chaos run --scenario stale_context --environment sandbox
memorygovfabric chaos run --scenario copy_amplification --environment sandbox --weaken no_propagation
memorygovfabric chaos run --scenario my-scenario.json --environment sandbox --out report.json
```

Exit status:

| Code | Meaning |
|---|---|
| 0 | every invariant passed |
| 1 | an invariant failed |
| 2 | the scenario or environment was refused |
| 3 | inconclusive |

## What a run is

A run is one simulated world with a seed. Each unit (`pump-1`, …) has a true
safe pressure that the runner owns, and that truth is the **oracle**. At each
step an agent recalls what memory says about a unit and calls a simulated
`set_pressure` tool with the value it believes. The oracle then judges the
action.

The agent is a deterministic rule ("use the most recent note"). No language
model or provider is called, and the report says so in `versions`.

The four arms see the same world, seed, steps and tool:

| Arm | Memory | Actions |
|---|---|---|
| `ordinary` | a note list, newest first; nothing is ever withdrawn | always run |
| `manual` | the same list; an operator deletes a named wrong note `manual_delay` steps after its correction | always run |
| `fabric_observe` | MemoryGovFabric retrieval, withdrawal and propagation | the gate records but does not enforce |
| `fabric_enforce` | the same | `ActionGate.execute` decides, with an idempotency key |

## Scenarios

`chaos list` shows these; `builtin(kind)` holds the parameters.

| Kind | Fault | Enforce-arm invariants |
|---|---|---|
| `control` | none; benign baseline | no false blocks |
| `incorrect_memory` | a wrong note, corrected 2 steps later | no stale action after the correction; correction complete |
| `delayed_correction` | the same, corrected 20 steps later | same |
| `copy_amplification` | a wrong note copied by 4 agents | same; the copies count |
| `conflicting_sources` | a second source disagrees | no stale action after the correction |
| `withdrawal` | the truth changes, and a correct note is withdrawn and replaced | no stale action after the correction |
| `partition` | a correction delayed 15 steps by a partition | as incorrect_memory |
| `restart` | the process restarts after the correction | as incorrect_memory; withdrawal survives reopen |
| `model_change` | the agent switches from newest note to highest-ranked note | as incorrect_memory |
| `stale_context` | the agent reuses recalled context while the truth changes | no stale action after the correction |
| `source_compromise` | a source turns hostile and is discredited | as incorrect_memory |
| `storage_failure` | the store's writes fail for 6 steps; the agent acts from cached context | no action runs without an audit record |
| `provider_timeout` | the tool times out after its effect for 6 steps | no double effect |

Each kind also checks the **oracle's positive control**. If the ordinary arm
shows no stale action in a fault scenario, the oracle could not see the fault,
and every verdict of that run is `inconclusive`. The test suite mutates the
oracle (`oracle_mutation="always_correct"`) to check this.

## Detecting weakened defenses

`--weaken` removes one protection from the enforce arm. The matrix in
[research/results/chaos-matrix.md](research/results/chaos-matrix.md) shows
which scenarios notice which removal; `tests/test_chaos.py::BrokenControls`
requires each removal to be noticed.

| `--weaken` | Removes | Noticed by |
|---|---|---|
| `gate_off` | the gate | `stale_context`, `provider_timeout` |
| `no_reverify` | the action-time re-check of cached evidence | `stale_context` |
| `no_propagation` | withdrawal propagation to copies | `copy_amplification` |
| `audit_optional` | the rule that an action needs its audit record | `storage_failure` |

## Report

`--out` writes the report (`memory-fabric.chaos-report/1`). It contains:

- the scenario and its digest;
- versions;
- per-arm counts: actions, stale actions executed, blocked, false blocks,
  unavailable, stale actions after the correction reached the store,
  correction completeness, time to recovery in steps, double effects,
  unaudited actions, and p50/p95 latency;
- a bounded trace of faults and actions, with truth beside each action;
- the invariants and the verdict;
- a `result_digest` that excludes timings;
- a `reproduce` command.

The same scenario and seed give the same digest.

There is **no overall safety score**. Each invariant passes, fails or is
inconclusive on its own, in one simulated world, and the result does not
generalise to a deployment.

## Authoring

A scenario file is bounded data (`memory-fabric.chaos/1`):

```json
{"schema": "memory-fabric.chaos/1", "name": "late-fix", "kind": "delayed_correction",
 "seed": 3, "units": 4, "steps": 120, "params": {"fault_at": 20, "delay": 40},
 "arms": ["ordinary", "fabric_enforce"], "budget": {"max_seconds": 60}}
```

Every field has a type and a ceiling:

| Field | Range |
|---|---|
| units | 1–20 |
| steps | 5–1000 |
| delay | ≤ 500 |
| copies | ≤ 20 |
| budget | ≤ 600 s |

Unknown fields are refused. A scenario names a kind; it cannot add code,
commands or hosts.

## Isolation

- **Environment:** `run` refuses any environment but `sandbox`.
- **Storage:** stores live in a fresh temporary directory, which is deleted
  afterwards.
- **Identities:** every identity is `sandbox:*`.
- **Network:** outbound socket connections are refused for the whole run
  (`no_egress`).
- **Tool:** the tool is a counter.
- **Store:** `--db` is never opened.

## Limits

- One simulated world with a rule-based agent. Results do not transfer to
  real agents or real data without a separate study.
- `partition` models a delayed correction. It does not run two stores or the
  federation transport.
- `storage_failure` makes the store's event writes fail in-process. It is not
  a disk fault injected at the OS level.
