# Stability, compatibility and capacity

What you can rely on, and in what way. Every product module declares its tier
in code (`__stability__`). `tests/test_stability.py` fails if this document and
the code disagree.

## The three tiers

| tier | promise | may change |
|---|---|---|
| **stable** | Public functions, classes, CLI commands, signatures and meanings stay compatible within a minor series. Incompatible changes require deprecation plus a CHANGELOG migration note. **Events written by any released version replay on every later version** ([VERSIONING.md](VERSIONING.md)). The canonical symbols and signatures are in [API_INVENTORY.json](API_INVENTORY.json). | Internals, private names (`_x`), wording of messages |
| **beta** | Used in production paths and tested, but new. Names may change in a minor version, always with a CHANGELOG entry. Events they write are covered by the replay guarantee like any other. | Signatures, defaults, output shapes |
| **experimental** | New mechanisms. **All opt-in**: nothing in the default path calls them unless you turn it on. | Anything, or removal |

Promotion needs evidence that the change in default behaviour helps,
and the owner's decision (AGENTS.md principle 9).

## Stable (59)

- `memgovfabric.__init__`
- `memgovfabric._fabric.__init__`
- `memgovfabric._fabric.access`
- `memgovfabric._fabric.common`
- `memgovfabric._fabric.core`
- `memgovfabric._fabric.federation`
- `memgovfabric._fabric.lifecycle`
- `memgovfabric._fabric.retrieval`
- `memgovfabric._fabric.sealing`
- `memgovfabric._fabric.sharing`
- `memgovfabric._fabric.writes`
- `memgovfabric._labs_redirect`
- `memgovfabric.adapters.__init__`
- `memgovfabric.adapters.context`
- `memgovfabric.adapters.mcp`
- `memgovfabric.adapters.tracing`
- `memgovfabric.adapters.transcripts`
- `memgovfabric.certificates`
- `memgovfabric.cli`
- `memgovfabric.dbtypes`
- `memgovfabric.demo`
- `memgovfabric.dispatcher`
- `memgovfabric.duplicates`
- `memgovfabric.enforcement`
- `memgovfabric.estimators`
- `memgovfabric.eventlog`
- `memgovfabric.events`
- `memgovfabric.explain`
- `memgovfabric.exposure`
- `memgovfabric.fabric`
- `memgovfabric.federation`
- `memgovfabric.governance.__init__`
- `memgovfabric.governance.cipher`
- `memgovfabric.governance.erasure`
- `memgovfabric.governance.firewall`
- `memgovfabric.governance.injection`
- `memgovfabric.governance.retention`
- `memgovfabric.governance.sensitive`
- `memgovfabric.identity`
- `memgovfabric.ids`
- `memgovfabric.integrity`
- `memgovfabric.justification`
- `memgovfabric.lineage`
- `memgovfabric.model`
- `memgovfabric.observability.__init__`
- `memgovfabric.observability.auth`
- `memgovfabric.observability.report`
- `memgovfabric.outbox`
- `memgovfabric.pgcompat`
- `memgovfabric.projections`
- `memgovfabric.protocol`
- `memgovfabric.relevance`
- `memgovfabric.requirement_graph`
- `memgovfabric.sdk`
- `memgovfabric.service`
- `memgovfabric.session`
- `memgovfabric.transport`
- `memgovfabric.txn`
- `memgovfabric.vectors`

## Beta (100)

- `memgovfabric.action_receipt`
- `memgovfabric.actions`
- `memgovfabric.actions_typed`
- `memgovfabric.adapters.claude`
- `memgovfabric.adapters.claude_chat`
- `memgovfabric.adapters.claude_chat_typed`
- `memgovfabric.adapters.ollama`
- `memgovfabric.adapters.ollama_typed`
- `memgovfabric.advisory`
- `memgovfabric.agent_api`
- `memgovfabric.answerability`
- `memgovfabric.auditor`
- `memgovfabric.authority`
- `memgovfabric.authorization_receipt`
- `memgovfabric.blast_radius`
- `memgovfabric.branching`
- `memgovfabric.chains`
- `memgovfabric.compaction`
- `memgovfabric.conflicts`
- `memgovfabric.connect`
- `memgovfabric.consensus`
- `memgovfabric.context_map`
- `memgovfabric.context_receipt`
- `memgovfabric.correction`
- `memgovfabric.decay`
- `memgovfabric.decision_records`
- `memgovfabric.dependence`
- `memgovfabric.docsource`
- `memgovfabric.document_formats`
- `memgovfabric.evidence_state`
- `memgovfabric.evidence_status`
- `memgovfabric.extraction`
- `memgovfabric.freshness`
- `memgovfabric.governance.directive`
- `memgovfabric.hindsight`
- `memgovfabric.import_preview`
- `memgovfabric.incident`
- `memgovfabric.incidents`
- `memgovfabric.incidents_cli`
- `memgovfabric.independence`
- `memgovfabric.influence`
- `memgovfabric.integrations.__init__`
- `memgovfabric.integrations.langchain`
- `memgovfabric.integrations.tools`
- `memgovfabric.knowledge_compiler`
- `memgovfabric.lifecycle`
- `memgovfabric.limits`
- `memgovfabric.lossless_compaction`
- `memgovfabric.manager`
- `memgovfabric.mcp.__init__`
- `memgovfabric.mcp.stdio`
- `memgovfabric.mcp.tools`
- `memgovfabric.mcp.wire`
- `memgovfabric.migrate`
- `memgovfabric.models`
- `memgovfabric.navigation`
- `memgovfabric.observability.control`
- `memgovfabric.observability.health`
- `memgovfabric.observability.incident_export`
- `memgovfabric.observability.logs`
- `memgovfabric.observability.metrics`
- `memgovfabric.observability.outcomes`
- `memgovfabric.observability.server`
- `memgovfabric.offline`
- `memgovfabric.oidc`
- `memgovfabric.pilot`
- `memgovfabric.portable`
- `memgovfabric.posture`
- `memgovfabric.presets`
- `memgovfabric.reach`
- `memgovfabric.reasons`
- `memgovfabric.relations`
- `memgovfabric.request_id`
- `memgovfabric.rerank`
- `memgovfabric.response`
- `memgovfabric.retrieval_profiles`
- `memgovfabric.retrieval_routing`
- `memgovfabric.retrievers`
- `memgovfabric.review`
- `memgovfabric.scanner.__init__`
- `memgovfabric.scanner.adapters`
- `memgovfabric.scanner.cli`
- `memgovfabric.scanner.contract`
- `memgovfabric.scanner.detectors`
- `memgovfabric.scanner.findings`
- `memgovfabric.scanner.fixtures`
- `memgovfabric.scanner.report`
- `memgovfabric.scanner.run`
- `memgovfabric.scanner.triage`
- `memgovfabric.stage_trace`
- `memgovfabric.status`
- `memgovfabric.summary_dependencies`
- `memgovfabric.support_bundle`
- `memgovfabric.tenancy`
- `memgovfabric.tour`
- `memgovfabric.typedclaims`
- `memgovfabric.upgrade_preview`
- `memgovfabric.urls`
- `memgovfabric.user_catalog`
- `memgovfabric.validation`

## Experimental (44)

- `memgovfabric.chaos`
- `memgovfabric.chaos_cli`
- `memgovfabric.claimcheck`
- `memgovfabric.decision_models`
- `memgovfabric.decision_router`
- `memgovfabric.evidence_completeness`
- `memgovfabric.gateway.__init__`
- `memgovfabric.gateway.cli`
- `memgovfabric.gateway.contract`
- `memgovfabric.gateway.gateway`
- `memgovfabric.gateway.graphiti_provider`
- `memgovfabric.gateway.letta_provider`
- `memgovfabric.gateway.mem0_provider`
- `memgovfabric.gateway.providers`
- `memgovfabric.gateway.qdrant`
- `memgovfabric.gateway.serving`
- `memgovfabric.gateway.tenants`
- `memgovfabric.governance.model_screen`
- `memgovfabric.history`
- `memgovfabric.history_query`
- `memgovfabric.integrity_archive`
- `memgovfabric.knowledge_map`
- `memgovfabric.memory_prs`
- `memgovfabric.memory_prs_cli`
- `memgovfabric.mental_models`
- `memgovfabric.objective`
- `memgovfabric.objective_v2`
- `memgovfabric.observability.incident_view`
- `memgovfabric.observability.scan_view`
- `memgovfabric.passport`
- `memgovfabric.passport_cli`
- `memgovfabric.policy_cli`
- `memgovfabric.policy_code`
- `memgovfabric.receipts`
- `memgovfabric.rulebook`
- `memgovfabric.skills`
- `memgovfabric.storage.__init__`
- `memgovfabric.storage.postgres`
- `memgovfabric.time_machine`
- `memgovfabric.time_machine_cli`
- `memgovfabric.tombstones`
- `memgovfabric.tool_protocol`
- `memgovfabric.trust`
- `memgovfabric.typed_query`

## Compatibility, as tested

These are what CI runs on every commit to `main`, and what the 0.11.0
release acceptance ran ([RELEASE_EVALUATION.md](RELEASE_EVALUATION.md)).
Anything else is untested, not unsupported.

| dimension | tested |
|---|---|
| Python | 3.11, 3.12, 3.13 |
| OS | Ubuntu, macOS, Windows (GitHub-hosted runners); Windows 11 locally |
| Storage | SQLite (stdlib, the default); PostgreSQL 16 (`postgresql://` URL, needs `psycopg>=3.1`) |
| Runtime dependencies | none for the core; optional extras for Postgres, the Claude adapter and the LangChain retriever |
| Container | the repository's `Dockerfile` (non-root, uid 10001), built and smoke-tested in CI |
| Store schema | every released schema opens on this version; a newer schema is refused by `doctor` (exit 5) rather than half-read |
| Federation protocol | version 1. Peers on different schema versions interoperate; an unsupported protocol version is refused |
| MCP | protocol versions 2025-06-18 and earlier negotiated versions (`tests/test_mcp.py`) |

## Capacity, as measured

From [DEPLOYMENT.md §3](DEPLOYMENT.md), measured on one machine:

- **About 100–135 operations a second per store**, whatever the shape.
- **p95 under 150 ms** up to about 10 agent processes per store, or 10 agents
  behind one `agent-api` process.
- **Past that, run one `agent-api` process** rather than giving every agent
  its own store handle.
- **The action fence makes writers wait** while a fenced action runs: up to
  about 2 s under continuous action, 12–16% fewer actions a second.

These are measurements, not limits the code enforces. Measure your own
workload before relying on them.
