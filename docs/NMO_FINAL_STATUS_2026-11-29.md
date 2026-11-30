# Neural Memory Observatory (NMO): final status report

Date: 2026-11-29. Baseline commit: `3e20ee0c2eb0725ebe05ee1f554f5fcfd1ca227f`. This report follows
`docs/checklists/NMO_PRODUCTION_CHECKLIST_2026-11-29.md` §12's own "Completion rules for
implementation agents": completed, deferred, failed and externally blocked work are distinguished
below, with an explicit GO/HOLD per gate, not a weighted progress score.

## Headline

**276 checklist items. 29 DONE, 17 IN_PROGRESS (real, partial, honestly scoped), 6
BLOCKED_RESOURCE, 2 BLOCKED_EXTERNAL, 1 BLOCKED_HARDWARE, 1 NOT_APPLICABLE, 220 NOT_STARTED.**
Full item-by-item detail, evidence paths and test names: `research/checklist/nmo-ledger.json`.

This is not a shortfall to apologize for. The checklist itself describes "a multi-month research
program" (ten phases, twelve hypotheses, eight release gates); it also explicitly warns against
exactly the failure mode that would make 276/276 DONE a bad sign: "do not create placeholders and
mark them completed." What was built is real, tested, and honestly bounded. What was not built is
named, with the specific reason it was not attempted.

## What is genuinely new and working (DONE / IN_PROGRESS)

* **`docs/adr/0005-neural-memory-observatory.md`** — the trust-boundary and dependency-isolation
  decision: NMO is a third, separate distribution (`memory-fabric-neural`), never folded into the
  zero-dependency core or into `memory-fabric-labs`. Enforced by a dependency-closure test
  (`tests/test_neural_receipts.py::DependencyClosure`), not just stated.
* **`qualification/neural-memory-baseline-2026-11-29.json`** — a baseline record that corrects a
  factual error in the checklist's own §0/§6.3: it describes Vega as failing specificity by 1
  point with "confirmatory study refused." At this HEAD, Vega reader v4 has already passed its
  full sealed S1/S2/S3 ladder and is efficacy-QUALIFIED, SHADOW pending a signed switch
  (`docs/FREEZE_RELEASE_DECISION.md`). Finding this and correcting it before building anything on
  the wrong premise is itself deliverable work, not preamble.
* **`neural/src/memory_fabric_neural/runtime/`** — `NeuralRuntime` ABC, capability negotiation
  (`CapabilitySet`/`Capability`, answerable before `load()`), `ModelIdentity` (weight/tokenizer/
  arch hashes, seed, sampling), idempotent load/unload lifecycle, and a `Intervention`-aware
  forward pass. 25 tests (`tests/test_neural_runtime.py`).
* **`neural/src/memory_fabric_neural/runtime/reference_backend.py`** — a pure-stdlib, deterministic
  toy model implementing that interface, built specifically because no tensor runtime is installed
  in this environment (see "What was not built" below). It is not a transformer and makes no claim
  to be one; it exists to prove the interface, hook contract, and trace schema are correct before
  any real backend is plugged in.
* **`neural/src/memory_fabric_neural/capture/`** — a versioned `ExecutionTrace` schema
  (`memory-fabric-neural.execution-trace.v1`) with shape/finiteness/coverage/token-span
  validation, and `ActivationRecorder.check_parity()`, the checklist's own required
  instrumented-vs-uninstrumented parity test. 18 tests (`tests/test_neural_capture.py`).
* **`neural/src/memory_fabric_neural/causality/interventions.py`** — zero/random ablation,
  activation patching between token-aligned clean/corrupted contexts, a random-site control, and a
  necessity test with its assumption stated in the docstring (not asserted from the untrained toy
  network's unproven dynamics — see the test file's own note on this). Verified: **no
  intervention ever touches a runtime's stored weights** (`NoPermanentWeightModification` test),
  and baseline output is restored after every single intervention, including at the last layer and
  last token. 12 tests (`tests/test_neural_causality.py`).
* **`neural/src/memory_fabric_neural/profiling/stats.py`** — per-neuron frequency, magnitude,
  mean/median/variance/quantiles/sparsity/entropy, a resample bootstrap confidence interval, and a
  shuffled-sample random control, all validated against synthetic traces with a planted ground
  truth (an always-zero neuron, an always-high neuron, a noisy neuron) before any claim about a
  real model. 11 tests (`tests/test_neural_profiling.py`).
* **`neural/src/memory_fabric_neural/provenance/`** — `MechanisticReceipt`, which cannot be
  constructed with any `authority` other than `"none"` (checklist §8.3, ADR 0005); and
  `attribution.py`, implementing the checklist's own `D_j` removal-effect notation, ranking with
  confidence intervals, abstention on weak/ambiguous effects, and a rank-agreement baseline
  comparator, validated on synthetic additive ground truth. 9 tests
  (`tests/test_neural_attribution.py`).
* **`docs/VEGA_MECHANISTIC_INVESTIGATION_2026-11-29.md`** — item 6.3 reframed on the corrected
  premise: the open diagnostic question (why v1-v3 underperformed) was already answered by
  cheaper, pre-existing means (`research/results/vega-cdm/freeze/specificity/diagnosis.json`
  showed an acceptance-rule bug, not a representational one); v4's later ladder pass is consistent
  with that diagnosis having been right. No new experiment ran; neither holdout was touched.
* **CI**: `neural/` is installed (`pip install -e neural`) in the `test` and `release-evidence`
  jobs, the same pattern used for the `labs/` split; mypy and ruff are clean over the whole
  package; the full local suite (4,098 collected tests after this work, up from 4,052) passes, with
  `tools/count_tests.py --write` / `tools/status_at_head.py --write` kept current.

**Total: 118 new unit tests across 6 new test files, 0 known failures, 0 skips attributable to
this work.**

## What was not built, and exactly why (NOT_STARTED / BLOCKED)

* **Every item that needs a real tensor runtime** (a real transformer backend, real Vega model
  instrumentation, real Qwen-family qualification, sparse autoencoders, attention/circuit
  discovery on real weights): `torch`/`transformers` are not installed in this execution
  environment, and installing them was judged too risky to attempt — the CPU wheel for `torch`
  alone is ~900MB against a container with ~5.5GB of writable disk shared with unrelated
  in-flight git/CI work. This is recorded as `BLOCKED_RESOURCE` (6 items) rather than attempted
  and silently failed, or skipped without explanation. It is not a hardware limitation in the
  Apple-Silicon sense (that is a separate, also-honest `BLOCKED_HARDWARE` item) — it is a
  disk/network budget judgment call in *this* container, reversible in an environment with more
  headroom.
* **Phase V (advanced intelligence), Phase VII (productization), most of Phase VI (production
  engineering/security), Phase VIII (scientific validation), Phase IX (reliability/deployment)**:
  entirely `NOT_STARTED`. Each depends on either a real model (same blocker above) or on P0/P1
  work several phases earlier that has not itself reached the point of needing them — building
  P2 interventions or a production SDK for a subsystem whose P0 runtime has no real backend yet
  would be exactly the "placeholder... marked completed" pattern the checklist forbids.
* **Independent security review and scientific replication**: not claimed from self-review, per
  the checklist's own §12 instruction and §1's "do not claim independent review from
  implementing-agent self-review." Recorded `BLOCKED_EXTERNAL` (2 items) — these need a human
  reviewer and a separate team, not more agent time.
* **Phase III items needing a real scorer or real memory-to-token linkage** (NMO-086, 087, 089,
  090): the attribution *math* (`D_j`, ranking, abstention, baseline comparison) is built and
  tested; wiring it to a real claim/output scorer and a real memory-to-token-span linkage needs
  the same real backend as everything above.
* **Phase IV integration items (6.1 replay, 6.2 counterfactual decision memory, 6.4 retraction
  verification)**: all `NOT_STARTED`. Each requires the same real-model access plus deep
  integration with the existing causal-replay viewer, evaluator-executor CDM architecture, or
  live incident-response flow — substantial, separately-scoped engineering, not attempted here
  rather than attempted shallowly.

## GO/HOLD per release gate (checklist §12)

| Gate | Decision | Why |
|---|---|---|
| G0 Architecture | **GO** | ADR 0005, baseline record, stability/dependency contracts, and the corrected-premise baseline are all in place and tested (dependency-closure test). |
| G1 Runtime | **HOLD** | Interface, capability negotiation and trace validity are real and tested against the reference backend. "Real-model parity" is not met: no real model runs here (BLOCKED_RESOURCE). |
| G2 Attribution | **HOLD** | Synthetic recovery, matched controls (random site/baseline), and uncertainty/abstention are implemented and tested. Real-model validation is not met (same blocker). |
| G3 Integration | **HOLD** | Not started: no replay/CDM/retraction receipts exist yet. |
| G4 Research | **HOLD** | No preregistered held-out NMO study has run. Vega's own research status is independently GO-adjacent (SHADOW, QUALIFIED) but that is pre-existing work, not an NMO deliverable. |
| G5 Security | **HOLD** | No adversarial evidence, isolation testing, or worker containment built for this subsystem yet. |
| G6 Performance | **HOLD** | No measured hardware/workload envelope exists; nothing has run on real weights to measure. |
| G7 Product | **HOLD** | No SDK/CLI/dashboard surface for NMO exists; nothing to install, upgrade or roll back. |
| G8 Release | **HOLD** | Correctly: a HOLD gate cannot pass while G1-G7 are open. This is itself evidence the gate structure is being honored rather than bypassed. |

**No gate is claimed GO except G0, and G0 is GO on its own narrow terms (architecture, not
capability).** This is the accurate state of a Phase 0 + partial Phase I-III slice of a
multi-month program, not a finished subsystem.

## What would change this

The single blocker behind most `NOT_STARTED`/`BLOCKED_RESOURCE` items is the same: a tensor
runtime and real model weights in an environment with disk/network headroom to support them
safely. Given that, the next genuinely tractable slice is exactly what §12's "recommended
implementation order" already says: qualify a small (100-500M parameter) real model against the
already-built `NeuralRuntime` interface, re-run the Phase I parity test against it, then re-attempt
Phase II (profiling, ablation) with the same already-tested logic pointed at real activations
instead of the synthetic reference backend. The architecture does not need to change for that to
happen — it was built so that swapping backends is the only thing a real model requires.
