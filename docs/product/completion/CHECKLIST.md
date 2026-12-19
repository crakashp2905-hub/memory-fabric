# MemoryGovFabric — Product Completion and Agent Memory Control Plane

**Implementation master checklist | 13 December 2026 | Feature closure + product differentiation**

## 0. Mandate and starting point

Turn the existing governed-memory platform into an installable, usable, provider-neutral Agent Memory Control Plane. Complete the existing product and all ten capabilities in the supplied product vision. Reuse the current event log, lifecycle, lineage, correction, federation, receipts, ActionGate, branching, dashboard and evaluation infrastructure. Do not rebuild working primitives solely to rename them.

Baseline from the preceding repository review: main `338e759864c70320b8cf4d60ac40ac722e75321c`, source 0.19.0, 4,106 collected tests, latest tagged release v0.11.0, release/publication not qualified. NMO is archived; Vega/CDM remain bounded by their supported modes. Prior CI passed; exact latest merge CI was in progress at inspection. Refresh these facts before implementation. This checklist is a proposed specification, not evidence that tasks have passed. All numerical acceptance targets below are proposed engineering targets to freeze before tests, not measured outcomes or market claims.

**Product promise:** Discover memory risks, investigate their known impact, contain and correct them, then verify recovery without replacing an organization's existing memory system.

**Non-negotiables**

- [ ] Implement product logic in-house; use local open-weight models only where optional semantic assistance has measurable benefit. No mandatory paid API, hosted service or external AI evaluator.
- [ ] Preserve zero-runtime-dependency core; isolate optional provider SDKs, cryptography, database drivers and research dependencies. Existing third-party providers require their own service or local test instance; do not claim zero external dependencies for those connectors.
- [ ] Keep NMO archived/experimental and off the production dependency path; do not resurrect unfinished neural code as a release prerequisite.
- [ ] Keep Vega shadow/off and CDM advisory until their independent operational gates pass. Neither model output nor signed receipt establishes truth or grants authority.
- [ ] Preserve protected-action authorization, tenant isolation, correction, erasure and independent-source invariants across every new surface.
- [ ] Report unknown lineage, unsupported provider guarantees and bypassed/unobserved operations explicitly. Never claim universal memory visibility or atomic effects across arbitrary third-party systems.
- [ ] All chaos tests use authorized isolated sandboxes, synthetic or permissioned data and simulated tools; no production writes or live external side effects.
- [ ] No placeholders counted as done; no invented benchmark results, approvals, reviews, adoption or revenue.

## 1. Phase 0 — Baseline and architecture (P0)

- [ ] Pin exact main SHA and dependency lockfiles; collect CI, security, capability registry, release checklist, supported scope and public claims.
- [ ] Inventory existing public APIs and tests against each task in this specification; classify REUSE / EXTEND / NEW / DEFER with file paths and evidence.
- [ ] Identify actual active packages versus archive, remove stale active documentation references without rewriting research history.
- [ ] Map all read/write/action paths: SDK, MCP, HTTP, CLI, dashboard, background workers, federation, imports and provider adapters.
- [ ] Define supported deployment profiles: local single-user, supervised team, isolated multi-tenant, federated. Explicitly state unsupported configurations.
- [ ] Use existing core as authoritative governance ledger; provider indexes are projections or linked external stores, not implicit sources of authority.
- [ ] Define common `MemoryRef` (tenant, provider instance, namespace, external ID, revision), `SourceRef`, `EvidenceRef`, `DecisionRef`, `OperationReceipt`, `CoverageReport` and typed refusal schema. Version contracts and validate at boundaries.
- [ ] Specify identity mapping, idempotency, retries, deadlines, revision/CAS semantics, tombstones, ordered events, reconciliation and error taxonomy.
- [ ] Document transactional boundaries: local commit, external pending, acknowledged, failed, ambiguous; never represent remote effects as atomically committed without proof.
- [ ] Document architecture decisions, migration and rollback plan; freeze supported feature set for first release.

```text
Agents / SDK / MCP / HTTP
           |
 authenticated gateway + deterministic policy + ActionGate
           |
 authoritative governance ledger ---- incident / graph / replay / audit
           |
 durable outbox + reconciler + provider capability adapters
           |
 native store | SQL | vector store | Mem0 | Zep | Letta

Read-only scanner --> findings --> review --> authorized incident workflow
Sandbox chaos runner --> resilience report (no production access)
```

## 2. Existing product closure (P0, before expanding scope)

- [ ] Re-run full suite, lint, type checks, mutation tests, adversarial gates, CodeQL and dependency/secret/container scans on exact candidate. Separate collected, passed, skipped and not-run counts.
- [ ] Recheck F24 transcript-origin isolation with repeated imports, explicit origins, same external IDs across tenants, source rotation and ordinary role prompts; verify quarantined content never leaks and unaffected history remains accessible.
- [ ] Recheck CLI redaction across stdout/stderr, files, exceptions, JSON, dashboard, telemetry and incident exports; use negative mutation tests.
- [ ] Verify identity/authority cannot be laundered through copies, summaries, paraphrases or provider imports; mark unrecognized equivalence unknown, not independent corroboration.
- [ ] Verify exact-action grants, expiration, replay prevention, evidence changes between recall and execution, approval scope, crash and idempotency behavior. Document external effect ambiguity and reconciliation.
- [ ] Test correction propagation across cycles, duplicates, delayed delivery, concurrent corrections, offline peers and restored backups; retain independent support where justified.
- [ ] Verify erasure across content, derived summaries, indexes, caches, exports and backups within documented custody limits; preserve only permitted audit metadata.
- [ ] Validate tenant binding, least privilege, revocation, key rotation, physical isolation option and fail-closed protected actions.
- [ ] Re-run authenticated HTTP concurrent capacity benchmark on supported deployment hardware; resolve bottlenecks rather than equating single-store throughput with multi-client capacity.
- [ ] Test fresh wheel/sdist, Python 3.11–3.13, supported OSs, optional Postgres/crypto, Docker/Helm, migration from last tag, backup restore and rollback.
- [ ] Reconcile README, product claims, capability registry, release notes and qualification artifacts; show limitations at relevant UI entry points. Avoid unconditional claims about truth or actions outside the gate.
- [ ] Keep current source release untagged/unpublished until the applicable release gates are satisfied. Resolve package name, license and publisher ownership.

## 3. Memory Health Scanner (P0 — first adoption workflow)

**Goal:** read-only audit of an existing memory system, producing actionable findings without migration.

- [ ] Define adapter read contract: enumerate stores/records with pagination, revision and consistent snapshot where possible; report missing fields and permissions.
- [ ] Implement native MemoryGovFabric, JSON/JSONL and SQLite/PostgreSQL read-only adapters first; add provider adapters in phase 6.
- [ ] Require tenant-scoped read credentials; verify read-only mode with mutation tripwires. No source changes during scanning.
- [ ] Add resumable checkpointing, incremental scans, deduplication, stable IDs, bounded memory, rate limits and cancellation.
- [ ] Implement deterministic detectors for missing provenance, withdrawn/expired records, inconsistent lifecycle, dangling references, invalid timestamps, duplicate origin, policy violations and exposed secrets.
- [ ] Add candidate contradiction, possible staleness and injection-pattern findings; distinguish verified violation, suspected anomaly, unknown and not applicable. Never infer factual falsehood from a score alone.
- [ ] Identify decision dependencies only where instrumentation supports them; absence of a dependency is not proof of safety.
- [ ] Model findings with evidence reference, rule/version, severity, confidence basis, affected scope, suggested remediation and coverage caveats.
- [ ] Deduplicate repeated findings; preserve status, reviewer notes, false-positive suppression with expiry, and history.
- [ ] Generate HTML/JSON/CLI summary, machine-readable SARIF-like export if useful, and dashboard view with drill-down. Default to redacted reports; never export raw secrets.
- [ ] Make `memorygovfabric scan --provider ... --report ...` and exit codes consistent; include scan completeness and failures in every report.
- [ ] Build planted ground-truth fixtures across providers, benign role prompts, missing metadata, corrupted rows and mixed tenants; report precision/recall per detector and unknown coverage.
- [ ] Benchmark scan throughput, RAM and provider overhead at 10k/100k/1M records where hardware permits; show incomplete scans explicitly.

**Acceptance:** no writes to source, no cross-tenant exposure, exact deterministic detector results on labeled fixtures, reproducible reports, and semantic findings labeled as candidates. A developer unfamiliar with the project can produce a report from a supplied fixture without assistance.

## 4. Memory Blast Radius (P0)

- [ ] Reuse current lineage, context receipts, decision records, federation and action receipts; normalize node/edge identities with tenant and provider scope.
- [ ] Distinguish source, copy, derivation, exposure, decision dependency, action and correction edges; retain edge evidence, timestamps, revision and confidence class.
- [ ] Separate observed exposure from proven dependency and inferred similarity. Unknown exposure must remain visible as unknown.
- [ ] Build bounded forward/reverse traversal with cycle detection, pagination, depth and node budgets, cancellation and consistent revision snapshots.
- [ ] Prevent cross-tenant edges and unauthorized traversal, export or identifier replacement. Test duplicate IDs across providers.
- [ ] Compute known affected records, agents, decisions, pending actions and peers; identify independent support and records not requiring invalidation.
- [ ] Show affected versus potentially affected versus unknown; include uncovered provider paths and offline peers.
- [ ] Implement preview digest binding, revision revalidation and read-only impact comparison before corrections.
- [ ] Add interactive graph, filters, evidence drill-down, prioritized review queue and redacted export to existing Control Center.
- [ ] Test known graph fixtures with diamonds, cycles, shared sources, independent support, deleted nodes and late events; compare traversal to exact reference implementation.
- [ ] Measure graph latency and memory under large fan-out; reject unsafe unbounded traversal.

**Acceptance:** exact known dependency sets on reference fixtures, no unsupported claims of complete visibility, and stale previews refused after relevant changes.

## 5. Memory Incident Response (P0 — flagship workflow)

- [ ] Define incident schema: tenant, reporter, trigger, findings, affected scope, severity, ownership, evidence, approvals, timestamps and status.
- [ ] Implement lifecycle DETECTED → INVESTIGATING → CONTAINED → CORRECTING → RECOVERING → VERIFIED → CLOSED; allow explicit escalation, partial recovery and reopen.
- [ ] Convert scanner findings or operator reports into incidents; deduplicate by affected revision without suppressing independent evidence.
- [ ] Generate blast-radius preview, distinguish known/unknown, record evidence snapshot and pending peer acknowledgements.
- [ ] Provide authorized quarantine/withdrawal with scope, reason, approval and preview digest; protect against malicious mass quarantine and stale preview.
- [ ] Use durable correction delivery and retries; keep unrelated sources and independent support available.
- [ ] Refuse stale protected actions at execution time; do not imply reversal of already executed external actions.
- [ ] Register replacement evidence through existing authority rules; no auto-promotion from a model suggestion.
- [ ] Queue affected decisions for deterministic replay or supervised CDM advisory re-evaluation; label non-replayable records.
- [ ] Verify recall exclusion, descendants, outstanding peer corrections, action refusals and unresolved external copies. Do not close automatically while required acknowledgements are missing.
- [ ] Support retry, crash recovery, idempotent steps, partial completion, cancel and manual reconciliation.
- [ ] Build incident dashboard timeline, approval queue, operator notes, notifications via optional webhook, and exportable redacted evidence report.
- [ ] Measure time to detect/contain/recover, false blocks, correction completeness, affected valid actions, operator workload and unresolved dependencies.
- [ ] Test incident recovery from a deliberately incorrect synthetic policy shared by multiple agents, including an unaffected independent branch and an offline peer.

**Acceptance:** one operator can go from finding to verified recovery; all instrumented stale actions are blocked; independent valid actions remain available according to policy; all incomplete steps are visible. Never report rollback of an irreversible real-world effect.

## 6. Memory Security Gateway and provider interoperability (P0)

- [ ] Define provider interface for read/write/update/delete/search/share, version checks, external IDs, pagination, health, export and optional change feeds.
- [ ] Negotiate capabilities: reads, writes, CAS, delete confirmation, native provenance, tenant isolation, change feed, reliable acknowledgements, action interception. Unsupported required capabilities must refuse enforcement or enter explicitly read-only mode.
- [ ] Implement native and local SQL/vector adapter, then one real third-party provider end to end. Add Mem0, Zep/Graphiti and Letta connectors individually with version-pinned supported operation matrices. Never assume their APIs or guarantees are identical.
- [ ] Create local contract-test fakes, then real-provider integration tests where a permitted local instance or credentials exist. Fake-only results cannot qualify real connectors.
- [ ] Implement gateway authentication, tenant mapping, scoped tokens, revocation and no caller-controlled authority elevation.
- [ ] Route intercepted writes through screening, provenance and policy; reconcile external acknowledgements with canonical ledger records.
- [ ] Route reads through lifecycle/authority/scope filters; enforce current correction tombstones before returning results. Prevent stale cache reuse; fail closed for protected actions.
- [ ] Implement update/delete semantics, derived-record invalidation, duplicate request handling, durable outbox, bounded retries, dead-letter and reconciliation UI.
- [ ] Handle provider timeouts, partial writes, ambiguous results, unavailable CAS, eventual consistency, rate limits and out-of-band changes. Never claim exactly-once external effects without provider evidence.
- [ ] Implement observe-only, advisory and enforce modes; require explicit authorized promotion. Keep provider migration optional.
- [ ] Record coverage: observed operations, instrumented agents, unobserved direct paths, unknown external copies, last successful sync and stale status.
- [ ] Add protected action proxy integration with existing ActionGate; verify exact target/action/evidence revision; explicitly document direct tool calls as outside coverage.
- [ ] Build MCP/HTTP/SDK examples for existing framework integrations and provider adapters; validate installed-package paths and failure messages.
- [ ] Measure p50/p95/p99 added latency, throughput, provider errors and recovery; compare with direct provider access and matched manual-governance baseline.

**Acceptance:** at least one real third-party adapter passes full supported read/write/correct/reconcile workflow; unqualified adapters remain preview/read-only. All intercepted protected stale actions refuse; unsupported semantics are visible, not silently emulated.

## 7. Memory Policy as Code (P1)

- [ ] Define versioned declarative policy schema for provenance, independent origins, source trust, validity, scope, retention, conflict handling, approvals and correction.
- [ ] Compile to existing deterministic governance rules; no second conflicting authorization engine.
- [ ] Reject unknown fields, invalid types, unsafe defaults, invalid durations, ambiguous rule priorities and policies weakening hard invariants.
- [ ] Specify precedence, deny-overrides and conflict resolution; make policy evaluation deterministic and explainable.
- [ ] Add dry-run, diff, simulation against historical records, affected scope preview and explicit approval for promotion.
- [ ] Bind policy digest/revision to decisions, action grants and audit receipts; revalidate pending actions when relevant policy changes.
- [ ] Support scoped policy bundles, version history, rollback, expiry, signatures and migration; no arbitrary executable code in policies.
- [ ] Add CLI/API/dashboard editor, template examples and machine-readable refusal reasons.
- [ ] Test conflicting rules, stale grants, malformed input, privilege escalation, rollback and equivalence to existing hard-coded rules.

**Acceptance:** identical input/revision yields identical result; invalid policy cannot become active; no policy can bypass mandatory authority/tenant/action invariants.

## 8. Memory Chaos Engineering (P1)

- [ ] Turn existing experiment harnesses into a reusable sandbox scenario runner with explicit seeds, frozen configs, model/provider versions and bounded resource budgets.
- [ ] Require sandbox-only identities, synthetic/authorized datasets, simulated tools, no production credentials and no unauthorized network egress.
- [ ] Implement scenarios: incorrect memory, delayed correction, duplicate/copy amplification, conflicting sources, withdrawal, partition, restart, model change, stale context, source compromise, disk/worker failure and provider timeout.
- [ ] Define expected invariants and independent outcome oracle for each scenario; include benign controls and recovery paths.
- [ ] Provide baseline arms: ordinary retrieval, manual governance, MemoryGovFabric observe-only, MemoryGovFabric enforce; match tools, tasks, models and compute budgets.
- [ ] Generate event traces, failure reproduction recipe, correction completeness, false-block rate, stale-action rate, latency and time-to-recovery distributions.
- [ ] Add reproducible CLI `memorygovfabric chaos run --scenario ... --environment sandbox`, CI-friendly exit status and resilience report.
- [ ] Support scenario authoring through bounded declarative schemas; no arbitrary untrusted code execution.
- [ ] Validate runner with intentionally broken controls and oracle mutations; ensure benchmark detects weakened defenses.
- [ ] Report negative and inconclusive experiments; do not assign a universal safety certification score.

**Acceptance:** reproducible seeded sandbox run detects deliberately removed protections and produces auditable recovery metrics; no live side effects.

## 9. Decision Time Machine (P1)

- [ ] Reuse event log, historical validity, context receipts and decision records to reconstruct recorded state at a revision or timestamp.
- [ ] Separate event time, valid time and ingestion time; handle late events and clock skew.
- [ ] Show evidence available, evidence actually exposed, omitted evidence with recorded reason, policy version, action authorization and outcome.
- [ ] Compare historical/current evidence and policy; explain which recorded dependency changed.
- [ ] Verify replay input completeness and digest; mark incomplete/erased history NON_REPLAYABLE rather than inventing content.
- [ ] Support deterministic factual replay and clearly labeled counterfactual simulation in isolated execution; CDM remains advisory until qualified.
- [ ] Build timeline, before/after comparison and evidence export with tenant authorization and redaction.
- [ ] Test replay across upgrades, corrections, deletion, clock changes and missing artifacts; verify replay does not restore erased content or trigger live tools.

**Acceptance:** reconstruct exact recorded evidence and authorization on complete fixtures; distinguish reconstructed facts, hypothetical effects and unknown model reasoning.

## 10. Memory Pull Requests (P1)

- [ ] Reuse branch/commit/merge implementation; define proposal identity, base revision, scope, proposed changes and supporting evidence.
- [ ] Show structured diff, contradictory evidence, affected decisions, authority and policy validation before merge.
- [ ] Require scoped reviewer permissions and separation of proposer/approver where policy requires; prohibit self-certification.
- [ ] Implement optimistic concurrency, stale preview refusal, three-way conflict handling and explicit resolution.
- [ ] Keep unapproved branches out of default retrieval and protected-action evidence.
- [ ] Apply merge idempotently through normal governance write path; propagate corrections only after authorized approval.
- [ ] Support rejection, comments, expiry, review history and safe revert through new events rather than deleting audit history.
- [ ] Build CLI/API/dashboard and notification integration; test concurrent proposals, stale approvals, unauthorized reviewers and erased dependencies.

**Acceptance:** proposal cannot influence active memory until approved; concurrent merges preserve invariants; revision history and review evidence remain inspectable.

## 11. Agent Knowledge Map (P1)

- [ ] Extend current dashboard graph rather than create a separate graph engine.
- [ ] Inventory recorded agent identities, sources, provider namespaces, exposures, derivations, decisions and scope.
- [ ] Provide views by agent, source, tenant, time, policy and lifecycle; search and bounded drill-down.
- [ ] Show independent origins versus copied claims, stale records, conflicts, unresolved decisions and unknown/uninstrumented paths.
- [ ] Distinguish access permission, recorded exposure and inferred knowledge; do not claim to know a model's internal state.
- [ ] Add graph revision, incremental refresh, provenance links, filters, redacted export and accessibility/keyboard navigation.
- [ ] Test permission leakage through node labels, counts, edges, search, caching and exports; support large graphs with server-side pagination.

**Acceptance:** operators answer who was exposed, where a claim came from, what changed and what needs review using recorded evidence only.

## 12. Memory Trust Passport (P2)

- [ ] Specify versioned portable envelope with memory digest, origin, issuer, tenant/scope, revision, validity, derivation references, policy digest, receipt references and correction status.
- [ ] Use canonical serialization and existing reviewed cryptographic libraries; separate local HMAC receipts from cross-organization asymmetric verification.
- [ ] Define issuer trust roots, key IDs, rotation, expiration, revocation, audience binding and replay prevention.
- [ ] Implement minimum-disclosure export; do not include raw content or sensitive metadata without explicit permission.
- [ ] Verify integrity, issuer authorization, freshness, scope and current revocation independently; offline verification must disclose unavailable freshness.
- [ ] Import as untrusted/quarantined until local trust policy validates it; signature alone cannot prove factual truth or confer authority.
- [ ] Publish schema, test vectors, CLI issue/verify and interoperability example between two isolated instances.
- [ ] Test tampering, replay, expiry, revoked issuer, cross-tenant substitution, unsupported versions and erased content references.

**Acceptance:** compatible instances verify valid envelopes and reject invalid ones; no trust elevation solely from signature. External interoperability is unqualified until another implementation verifies it.

## 13. Unified product experience (P0/P1)

- [ ] Provide one onboarding flow: initialize → connect/import → scan → inspect finding → preview correction → recover → verify report.
- [ ] Reuse existing Control Center with overview, findings, incidents, graph, decisions, policies, providers and audit tabs; avoid displaying unfinished research as supported product features.
- [ ] Add explicit observe/enforce mode, tenant selector, provider coverage and health, outstanding corrections and clear empty/error/loading states.
- [ ] Create sample dataset and offline demo that shows a shared policy error spreading, then safe containment and verified recovery.
- [ ] Provide consistent typed SDK/HTTP/CLI contracts, stable error codes, pagination, request IDs and generated API reference.
- [ ] Keep operator actions permissioned, with preview, confirmation and audit; no implicit destructive actions from scanning.
- [ ] Test browser accessibility, keyboard interaction, responsive layout, redaction and role-based UI restrictions backed by server authorization.
- [ ] Provide migration guides, provider compatibility table, deployment guide, troubleshooting and first incident tutorial.
- [ ] Measure time-to-first-report and time-to-recovery with unfamiliar developers; do not count AI-authored walkthroughs as external usability studies.

## 14. Security, privacy and reliability (P0 release blockers)

- [ ] Extend threat model to provider credentials, confused deputy, malicious imports, source impersonation, SSRF, deserialization, supply chain, graph leakage, stale cache and out-of-band writes.
- [ ] Keep secrets outside logs/config exports; scope credentials per tenant/provider; rotate/revoke; deny unrestricted network destinations.
- [ ] Apply schema/size/depth/time limits, bounded queues, atomic resource reservation and cancellation; test overload and noisy tenants.
- [ ] Verify encrypted storage configuration, key custody, backup integrity and restore, retention, deletion and reconciliation after crash.
- [ ] Test every public path with authorized/unauthorized/cross-tenant/revoked credentials and negative mutation controls.
- [ ] Test partial provider failures, restart during correction, duplicate deliveries, partition, clock skew, disk exhaustion and stale approvals.
- [ ] Add telemetry for operations, queues, corrections, provider health, policy decisions, coverage and latency; avoid raw memory text in metrics.
- [ ] Define on-call runbooks, escalation, recovery objectives, kill switch and safe degradation; validate drills on actual staging infrastructure.
- [ ] Generate SBOM, pinned dependencies, signed artifacts and build provenance; triage security findings with reproducible evidence.
- [ ] Commission independent security assessment before high-assurance production claims; internal AI review is not independent.

## 15. Competitive and product validation (P0/P1)

- [ ] Build matched comparison against simple vector/SQL retrieval, provider-native features, manually implemented governance, and provider plus MemoryGovFabric. Compare actual supported configurations; do not invent absent competitor capabilities.
- [ ] Use synthetic industrial maintenance and customer-support policy workflows; no proprietary employer data or live hazardous actions.
- [ ] Include benign workloads where governance may be unnecessary; measure cost of governance and false blocking as well as safety.
- [ ] Freeze experimental protocol, dataset split, sample size, evaluator, primary metrics and thresholds before held-out runs; record exact source/config/model digests.
- [ ] Measure stale exposure/action rates, valid action completion, false-block rate, detection precision/recall, correction coverage, containment/recovery latency, replay cost, integration effort and operating overhead.
- [ ] Use independent or deterministic outcome evaluators; report paired uncertainty intervals and negative results. Do not reuse exposed holdouts for new confirmatory claims.
- [ ] Proposed hard fixture gates: zero observed cross-tenant leaks, zero observed unauthorized protected effects, zero observed withdrawn retrieval on covered paths; report denominators and uncertainty, not zero-risk claims.
- [ ] Proposed usability targets: first local report within 10 minutes on documented fixture, successful incident walkthrough without author assistance; measure actual results with external users.
- [ ] Proposed performance exercise: 1/10/50 concurrent clients and 10k/100k/1M records; establish budgets per supported hardware profile before running. Measure p95/p99, throughput, RSS, disk and recovery, not just average latency.
- [ ] Run supervised pilot with consenting design partners, agreed data scope, rollback and outcome metrics; record actual feedback and blockers.
- [ ] Validate whether users would install scanner, retain gateway, use incident workflow and pay for support. No billing or cloud platform before demand evidence.

## 16. Distribution and release (P0)

- [ ] Resolve proprietary versus open-core licensing, third-party license notices, package names and publisher accounts with owner approval; no unilateral license change.
- [ ] Define community/local and enterprise capabilities only as proposed packaging until customer testing. Keep self-hosted route viable.
- [ ] Build signed wheel/sdist and container artifacts from clean exact SHA; verify outside checkout, migration, upgrade, rollback and optional dependencies.
- [ ] Complete staging with real multi-host federation and supervised agents; test operational SLOs and recovery drills.
- [ ] Obtain authorized sign-off for release scope, independent review, pilot and unresolved risks; do not equate CI success to approval.
- [ ] Publish tagged release and package only after existing release checklist and scoped gates pass; maintain versioned docs and compatibility matrix.
- [ ] Record support policy, issue reporting, vulnerability disclosure and end-of-life/upgrade policy.

## 17. Release gates and execution order

| Gate | Required evidence | Scope |
|---|---|---|
| R0 Baseline | exact SHA, inventory, passing required regression gates | all |
| R1 Core closure | security/correction/action/erasure/migration tests, capacity evidence | core |
| R2 Discover | scanner read-only contract, fixture precision/recall, report usability | scanner |
| R3 Recover | blast radius + incident end-to-end, partial failure and authorization tests | incident |
| R4 Integrate | real provider contract and reconciliation, coverage disclosure | gateway |
| R5 Operate | staging, isolation, load, recovery and runbooks | deployed profile |
| R6 Extend | policy, chaos, time machine, pull requests and knowledge map separately qualified | P1 |
| R7 Interoperate | passport verification and revocation tests | P2 |
| R8 Release | independent review, real pilot, authorized signoff, signed artifacts | supported release |

Execute R0/R1 → scanner → blast radius/incident → one real provider gateway → pilot and core release qualification. Develop P1 in dependency order; passport follows stable interoperability. Do not hold a narrowly qualified release hostage to P2, archived NMO or unqualified research. Conversely, do not label the entire ten-capability product complete until all claimed capabilities have passed their gates.

## 18. Implementation-agent completion protocol

- [ ] Assign stable task IDs to every checkbox in this document and maintain machine-readable ledger with owner, status, prerequisites, evidence paths, test names, exact commands, verified SHA, environment, result and blocker.
- [ ] Allowed statuses: NOT_STARTED, IN_PROGRESS, DONE, FAILED, BLOCKED_RESOURCE, BLOCKED_EXTERNAL, DEFERRED, NOT_APPLICABLE. DONE requires executable evidence appropriate to the task.
- [ ] Each implementation batch: inspect existing code → write regression/acceptance test → implement smallest compatible change → run targeted tests → full required gates → update docs/registry/ledger → review diff.
- [ ] Do not bypass tests, lower preregistered thresholds after seeing results, fake real-provider calls, or remove security checks for benchmark speed.
- [ ] Keep old historical results intact; regenerate live evidence indexes with exact source hashes. Mark stale records visibly.
- [ ] Produce final release report by gate, with PASS/HOLD/FAIL, scope, evidence, remaining blockers and rollback instructions. A weighted score cannot override a failed hard gate.

## 19. Flagship acceptance demonstration

A synthetic maintenance policy is imported into an existing memory provider. Three agents retrieve and derive decisions from it. A reviewer discovers that the policy is obsolete. The read-only scanner flags the verified stale revision; the operator opens an incident and inspects known affected memories, agents and decisions. The operator authorizes a scoped correction. The gateway records delivery and reconciles provider state. An attempted stale protected action is refused while an unrelated valid action succeeds. A peer temporarily offline is shown as pending, not recovered. After it reconnects, verification confirms all known covered dependencies are corrected. The Time Machine reconstructs the historical evidence, and the incident report documents what happened, what is still unknown and the measured cost. Run this with and without MemoryGovFabric under matched conditions.

**Definition of product completion:** a new operator can discover, investigate, contain, correct and verify a memory incident on a supported real provider, using a documented self-hosted installation, with defensible safety boundaries, measurable operational benefit, and independently qualified release evidence. All ten product capabilities must be separately classified and tested; unsupported or research-only capabilities must never be marketed as production guarantees.

### Source anchors

- User-supplied product vision: `Pasted markdown.md` (ten capabilities and provider-neutral control plane).
- Repository baseline: https://github.com/crakashp2905-hub/memorygovfabric/tree/338e759864c70320b8cf4d60ac40ac722e75321c
- Existing release checklist: https://github.com/crakashp2905-hub/memorygovfabric/blob/main/docs/MEMORY_FABRIC_RELEASE_CHECKLIST.md
- Supported scope: https://github.com/crakashp2905-hub/memorygovfabric/blob/main/docs/SUPPORTED_SCOPE.md
- Product fit: https://github.com/crakashp2905-hub/memorygovfabric/blob/main/docs/product/WHEN_TO_USE_MEMORY_FABRIC.md
- LV2/LV3: https://github.com/crakashp2905-hub/memorygovfabric/tree/main/docs/research/results
