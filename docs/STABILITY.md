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

- `memory_fabric.__init__`
- `memory_fabric._fabric.__init__`
- `memory_fabric._fabric.access`
- `memory_fabric._fabric.common`
- `memory_fabric._fabric.core`
- `memory_fabric._fabric.federation`
- `memory_fabric._fabric.lifecycle`
- `memory_fabric._fabric.retrieval`
- `memory_fabric._fabric.sealing`
- `memory_fabric._fabric.sharing`
- `memory_fabric._fabric.writes`
- `memory_fabric._labs_redirect`
- `memory_fabric.adapters.__init__`
- `memory_fabric.adapters.context`
- `memory_fabric.adapters.mcp`
- `memory_fabric.adapters.tracing`
- `memory_fabric.adapters.transcripts`
- `memory_fabric.certificates`
- `memory_fabric.cli`
- `memory_fabric.dbtypes`
- `memory_fabric.demo`
- `memory_fabric.dispatcher`
- `memory_fabric.duplicates`
- `memory_fabric.enforcement`
- `memory_fabric.estimators`
- `memory_fabric.eventlog`
- `memory_fabric.events`
- `memory_fabric.explain`
- `memory_fabric.exposure`
- `memory_fabric.fabric`
- `memory_fabric.federation`
- `memory_fabric.governance.__init__`
- `memory_fabric.governance.cipher`
- `memory_fabric.governance.erasure`
- `memory_fabric.governance.firewall`
- `memory_fabric.governance.injection`
- `memory_fabric.governance.retention`
- `memory_fabric.governance.sensitive`
- `memory_fabric.identity`
- `memory_fabric.ids`
- `memory_fabric.integrity`
- `memory_fabric.justification`
- `memory_fabric.lineage`
- `memory_fabric.model`
- `memory_fabric.observability.__init__`
- `memory_fabric.observability.auth`
- `memory_fabric.observability.report`
- `memory_fabric.outbox`
- `memory_fabric.pgcompat`
- `memory_fabric.projections`
- `memory_fabric.protocol`
- `memory_fabric.relevance`
- `memory_fabric.requirement_graph`
- `memory_fabric.sdk`
- `memory_fabric.service`
- `memory_fabric.session`
- `memory_fabric.transport`
- `memory_fabric.txn`
- `memory_fabric.vectors`

## Beta (100)

- `memory_fabric.action_receipt`
- `memory_fabric.actions`
- `memory_fabric.actions_typed`
- `memory_fabric.adapters.claude`
- `memory_fabric.adapters.claude_chat`
- `memory_fabric.adapters.claude_chat_typed`
- `memory_fabric.adapters.ollama`
- `memory_fabric.adapters.ollama_typed`
- `memory_fabric.advisory`
- `memory_fabric.agent_api`
- `memory_fabric.answerability`
- `memory_fabric.auditor`
- `memory_fabric.authority`
- `memory_fabric.authorization_receipt`
- `memory_fabric.blast_radius`
- `memory_fabric.branching`
- `memory_fabric.chains`
- `memory_fabric.compaction`
- `memory_fabric.conflicts`
- `memory_fabric.connect`
- `memory_fabric.consensus`
- `memory_fabric.context_map`
- `memory_fabric.context_receipt`
- `memory_fabric.correction`
- `memory_fabric.decay`
- `memory_fabric.decision_records`
- `memory_fabric.dependence`
- `memory_fabric.docsource`
- `memory_fabric.document_formats`
- `memory_fabric.evidence_state`
- `memory_fabric.evidence_status`
- `memory_fabric.extraction`
- `memory_fabric.freshness`
- `memory_fabric.governance.directive`
- `memory_fabric.hindsight`
- `memory_fabric.import_preview`
- `memory_fabric.incident`
- `memory_fabric.incidents`
- `memory_fabric.incidents_cli`
- `memory_fabric.independence`
- `memory_fabric.influence`
- `memory_fabric.integrations.__init__`
- `memory_fabric.integrations.langchain`
- `memory_fabric.integrations.tools`
- `memory_fabric.knowledge_compiler`
- `memory_fabric.lifecycle`
- `memory_fabric.limits`
- `memory_fabric.lossless_compaction`
- `memory_fabric.manager`
- `memory_fabric.mcp.__init__`
- `memory_fabric.mcp.stdio`
- `memory_fabric.mcp.tools`
- `memory_fabric.mcp.wire`
- `memory_fabric.migrate`
- `memory_fabric.models`
- `memory_fabric.navigation`
- `memory_fabric.observability.control`
- `memory_fabric.observability.health`
- `memory_fabric.observability.incident_export`
- `memory_fabric.observability.logs`
- `memory_fabric.observability.metrics`
- `memory_fabric.observability.outcomes`
- `memory_fabric.observability.server`
- `memory_fabric.offline`
- `memory_fabric.oidc`
- `memory_fabric.pilot`
- `memory_fabric.portable`
- `memory_fabric.posture`
- `memory_fabric.presets`
- `memory_fabric.reach`
- `memory_fabric.reasons`
- `memory_fabric.relations`
- `memory_fabric.request_id`
- `memory_fabric.rerank`
- `memory_fabric.response`
- `memory_fabric.retrieval_profiles`
- `memory_fabric.retrieval_routing`
- `memory_fabric.retrievers`
- `memory_fabric.review`
- `memory_fabric.scanner.__init__`
- `memory_fabric.scanner.adapters`
- `memory_fabric.scanner.cli`
- `memory_fabric.scanner.contract`
- `memory_fabric.scanner.detectors`
- `memory_fabric.scanner.findings`
- `memory_fabric.scanner.fixtures`
- `memory_fabric.scanner.report`
- `memory_fabric.scanner.run`
- `memory_fabric.scanner.triage`
- `memory_fabric.stage_trace`
- `memory_fabric.status`
- `memory_fabric.summary_dependencies`
- `memory_fabric.support_bundle`
- `memory_fabric.tenancy`
- `memory_fabric.tour`
- `memory_fabric.typedclaims`
- `memory_fabric.upgrade_preview`
- `memory_fabric.urls`
- `memory_fabric.user_catalog`
- `memory_fabric.validation`

## Experimental (44)

- `memory_fabric.chaos`
- `memory_fabric.chaos_cli`
- `memory_fabric.claimcheck`
- `memory_fabric.decision_models`
- `memory_fabric.decision_router`
- `memory_fabric.evidence_completeness`
- `memory_fabric.gateway.__init__`
- `memory_fabric.gateway.cli`
- `memory_fabric.gateway.contract`
- `memory_fabric.gateway.gateway`
- `memory_fabric.gateway.graphiti_provider`
- `memory_fabric.gateway.letta_provider`
- `memory_fabric.gateway.mem0_provider`
- `memory_fabric.gateway.providers`
- `memory_fabric.gateway.qdrant`
- `memory_fabric.gateway.serving`
- `memory_fabric.gateway.tenants`
- `memory_fabric.governance.model_screen`
- `memory_fabric.history`
- `memory_fabric.history_query`
- `memory_fabric.integrity_archive`
- `memory_fabric.knowledge_map`
- `memory_fabric.memory_prs`
- `memory_fabric.memory_prs_cli`
- `memory_fabric.mental_models`
- `memory_fabric.objective`
- `memory_fabric.objective_v2`
- `memory_fabric.observability.incident_view`
- `memory_fabric.observability.scan_view`
- `memory_fabric.passport`
- `memory_fabric.passport_cli`
- `memory_fabric.policy_cli`
- `memory_fabric.policy_code`
- `memory_fabric.receipts`
- `memory_fabric.rulebook`
- `memory_fabric.skills`
- `memory_fabric.storage.__init__`
- `memory_fabric.storage.postgres`
- `memory_fabric.time_machine`
- `memory_fabric.time_machine_cli`
- `memory_fabric.tombstones`
- `memory_fabric.tool_protocol`
- `memory_fabric.trust`
- `memory_fabric.typed_query`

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
