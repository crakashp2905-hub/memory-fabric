# 0005: Neural Memory Observatory (NMO) — trust boundary and dependency isolation

Status: accepted for experimental implementation. Date: 2026-11-29.

## Context

`archive/docs/checklists/NMO_PRODUCTION_CHECKLIST_2026-11-29.md` (uploaded by the user) proposes a
mechanistic-interpretability subsystem: activation capture, neuron/feature/circuit analysis,
causal interventions, and a mechanistic attribution graph connecting external memory to model
internals to decisions to outcomes. It is a multi-month research program (ten phases, twelve
research hypotheses, eight release gates), not a feature. This ADR fixes the two things every
later phase depends on: where the code lives, and what it is never allowed to do.

**Baseline recheck (the checklist asks for this before implementation; it matters here).** The
checklist's own baseline section describes Vega at "specificity margin 1 percentage point versus
required 5" with "confirmatory study refused and holdout unread." That is **stale** relative to
the current HEAD (3e20ee0c): Vega reader v4 passed its full sealed ladder (S1/S2/S3, margins
+0.125/+0.1275/+0.13 against bars of 0.10/0.05/0.03, 0 unsafe) on fresh holdout wordings, and is
efficacy-qualified pending a signed production switch (F05-08) — see
`archive/docs/FREEZE_RELEASE_DECISION.md`. A **different** holdout (the original one, seeds 200-263) was
exposed by an earlier v3 run's policy breach and is spent for any future claim. Item 6.3's premise
("Vega mechanistic debugging ... first real research case") still has a legitimate question —
*why* did the simpler readers (v1-v3) under-perform, and does mechanistic evidence explain that
better than the acceptance-rule diagnosis already in `research/results/vega-cdm/freeze/specificity/
diagnosis.json` — but it is not starting from a failing system. Any NMO study that touches Vega
runs against v4, on fresh seeds past 924 (past the v4 holdout's own range) or on a newly generated
world, never against the spent v1-v3 holdout.

## Decision

**NMO is a separate, optional distribution: `memory-fabric-neural`**, a second package next to
`memorygovfabric-labs`, both built on the `memorygovfabric` core. Not a subpackage of
`memorygovfabric_labs` and not a subpackage of the core.

Reasons, each tied to a checklist requirement:

* "Preserve the zero-dependency core" (§1) and "use an optional extra or separate worker process"
  (§1): NMO needs a tensor runtime (`transformers`, `torch`) that neither `memorygovfabric` nor
  `memorygovfabric-labs` currently requires (labs' own `dependencies = ["memorygovfabric==0.19.0"]`
  has no tensor library; Vega's adapter talks to a model over HTTP, it does not load one
  in-process). Adding NMO to labs would make every labs feature pull in a tensor runtime it does
  not need, which is exactly the problem the labs split fixed one layer up — repeating the
  mistake at the next layer is not "adapting to repository conventions" (§2), it is undoing the
  convention this repo just adopted.
* NMO's trust boundary is materially different from labs'. Labs reads and writes governed memory
  content through the same `MemoryFabric` object a caller already has. NMO loads model weights,
  runs hooked forward passes, and writes activation tensors to a sidecar store — a different
  attack surface (§8.2: "malicious ... trace files", "reject executable/untrusted checkpoint
  formats") that benefits from being unable to reach the governed store except through the
  receipt-and-authority-none path in §8.3, not by sharing a process.
* Separating it keeps `memorygovfabric-labs` honestly scoped (causal replay, Vega, agent-outcome
  harnesses — all now qualified or on a qualification ladder) instead of becoming a dumping
  ground for every future experimental idea, which is the drift AGENTS.md principle 9
  ("infrastructure follows measured need") exists to prevent.

`memory-fabric-neural` depends on `memorygovfabric` (never on `memorygovfabric-labs`, to avoid a third
package's experimental state gating a second package's). It does not get its own
`_labs_redirect`-style compatibility shim: this is new code with no prior import path to preserve.

### Package layout

```
archive/neural/
  pyproject.toml            # name = "memory-fabric-neural"; depends on memorygovfabric
  src/memory_fabric_neural/
    __init__.py              # __stability__ = "experimental"
    runtime/                 # base.py, registry.py, capabilities.py, adapters/
    capture/
    profiling/
    causality/
    provenance/
    integration/             # imports memorygovfabric (core) and, where a study needs it,
                              # memorygovfabric_labs (Vega/CDM) -- never the reverse
    api.py config.py schemas.py
```

Tests live in the root `tests/` directory (`tests/test_neural_*.py`), matching how
`memorygovfabric_labs` is tested, not under `archive/neural/`: this repo's CI and tooling (`count_tests.py`,
`status_at_head.py`) already assume one `tests/` tree.

### Trust boundary (§1, §8.2, §8.3 enforced structurally, not by convention)

1. **The governance system is never bypassed.** `memory_fabric_neural` code may *read* through
   `MemoryFabric`'s existing public API (the same surface any adapter uses) and may *write* only
   mechanistic receipts, never memory content, lifecycle transitions, or authority grants. There
   is no code path from `memory_fabric_neural` into `ActionGate.execute`, `elevate`, `validate`,
   or any method that changes a memory's lifecycle state or an agent's authority. This is checked
   the same way `tests/test_release_guards.py` checks the labs boundary: a dependency-closure test
   asserting no `memory_fabric_neural` module imports `ActionGate`, `elevate`, or the firewall's
   grant path.
2. **Every receipt this subsystem writes carries `authority: "none"`.** §8.3's requirement
   ("cannot satisfy ActionGate evidence requirements by themselves") is enforced in the receipt's
   own schema validator, not left to callers to remember.
3. **Disabled by default.** Importing `memory_fabric_neural` has no effect until a caller
   explicitly constructs a `NeuralRuntime` and attaches it to a capture session; nothing in
   `memorygovfabric` or `memorygovfabric_labs` imports it.
4. **Sensitive-data rule extends to tensors.** AGENTS.md: "Secrets and PII never enter memory
   content." Activation tensors and derived features are not memory content, but §8.2 ("evaluate
   sensitive information recoverability from activations") requires the same posture: raw
   tensors and recoverable sensitive content are never written to the append-only event log —
   only to the encrypted, separately-retained sidecar store, and the log holds a reference and a
   digest, the same pattern the core already uses for large content.

### Release tiers (§2, §10, §12)

Reuses this repo's existing three-tier scheme (`STABILITY.md`) rather than inventing a fourth:
every `memory_fabric_neural` module starts `experimental`. A module promotes to `beta` only on
the same evidence standard just applied to the core's 17 promotions
(`qualification/experimental-promotion-2026-11-29.json`): a real caller — a CLI command, another
already-promoted module, a passed research gate (G1-G6 below) — not test coverage alone.

Gates G0-G8 from the checklist's §12 map onto this repo's existing qualification vocabulary
(PASS / FAIL / HOLD / NOT_RUN / BLOCKED_EXTERNAL / NOT_APPLICABLE, as used throughout
`research/checklist/*.json` and `archive/docs/FREEZE_RELEASE_DECISION.md`) rather than a new one.

### Schema evolution

Execution, trace, component, intervention and receipt schemas are versioned strings
(`"schema_id": "memory-fabric-neural.<name>.v<N>"`), matching every other schema in this repo.
A schema version is never silently reinterpreted; `memory_fabric_neural.schemas` carries a
migration function per version bump, tested the same way `memorygovfabric.migrate` is tested.

## What this ADR does not decide

Which of the ten phases get built, in what order beyond the checklist's own §12 recommendation,
and whether any research hypothesis (H1-H12) holds — those are empirical questions, not
architecture, and principle 9 ("infrastructure follows measured need") applies to every one of
them: a capability in Phase IV-X is built only after its Phase 0-III prerequisite has passed its
own gate on real evidence, never speculatively.

## Consequences

* A second optional distribution to maintain, alongside the core and labs. Accepted: the
  alternative (folding a tensor-runtime dependency into an existing package) is a worse trade,
  for the same reason the labs split itself was worth making.
* Every NMO claim about Vega, CDM, or memory provenance is additive evidence on top of what
  `memorygovfabric_labs` already measured — it can diagnose *why* a result looked the way it did,
  it cannot retroactively change what the sealed holdout already showed.
