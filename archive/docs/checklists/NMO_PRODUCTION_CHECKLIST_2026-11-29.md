# Memory Fabric — Neural Memory Observatory (NMO)
## Mechanistic Memory Provenance (MMP): end-to-end production implementation checklist

**Repository:** https://github.com/crakashp2905-hub/memory-fabric  
**Status:** Proposed implementation specification; unchecked items are not claims of completed work.  
**Baseline:** Prior repository review identified development version 0.19.0, engineering CI passing, and Vega research qualification on HOLD. Recheck current HEAD before implementation.  
**Priorities:** P0 = release-blocking foundation; P1 = subsequent qualified capability; P2 = expansion; P3 = hardware-dependent future work.

## 1. Objective and constraints

Build an optional production-grade neural observability subsystem connecting external memory, model computation, decisions, verified outcomes and governed corrections. Preserve the existing governance system as the sole authority for access, lifecycle and actions. Neural observations are advisory evidence, not proof of truth or permission.

- [ ] Develop attribution, orchestration, analysis and governance integration in-house.
- [ ] Use local open-weight models and optional local tensor runtimes; no paid APIs or externally hosted interpretability services required.
- [ ] Preserve the zero-dependency core and existing public interfaces; use an optional extra or separate worker process.
- [ ] Support offline operation after model and dependency installation; document licenses and pinned artifacts.
- [ ] Keep analysis off the synchronous memory/action path by default.
- [ ] Preserve existing tenant, authority, correction, replay, erasure and ActionGate invariants.
- [ ] Never grant authority, activate quarantined memories or certify factual truth from neural scores.
- [ ] Support black-box fallback without fabricating hidden states or causal explanations.
- [ ] Treat activations as sensitive data; never embed raw tensors or recoverable sensitive content in immutable logs.
- [ ] Target initial qualification on a 16 GB Apple Silicon laptop with small models; measure rather than assume feasibility.
- [ ] Maintain independent engineering, scientific efficacy and operational qualification gates.
- [ ] Do not claim independent review from implementing-agent self-review.

## 2. Architecture and implementation contract

```text
Agents -> model adapter -> normal inference -> existing Memory Fabric -> ActionGate
                |              |
                |              +-> memory/output token mapping
                +-> optional capture worker -> encrypted trace sidecar
                                             -> profiling / attribution / interventions
                                             -> advisory receipts / mechanistic graph
                                             -> existing causal replay / CDM / dashboard
```

Observation tiers: L1 black box (outputs and external memory counterfactuals); L2 white box (activations and descriptive features); L3 interventional (controlled ablation and patching). Capability negotiation must distinguish unsupported, unavailable, partial and measured results.

Suggested structure (adapt to repository conventions rather than duplicating existing modules):

```text
src/memorygovfabric/neural_memory/
  runtime/{base,registry,capabilities,adapters/}
  capture/{hooks,recorder,token_mapping,buffers}
  profiling/{neurons,attention,statistics,clustering}
  features/{sparse_autoencoder,dictionary,training,validation}
  causality/{ablation,patching,mediation,circuits,controls}
  provenance/{attribution,memory_graph,fingerprints,receipts}
  integration/{causal_replay,counterfactual,vega,retraction,federation}
  alignment/ drift/ scheduler/ storage/ security/
  api.py config.py schemas.py
 tests/neural_memory/ benchmarks/neural_memory/ experiments/neural_memory/
 research/prereg/ research/results/ qualification/neural_memory/ docs/neural_memory/
```

- [ ] Inspect current HEAD, AGENTS.md, stability registry, API inventory, event schemas, CI and existing causal replay/CDM/Vega interfaces.
- [ ] Record baseline commit, clean-tree state, current test counts and qualification results.
- [ ] Create ADR defining trust boundary, dependency isolation, scope, schema evolution and release tiers.
- [ ] Create task/evidence ledger with ID, priority, dependencies, implementation paths, tests, acceptance criteria and status.
- [ ] Reuse existing event log, receipts, authority, tenancy, storage and dashboard contracts.
- [ ] Establish feature flags disabled by default, migration and rollback plans.

## 3. Phase I — runtime and capture (P0)

### 3.1 Model runtime
- [ ] Implement common NeuralRuntime interface and capability negotiation.
- [ ] Discover architecture, supported hook points and runtime limitations.
- [ ] Registry: model identity, weight SHA-256, tokenizer hash, architecture/config hash, precision, quantization, runtime version, device, seed and sampling settings.
- [ ] Support CPU and Apple Silicon; optional CUDA backend with separate qualification.
- [ ] Qualify small Qwen-family model first; add Gemma/Llama and hybrid/recurrent/MoE adapters only after tests.
- [ ] Investigate actual Vega runtime access; distinguish its semantic wrapper from underlying model.
- [ ] Secure local model loading; reject executable/untrusted checkpoint formats and unapproved remote code.
- [ ] Estimate resource needs before loading; manage lifecycle, unload, timeout and cancellation.
- [ ] Isolate concurrent agents, model sessions and KV caches.
- [ ] Record deterministic settings and hardware limitations; avoid promising universal bitwise replay.
- [ ] Implement instrumented versus uninstrumented inference parity tests on identical configuration.

### 3.2 Activation recorder
- [ ] Implement architecture-specific forward hooks for layer/token/neuron selection.
- [ ] Capture residual streams, MLP pre/post activations, attention outputs, normalization and gates when supported.
- [ ] Optional Q/K/V, attention matrices, expert routing, logits and KV-cache metadata; disable expensive capture by default.
- [ ] Record exact hook semantics, tensor shapes, axes, data types and positions.
- [ ] Support streaming, selective capture, sampling, bounded buffers, top-k retention and precision policies.
- [ ] Support prefill versus generation distinction; map batched and padded sequences accurately.
- [ ] Validate shapes, numerical finiteness, coverage, alignment and parity before accepting a trace.
- [ ] Clean up hooks on success, error, cancellation and worker crash.
- [ ] Detect instrumentation-induced divergence; invalidate affected trace.
- [ ] Associate each trace with execution ID and tenant; test isolation under concurrency.

### 3.3 Execution schema and token alignment
- [ ] Version execution, trace, component, intervention and analysis schemas.
- [ ] Bind execution to agent, tenant, model manifest, event revision, context receipt, memory input IDs and output claim IDs.
- [ ] Store exact token spans and provenance for retrieved memories, tool outputs, system instructions, user context and generated claims.
- [ ] Handle repeated, overlapping, truncated, summarized, compressed and multi-turn context; mark uncertain mappings explicitly.
- [ ] Hash manifests and sidecar artifacts; record capture coverage, error states and missing data.
- [ ] Distinguish observed, correlated, experimentally supported and hypothesized relationships.
- [ ] Add erasure/retention semantics and schema compatibility tests.
- [ ] Never equate missing trace data with zero influence.

**Gate:** real local model, verified token mapping, unchanged baseline behaviour within registered tolerance, bounded resource usage, no governance regressions.

## 4. Phase II — neuron and feature intelligence

### 4.1 Neuron profiling (P0)
- [ ] Compute activation frequency, magnitude, mean, median, variance, quantiles, sparsity and entropy.
- [ ] Calculate conditional activation, selectivity, co-activation, correlation and mutual information on controlled labels.
- [ ] Detect inactive, highly active, task-sensitive, context-sensitive and candidate polysemantic neurons.
- [ ] Implement clustering, similarity search, normalized cross-layer comparisons and repeated-session/agent comparisons.
- [ ] Estimate uncertainty using task-level or cluster-aware bootstrap; correct multiple comparisons.
- [ ] Include random, frequency-matched and magnitude-matched controls.
- [ ] Label semantic roles as hypotheses unless independently validated.

### 4.2 Sparse autoencoders (P1)
- [ ] Implement linear/ReLU and top-k sparse autoencoders in-house; gated variants only if justified.
- [ ] Implement dictionary expansion, normalization, reconstruction loss, sparsity regularization, dead-feature monitoring/resampling.
- [ ] Implement mini-batches, gradient accumulation, memory-efficient training, checkpoint/resume and dictionary versioning.
- [ ] Measure reconstruction error, explained variance, feature utilization, stability and downstream logit preservation.
- [ ] Preserve reconstruction residual when testing feature interventions; quantify SAE-induced distortion.
- [ ] Implement feature search, candidate labels and independent controlled validation.
- [ ] Compare raw neurons, PCA, random projections and sparse features under matched budgets.
- [ ] Retain only methods with demonstrated incremental attribution or diagnostic utility.

### 4.3 Attention and information flow (P1)
- [ ] Implement token-to-token and memory-span attention mapping, entropy and candidate specialization.
- [ ] Investigate candidate retrieval, induction, copying, positional and evidence integration heads.
- [ ] Implement head ablation, attention output/pattern patching and residual-stream analysis.
- [ ] Implement logit attribution and layerwise prediction where mathematically valid.
- [ ] Support non-attention architecture equivalents where available.
- [ ] Compare attention metrics with causal effects; never use attention weights alone as proof of evidence use.

### 4.4 Causal intervention engine (P0)
- [ ] Implement zero, mean, matched-input, random and resampling ablations.
- [ ] Implement activation patching between matched clean/corrupted contexts with explicit token alignment.
- [ ] Support neuron groups, heads, residual streams, layers and sparse features; add path patching after validation.
- [ ] Implement intervention strength and dose-response, joint interventions and interaction estimates.
- [ ] Test necessity, sufficiency and mediation under explicitly stated assumptions.
- [ ] Include shuffled evidence, random neurons, magnitude-matched and unrelated-behaviour controls.
- [ ] Detect off-manifold effects, distribution shift and collateral degradation.
- [ ] Record null and failed interventions, uncertainty, effect direction and budget.
- [ ] Execute isolated branches with no live tools, external side effects or permanent weight modification.
- [ ] Verify baseline restoration after every intervention.

### 4.5 Circuit discovery (P1)
- [ ] Represent computational components and connections as typed graphs.
- [ ] Implement gradient attribution, attribution patching, edge scoring and bounded circuit pruning.
- [ ] Evaluate candidate circuits for fidelity, completeness, necessity, sufficiency and sparsity.
- [ ] Compare with random and size-matched circuits; test paraphrase, seed and task stability.
- [ ] Investigate retrieval, rejection, contradiction and output formation circuits on controlled tasks.
- [ ] Implement incremental refinement, visualization and model-bound versioning.
- [ ] Avoid whole-model explanation claims or uniqueness claims for discovered circuits.

## 5. Phase III — mechanistic memory provenance (P0/P1)

### 5.1 Attribution engine (P0)
- [ ] Associate external memories with token spans, neurons, features, heads and circuits.
- [ ] Associate internal components with generated claim/output spans and decision scores.
- [ ] Implement memory removal and matched substitution experiments, controlling prompt length and position where practical.
- [ ] Implement memory-to-feature interaction estimates and controlled mediation experiments.
- [ ] Support negative, redundant, conflicting and synergistic memory contributions.
- [ ] Implement budgeted approximate Shapley and group interaction analyses only when justified by baseline comparisons.
- [ ] Rank causal candidates with effect sizes, confidence intervals, controls and scope.
- [ ] Implement abstention when attribution is weak, ambiguous, incomplete or unstable.
- [ ] Compare against existing leave-one-out CDM, activation frequency and random baselines.
- [ ] Validate on synthetic ground truth and actual local-model behaviour.

For output score S, memory set M and intervention on component i to baseline b:

```text
C_i(M) = S(f(x,M)) - S(f(x,M; do(a_i=b)))
D_j    = S(f(x,M)) - S(f(x,M without m_j))
I_ji   = C_i(M) - C_i(M without m_j)
```

I_ji is an interaction estimate, not sufficient proof of causal mediation. Define score, intervention baseline, comparison set and uncertainty before evaluation.

### 5.2 Mechanistic graph (P1)
- [ ] Define typed source, memory, token, neuron, feature, circuit, model, intervention, decision and outcome nodes.
- [ ] Define observed, correlated, experimentally supported and hypothesized edge types.
- [ ] Bind edges to receipts, model version, experiment, scope, uncertainty and validity interval.
- [ ] Support memory ancestry, reverse neural lineage, decision dependencies and temporal graph queries.
- [ ] Implement bounded traversal, graph consistency, compaction and stale-edge invalidation.
- [ ] Integrate with existing influence graph without transferring authority via neural edges.
- [ ] Enforce tenant access and safe graph export.

### 5.3 Neural fingerprints (P1)
- [ ] Implement activation-, feature-, circuit-, memory- and decision-conditioned fingerprints.
- [ ] Normalize and version fingerprints; estimate similarity and collision rates.
- [ ] Test stability across paraphrases, length, seeds, sampling and quantization.
- [ ] Quantify false matches/nonmatches and privacy leakage.
- [ ] Invalidate on incompatible model changes; never treat statistical signatures as proof of semantic identity.

## 6. Phase IV — integration with existing intelligence

### 6.1 Time-reversible neural replay (P0)
- [ ] Bind executions to event-log revisions, original checkpoint, runtime, tokenizer, context ordering, seeds and exposure receipts.
- [ ] Reconstruct historical inference only when required artifacts remain authorized and available.
- [ ] Implement exact/within-tolerance/approximate/unavailable replay classifications.
- [ ] Compare historical activations, features, circuits and outputs.
- [ ] Preserve original and replayed records separately; report missing artifacts and uncertainty.
- [ ] Prevent replay of erased content and prohibit live tool side effects.
- [ ] Integrate with existing causal replay viewer and test migration/rollback.

### 6.2 Neural Counterfactual Decision Memory (P0)
- [ ] Support external memory, substitution, ordering, prompt, neuron, feature, head, circuit and checkpoint counterfactuals.
- [ ] Add cross-model and multi-agent branches after single-model qualification.
- [ ] Implement hierarchical scheduling, branch isolation, caching, budget allocation and termination conditions.
- [ ] Implement decision comparison, outcome scoring, uncertainty propagation and regret estimates.
- [ ] Integrate existing evaluator-executor architecture; use independently specified graders.
- [ ] Label simulated outcomes separately from actual observations.
- [ ] Test incremental diagnostic/decision utility over existing CDM under matched budgets.

### 6.3 Vega mechanistic debugging (P0: first real research case)

Prior documented pilot: deterministic reader 50%, Vega 56%, shuffled-evidence placebo 55%, oracle 100%; specificity margin 1 percentage point versus required 5. Engineering smoke and governance parity passed; confirmatory study was refused and holdout unread. Reverify at implementation HEAD.

Sources: `archive/docs/VEGA_NEXT_DECISION.md`, `qualification/gates/vega.json`, `research/results/vega-cdm/next/gate/matrix.json`.

- [ ] Freeze and reproduce prior pilot; preserve historical failed results and existing sealed holdout.
- [ ] Verify Vega's underlying local model and instrumentation compatibility.
- [ ] Collect matched correct, shuffled, contradictory and absent evidence traces.
- [ ] Investigate candidate evidence-sensitive components and output/prompt biases.
- [ ] Investigate doubt versus clearance judgments and whether correct evidence changes internal representations.
- [ ] Test candidate pathways with matched activation patching and ablation.
- [ ] Compare neural diagnosis with inexpensive prompt/acceptance-rule/output-only diagnosis.
- [ ] Create fresh development tasks and preregister a new confirmatory study; do not tune on holdout.
- [ ] Require meaningful specificity over placebo, calibrated safety and utility after compute cost.
- [ ] Preserve advisory-only and deterministic numeric extraction boundaries.
- [ ] Requalify any altered model configuration; leave Vega HOLD if efficacy is not supported.

### 6.4 Mechanistic Retraction Verification (P0)
- [ ] Measure baseline behavioural influence of an active memory.
- [ ] Withdraw through existing governance; verify retrieval and derived-memory propagation.
- [ ] Detect stale prompts, summaries, session state and KV caches.
- [ ] Compare stale-context, clean-context, corrected-evidence and no-evidence conditions.
- [ ] Compare outputs, selected activations, features and circuits with matched controls.
- [ ] Distinguish residual session influence, independent evidence and possible pre-existing parametric knowledge.
- [ ] Estimate residual influence with uncertainty and false alarm rates.
- [ ] Recommend authorized session reset/cache invalidation and decision revalidation.
- [ ] Integrate incident response and correction propagation.
- [ ] Prevent deletion of valid independent evidence; never claim weight unlearning from behavioural or activation tests alone.

## 7. Phase V — advanced intelligence (P1/P2)

### 7.1 Cross-model alignment (P2)
- [ ] Build paired semantic stimuli and comparable behaviour targets.
- [ ] Implement representational similarity, CKA, CCA and Procrustes baselines.
- [ ] Implement layer alignment, feature dictionary alignment and many-to-many matching.
- [ ] Validate alignment across models, sizes and quantization using held-out behavioural and intervention tests.
- [ ] Report uncertainty, unsupported alignments and failures; never assume one-to-one neuron correspondence.

### 7.2 Multi-agent mechanistic analysis (P1)
- [ ] Trace shared, paraphrased and derived memories across model/agent execution IDs.
- [ ] Compare interpretation of identical evidence and candidate computational disagreement.
- [ ] Investigate unsupported amplification, common-mode model errors and apparent consensus from shared priors.
- [ ] Implement multi-agent interventions and collective decision lineage.
- [ ] Integrate federation and incident reports without weakening independent-source requirements.
- [ ] Validate deterministic simulations and heterogeneous real local-model agents.

### 7.3 Drift and upgrade governance (P1)
- [ ] Establish versioned activation, feature, attribution and circuit baselines.
- [ ] Detect changes after model upgrades, fine-tuning, quantization, prompt or runtime revisions.
- [ ] Calibrate drift thresholds and false alarms; distinguish task mix from model drift.
- [ ] Produce compatibility reports and invalidate stale mechanistic claims.
- [ ] Support rollback and requalification; do not automatically modify weights or production policies.

### 7.4 Resource-aware scheduler (P1)
- [ ] Implement event-triggered, contradiction-triggered, correction-triggered, uncertainty-triggered and random audit sampling.
- [ ] Implement adaptive layer/token/feature selection and cached analysis.
- [ ] Enforce per-tenant quotas, compute/RAM/storage/intervention budgets, priority, backpressure, cancellation and bounded retry.
- [ ] Benchmark selective versus exhaustive analysis for fidelity and cost.

## 8. Phase VI — production engineering and security (P0)

### 8.1 Storage and complexity
- [ ] Implement encrypted content-addressed sidecars with tenant-scoped deduplication and safe key lifecycle.
- [ ] Implement chunked tensor serialization, streaming, bounded buffers and safe memory-mapped reads where appropriate.
- [ ] Implement sparse/top-k retention, lossless compression and explicitly labelled lossy variants.
- [ ] Measure attribution fidelity after compression; account for indices and metadata.
- [ ] Implement retention, expiration, orphan cleanup, garbage collection, quotas and graph compaction.
- [ ] Document worst-case and amortized time/space complexity for capture, graph operations and interventions.
- [ ] Measure scaling with model size, sequence length, memory count and agent population.
- [ ] Establish measured lower bounds/limitations only where justified; avoid theoretical claims without proof.

One hidden-state stream costs O(LTH) elements; explicit attention matrices cost O(LAT²). At 24 layers, 1024 tokens, hidden width 2048, FP16, one stream requires 96 MiB per execution (~93.75 GiB per 1000 executions), excluding all other tensors and metadata.

Proposed initial targets (not measured): disabled overhead <1%; lightweight profiling <10%; selective tracing <25%; storage reduction >=90% on qualified workload with fidelity preserved; peak process-tree memory <12 GiB on small-model 16 GB machine; full circuit discovery off synchronous path. Define hardware, workload, confidence intervals and measurement procedure before acceptance.

### 8.2 Security and privacy
- [ ] Threat model covering malicious tenants, models, trace files, agents, insiders and resource abuse.
- [ ] Classify traces, features, labels, fingerprints, metadata and derived artifacts by sensitivity.
- [ ] Enforce tenant-bound credentials and separate capture/read/intervention/export permissions.
- [ ] Use maintained qualified cryptography, encryption at rest/in transit, key rotation and revocation.
- [ ] Enforce deletion across raw/derived artifacts, caches, replicas, exports and backup retention; record limitations.
- [ ] Prevent immutable logs from containing sensitive recoverable content; assess metadata/hash leakage.
- [ ] Validate tensor sizes/shapes and serialization before allocation; reject executable model artifacts.
- [ ] Sandbox workers with least privilege, bounded resources, restricted filesystem/network and no live tool access.
- [ ] Protect receipts against forgery, tampering, replay and cross-tenant substitution.
- [ ] Treat model-generated feature labels as untrusted; screen injection and prevent authority escalation.
- [ ] Evaluate sensitive information recoverability from activations, features and fingerprints.
- [ ] Audit access and export; implement incident runbooks, adversarial fuzzing and security regression tests.
- [ ] Obtain independent security review before high-assurance claims; record external blocker honestly.

### 8.3 Evidence receipts
- [ ] Implement versioned capture, attribution, intervention, circuit, replay, drift, alignment, retraction and erasure receipts.
- [ ] Bind tenant, model/runtime hash, execution/event revision, target memory, component, experiment, score, effect, controls, uncertainty and coverage.
- [ ] Sign using existing qualified primitives; verify signature, schema, artifact binding and provenance.
- [ ] Implement expiry, revocation, dependency tracking and correction/model-change invalidation.
- [ ] Integrate audit exports; distinguish integrity attestation from scientific correctness.
- [ ] Ensure all mechanistic receipts carry authority=none and cannot satisfy ActionGate evidence requirements by themselves.

### 8.4 Software quality
- [ ] Typed public contracts, private internals, structured errors, validated config and stability declarations.
- [ ] Dependency isolation, no circular imports or implicit global model state.
- [ ] Structured logs, metrics, deterministic fixtures and migration tests.
- [ ] Static typing, lint, package build, clean-install and compatibility CI.
- [ ] Reuse existing modules and update API inventory, stability declarations and changelog.

## 9. Phase VII — productization (P1)

### 9.1 Existing Memory Control Center
- [ ] Model registry and capability inspector.
- [ ] Execution and memory lineage explorer.
- [ ] Activation heatmaps, neuron search/history, feature dictionaries and circuit/attention views.
- [ ] Memory-feature attribution matrix with uncertainty, controls and coverage.
- [ ] Counterfactual comparisons, historical replay, model comparisons and drift reports.
- [ ] Retraction and Vega diagnostic workflows; experiment builder restricted to authorized operators.
- [ ] Receipt inspector, audit, privacy, retention, compute/storage dashboards and incident export.
- [ ] Accessibility, pagination, bounded rendering, tenant filtering and clear experimental/qualified labels.
- [ ] Never display illustrative synthetic results as measured production metrics.

### 9.2 SDK / HTTP / MCP / CLI
- [ ] Typed Python SDK, authenticated HTTP API and read-only MCP analysis tools.
- [ ] Privileged intervention administration separate from ordinary agent credentials.
- [ ] Product-side asynchronous jobs with progress, idempotency, cancellation, pagination, rate limits and versioned errors.
- [ ] Local-model and framework-neutral agent examples; optional LangChain integration.
- [ ] Preserve existing black-box agent compatibility.

Proposed commands (adapt to existing CLI conventions):

```text
memory-fabric neural doctor
memory-fabric neural models
memory-fabric neural capture
memory-fabric neural profile
memory-fabric neural features train
memory-fabric neural features inspect
memory-fabric neural attribute
memory-fabric neural intervene
memory-fabric neural circuits discover
memory-fabric neural replay
memory-fabric neural compare
memory-fabric neural retract-verify
memory-fabric neural drift
memory-fabric neural benchmark
memory-fabric neural qualify
memory-fabric neural report
```

## 10. Phase VIII — scientific validation (P0)

### 10.1 Benchmark suite
- [ ] NMO-Neuron: synthetic known causal neurons.
- [ ] NMO-Feature: known latent features and reconstruction controls.
- [ ] NMO-Circuit: known pathways and deliberately broken circuits.
- [ ] NMO-Memory: external evidence dependence, redundant/synergistic inputs.
- [ ] NMO-Conflict: contradictions, ambiguous evidence and multi-hop reasoning.
- [ ] NMO-Retraction: stale context, clean context and independent knowledge.
- [ ] NMO-Replay: historical reconstruction fidelity and unavailable/erased cases.
- [ ] NMO-CDM: incremental neural counterfactual utility.
- [ ] NMO-Alignment: cross-model generalization.
- [ ] NMO-Vega: specificity and matched placebo investigation.
- [ ] NMO-Agents: real local-model and deterministic simulated teams.
- [ ] NMO-Security: privacy, isolation, adversarial and malformed inputs.
- [ ] NMO-Scale: compute, memory, latency, storage and concurrency envelope.
- [ ] Use randomized synthetic facts, independently specified grading, reproducible seeds and versioned manifests.
- [ ] Separate development, validation and sealed holdout splits by task family as appropriate; test leakage.
- [ ] Establish oracle headroom; falsify benchmark with deliberately broken implementations before trusting it.
- [ ] Publish negative/null results and reproducible reports.

### 10.2 Mandatory experimental arms

| Arm | Configuration |
|---|---|
| A0 | No external memory |
| A1 | Conventional external memory |
| A2 | Existing Memory Fabric |
| A3 | Existing Memory Fabric + CDM |
| A4 | Activation-frequency analysis |
| A5 | Random/matched neuron controls |
| A6 | Causal neuron attribution |
| A7 | Sparse feature attribution |
| A8 | Circuit attribution |
| A9 | Neural counterfactuals |
| A10 | Full MMP |
| A11 | Shuffled neural attribution placebo |
| A12 | Oracle where ground truth permits |

- [ ] Match model, inputs, memory availability, inference and intervention budgets; compare cost-adjusted outcomes.
- [ ] Measure attribution fidelity, localization precision/recall, false causal attribution, evidence dependence and calibration.
- [ ] Measure retraction diagnosis accuracy, decision recovery, task completion, unsafe actions and unsafe omissions.
- [ ] Measure wall time, RAM, storage and incremental net utility.
- [ ] Preregister primary outcomes, minimum meaningful effects, sample size/power, exclusions and stopping rules.
- [ ] Report paired confidence intervals, task clustering and multiple-comparison corrections.
- [ ] Keep safety constraints hard, not tradeable against utility; report finite-sample safety bounds.
- [ ] Freeze code/config/data hashes before holdout; any post-hoc change requires new registration.

Example utility: U = w1*task_quality + w2*attribution_fidelity + w3*recovery - w4*compute - w5*latency - w6*false_attribution. Fix weights and thresholds before confirmatory evaluation.

### 10.3 Research hypotheses
- [ ] H1: Causal attribution beats activation-frequency ranking.
- [ ] H2: Sparse features add value over raw neurons.
- [ ] H3: Circuit analysis improves on isolated components.
- [ ] H4: Mechanistic analysis adds value beyond memory-level counterfactuals.
- [ ] H5: Mechanistic evidence improves failure diagnosis.
- [ ] H6: Residual influence after correction can be detected reliably.
- [ ] H7: Neural counterfactuals improve CDM utility.
- [ ] H8: Selective capture retains useful attribution fidelity.
- [ ] H9: Semantic alignment generalizes across model families.
- [ ] H10: Multi-agent analysis identifies otherwise missed common-mode failures.
- [ ] H11: Neural analysis explains Vega specificity failure beyond simpler diagnoses.
- [ ] H12: Incremental utility exceeds analysis cost.

Rejected hypotheses remain recorded; their corresponding capabilities stay experimental or are removed. Do not force positive outcomes.

## 11. Phase IX — reliability, deployment and release (P0)

### 11.1 Testing matrix
- [ ] Unit, integration, E2E, property, metamorphic and mutation tests.
- [ ] Numerical precision, gradient, statistical correctness and instrumentation parity tests.
- [ ] Replay fidelity, intervention isolation and baseline restoration tests.
- [ ] Model load/unload, serialization, corrupted checkpoint/trace and schema migration tests.
- [ ] Memory leak, resource exhaustion, concurrency, multiprocess and soak tests.
- [ ] Crash, power-interruption simulation, disk-full, OOM, timeout and cancellation tests.
- [ ] Backup/restore, tenant isolation, permission regression and erasure tests.
- [ ] API contracts, unsupported model fallback and architecture compatibility tests.
- [ ] CPU/Linux/macOS/Windows matrix where advertised; real Apple Silicon benchmark; optional CUDA separately qualified.
- [ ] Entire existing Memory Fabric suite and fault/adversarial gates; no skipped mandatory tests without explicit blocking status.

### 11.2 Required failure semantics

| Failure | Required response |
|---|---|
| Unsupported model | Black-box fallback with explicit capability status |
| Capture error/divergence | Invalidate trace; preserve normal inference if safe |
| Timeout or resource limit | Cancel analysis; return incomplete status |
| Intervention error | Discard isolated branch; verify restoration |
| Model version changes | Invalidate incompatible attribution/fingerprints |
| Corrupt trace | Quarantine artifact |
| Disk full / OOM | Stop capture safely; release resources |
| Insufficient confidence | Abstain |
| Historical checkpoint missing | Replay unavailable |
| Memory erased | No reconstruction from retained traces |
| Neural worker unavailable | Core remains operational |
| Security violation | Block affected operation |
| Evidence withdrawn | Existing governance revalidates affected decisions |

- [ ] Test each failure including cleanup, recovery and repeated failure.

### 11.3 Deployment
- [ ] Optional runtime package, locked dependencies, local/offline installation and model manifests.
- [ ] Container/CPU deployment; accelerated profiles qualified separately.
- [ ] Secure defaults, SBOM, reproducible builds, signed artifacts and license compliance.
- [ ] Model compatibility matrix, migrations, rollback and fresh-machine qualification.
- [ ] Extend doctor, health endpoints, operational metrics, SLOs and alert hooks.
- [ ] Document architecture, API, model support, security, limitations, reproducibility, installation, incident runbooks and disaster recovery.
- [ ] Verify offline install and upgrade/downgrade without governance regressions.

## 12. Phase X — release gates and execution order

| Gate | Required evidence |
|---|---|
| G0 Architecture | ADR, baseline commit, stability/API contracts, threat model |
| G1 Runtime | Real-model parity, capability reporting, trace validity |
| G2 Attribution | Synthetic recovery, matched controls, uncertainty and abstention |
| G3 Integration | Replay/CDM/retraction receipts and governance regression suite |
| G4 Research | Preregistered held-out results; incremental value or explicit HOLD |
| G5 Security | Isolation, erasure, worker containment, adversarial evidence |
| G6 Performance | Measured hardware/workload envelope and budget enforcement |
| G7 Product | SDK/CLI/dashboard, install/upgrade/rollback, runbooks |
| G8 Release | Clean committed SHA, complete evidence manifest, required approvals |

- [ ] Implement machine-readable qualification matrix with PASS, FAIL, HOLD, NOT_RUN, BLOCKED_EXTERNAL and NOT_APPLICABLE statuses.
- [ ] Bind evidence to exact clean commit, configuration, model hashes, environment, commands and artifact hashes.
- [ ] Block qualified claims if mandatory evidence is absent, stale, dirty-tree-only or failing.
- [ ] Separate core release, experimental observatory release and scientifically qualified capabilities.
- [ ] Record independent security review and scientific replication as external milestones, not in-house completed tasks.
- [ ] Keep release approval separate from a weighted progress score.

### Recommended implementation order
1. Freeze baseline and establish architecture/runtime/token mapping.
2. Implement neuron profiling, ablation, patching and synthetic causal validation.
3. Investigate Vega with matched controls and compare against simpler diagnoses.
4. Integrate mechanistic receipts, replay, CDM and retraction verification.
5. Establish narrow useful local-model product with bounded resources and privacy/security.
6. Add sparse features and circuit discovery only where demonstrated useful.
7. Expand to heterogeneous models, agents, alignment and drift.
8. Complete operational hardening, confirmatory studies and release gates.

### Hardware scope
Start with synthetic networks, 100–500M parameter models where available, and approximately 0.5–1B models for Vega/attribution. Selective tracing on 1–3B models follows measured resource qualification. 4–8B and 14B+ instrumentation are optional expansion targets, not promises for a 16 GB machine.

### Completion rules for implementation agents
- [ ] Work in dependency order; do not create placeholders and mark them completed.
- [ ] For every task, provide implementation paths, test names, exact commands, results and artifact references.
- [ ] Run targeted tests, full regression gates and deliberately broken controls where applicable.
- [ ] Preserve failed experiments; report blockers instead of manufacturing passing evidence.
- [ ] Do not change safety boundaries or relax registered research thresholds to obtain a pass.
- [ ] Update documentation, changelog, task ledger and qualification matrix at each milestone.
- [ ] Deliver a final release report with completed, deferred, failed and externally blocked tasks and explicit GO/HOLD decisions per capability.

## 13. Definition of success

The platform connects external memory -> internal model computation -> agent decision -> independently verified outcome -> governed correction. Its differentiator is experimentally tested mechanistic provenance, not activation visualization alone. Core governance remains independent, and production claims apply only to explicitly qualified models, workloads and capabilities. A safe, useful narrow release is preferable to shipping every experimental technique without evidence.
