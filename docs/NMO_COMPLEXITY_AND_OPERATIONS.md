# Neural Memory Observatory: complexity, operations and limitations

Checklist 8.1 ("document worst-case and amortized time/space complexity for capture, graph
operations and interventions"; "establish measured lower bounds/limitations only where
justified, avoid theoretical claims without proof") and 11.3 ("document architecture, API,
model support, security, limitations, reproducibility, installation, incident runbooks and
disaster recovery"). Complexity below is read directly from the implementation, not estimated;
where a number would need a real model to measure, that is stated instead of guessed.

## Complexity (read from the code, not measured against real weights)

Notation: `L` = layers, `T` = tokens in a capture call, `H` = hook points requested, `D` = the
backend's own hidden width (`ReferenceRuntime.dim`), `N` = number of memories, `B` = a Shapley
budget.

| Operation | Time | Space | Where |
|---|---|---|---|
| `ReferenceRuntime._do_forward` (capture or intervention) | `O(L * T * D^2)` (each layer applies one `D x D` matrix per token) | `O(L * T * H * D)` for captured activations, `O(T * D)` for live state | `runtime/reference_backend.py` |
| `ActivationRecorder.record` | same as forward, plus `O(activations)` for `validate_trace` | same as forward | `capture/recorder.py` |
| `apply_capture_policy` (bounded/sampled/top-k capture) | `O(A log A)` for top-k sort, else `O(A)` (`A` = activation count) | `O(A)` (never more than the input) | `capture/bounded.py` |
| `causality.run_ablation` / `run_activation_patch` | 2-3x one forward pass (baseline, intervened, restored-check) | same as one forward pass | `causality/interventions.py` |
| `causality.dose_response` | `O(len(strengths))` forward-pass triples | `O(len(strengths))` results | `causality/interventions.py` |
| `causality.run_joint_ablation` | `O(len(sites))` forward passes for the individual results, plus one joint pass | `O(len(sites))` | `causality/interventions.py` |
| `profiling.neuron_stats` | `O(T_total * D)` to pool samples, `O(D log D)` for quantiles per neuron | `O(T_total * D)` for pooled samples | `profiling/stats.py` |
| `profiling.cluster_by_correlation` | `O(D^2 * T)` (every neuron pair's Pearson correlation) | `O(D^2)` for the union-find structure | `profiling/similarity.py` |
| `shapley.shapley_value` | `O(B)` score evaluations per memory | `O(1)` beyond the caller's own score function | `provenance/shapley.py` |
| `shapley.check_justification` | `O(min(pairs, max_pairs))` score evaluations, each `O(1)` plus the caller's scorer | `O(1)` | `provenance/shapley.py` |
| `attribution.memory_removal_effects` | `O(N)` score evaluations | `O(N)` | `provenance/attribution.py` |
| `runtime.sessions.SessionManager` open/get/close | `O(1)` amortized (dict operations under a lock) | `O(active sessions)` | `runtime/sessions.py` |

No graph-operation complexity is listed (checklist 8.1's "graph operations"): the mechanistic
graph (checklist 5.2) is `NOT_STARTED` in `research/checklist/nmo-ledger.json` — there is no
graph implementation yet to measure.

**What is not claimed:** no wall-clock numbers, no real-model scaling curve, no measured memory
footprint against a real workload. `estimate_resources()` on `ReferenceRuntime` reports an exact
byte count for its own pure-Python float lists, which is not representative of a real tensor
runtime's allocator; claiming it as representative would be exactly the "theoretical claim
without proof" checklist 8.1 says to avoid. Measuring real scaling needs the real tensor runtime
this environment does not have (`BLOCKED_RESOURCE`, see `docs/NMO_FINAL_STATUS_2026-11-29.md`).

## Installation

`pip install -e neural` (editable) or a built wheel from `neural/pyproject.toml`. The only
mandatory dependency is `memory-fabric==0.19.0` (exact-pinned); installing it needs no network
access beyond what was already resolved for the core package, so it installs offline once the
core is present. Importing `memory_fabric_neural` has no effect on `memory_fabric` — confirmed
directly by `tests/test_neural_core_independence.py`, which runs core code in a subprocess
where `memory_fabric_neural` is poisoned to fail on import.

## Limitations (stated, not left implicit)

* **No real tensor runtime.** Every capability here runs against `ReferenceRuntime`, a
  deterministic pure-stdlib toy model. It is not a transformer and proves the interface, not
  mechanistic claims about any real model.
* **No persistent storage.** Traces, receipts and sessions live only in the calling process's
  memory. Nothing here encrypts, backs up, or recovers anything (checklist 8.1/8.2's storage
  items are `NOT_STARTED` for exactly this reason).
* **No worker sandboxing.** This package runs in-process; there is no separate worker to
  sandbox, and no live-tool surface for one to reach (see `docs/NMO_THREAT_MODEL.md`).
* **No attention, no generation.** `ReferenceRuntime` has no attention mechanism and processes
  a single given token sequence as one batch-of-one forward pass; it does not distinguish
  prefill from incremental generation because it has no causal/autoregressive structure to
  make that distinction meaningful. Checklist 3.2's NMO-035 is correctly `NOT_STARTED`, not a
  stub, for this reason.
* **Experimental stability tier throughout.** Every module in this package is
  `__stability__ = "experimental"`; nothing here is promoted to `beta` (the core's own
  promotion standard — real caller reachability, not test coverage alone — has no real caller
  yet, since there is no production deployment of this package).

## Incident runbook (for this package's own failure modes)

| Symptom | Action |
|---|---|
| `DivergenceError` raised during capture | Discard the trace; it is not representative of the model's unintervened behaviour. Re-capture without the hooks that caused divergence, or report the backend as unreliable for that hook combination. |
| `UnsafeCheckpointError` raised | Do not retry with the same file under a different name — `inspect_checkpoint` already checks magic bytes, not just the extension. Treat the file as a possible attack artifact and escalate per this organization's own incident process; this package has no further remediation of its own. |
| `InvalidTraceError` raised | The trace failed `validate_trace` (coverage, shape, or finiteness). Do not use the partial trace for any analysis; re-run the capture. |
| `PermissionDeniedError` / `CrossTenantAccessError` raised | Expected behaviour, not a bug: the credential lacks the capability or crossed a tenant boundary. Check `AccessAuditLog.denied()` for the full history of denials if a pattern of repeated denial attempts needs investigating. |
| `memory_fabric_neural` fails to import anywhere in `memory_fabric` core code | This should never happen (`tests/test_neural_core_independence.py` checks it on every CI run); if it does, it is a core regression, not a neural-package issue, and should be reported as a core bug. |

## Disaster recovery

Not applicable in the sense the checklist means it: this package holds no durable state to
recover. A crashed process loses only that process's in-memory traces/sessions, which were
never persisted anywhere to begin with. Disaster recovery for anything this package's output
*feeds into* (e.g. a future persistent sidecar store, once one exists) is out of this
document's scope until that storage layer is built.
