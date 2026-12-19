# Migration

Upgrades run on open, are idempotent, and need no command, with **one
exception, 0.10.0**. Read the row for every version you cross. Take a backup
first (`memorygovfabric --db <store> backup <file>`): it is the only way back
past a schema version ([OPERATIONS.md §5](OPERATIONS.md#5-rollback)). The
whole path is drilled in CI against the last release
(`experiments/rollback_drill.py`).

## Version by version

| to | what changed | what you do |
|---|---|---|
| 0.4.0 | per-hop retraction target | nothing: `inbox` and `outbox` are rebuilt on open |
| 0.5.0 | tenant identity | nothing: absent means `tn_default` |
| 0.6.0 | authenticated content (`enc:v2`) | nothing: `enc:v1` stays readable and is never rewritten |
| 0.7.0 | bitemporal validity | nothing: absent means open-ended |
| 0.8.0 | copy recognition | nothing |
| 0.9.0 | action gating (`ActionGated`) | nothing |
| **0.10.0** | **scope is enforced on reads**; collections | **Decide once.** To keep the old visibility (every active memory readable by its tenant), run `memorygovfabric --db <store> share --all-private-active --actor <you>`. Restricted memories are refused and listed rather than widened. Skip it if per-agent privacy is what you want |
| 0.11.0 | the action fence (`ActionExecuted`); exposure records; the import provenance chain | nothing. Imports made earlier have no chain and fall back to their immediate origin. `Acknowledgement.state_revision` now counts the origin's own retractions (wire format unchanged) |
| 0.12.0 | the background memory manager (`ManagerLease`, `MaintenanceRan`) | Nothing is required. Servers now **start the manager**: pass `--no-maintain` to keep maintenance manual. Give it `--peers` to deliver retractions, and `--checkpoint-dir` to keep checkpoints off-host. Retention deletions need `--retention-delete`. Protected tools now refuse evidence below `unverified` origin-bound authority (tool outputs, imports, instructions, anything descending from a withdrawn memory) unless it is elevated: set `ToolRule(min_authority="untrusted")` to restore the 0.11.0 behaviour |
| 0.13.0 | context receipts and memory branches (six additive event types) | nothing |
| 0.14.0 | copy recognition stays inside a tenant (a projection rule) | nothing: projections are rebuilt from the log on every open |
| 0.15.0 to 0.18.0 | decision records, alternatives, status history, re-evaluation receipts (additive) | nothing |
| 0.19.0 | context receipts budget for disagreement (receipt schema v2) | nothing: v1 receipts stay readable |
| 0.20.0 | incidents (`IncidentOpened`, `IncidentChanged`, additive); scanner, blast radius and gateway add no store schema (the gateway keeps its own outbox file) | nothing. A JSONL row longer than 1 MiB is now reported as malformed by the scanner rather than parsed |

The package was also renamed to `memorygovfabric` / `memorygovfabric` in this
range. That breaks imports, commands and environment variable names, not
stores: [MIGRATING_TO_MEMORY_FABRIC.md](MIGRATING_TO_MEMORY_FABRIC.md).

## Code calling the Python API

- **Stable** modules keep their names within a minor series. **Beta** and
  **experimental** ones may change ([STABILITY.md](STABILITY.md)). The
  CHANGELOG lists every change.
- **0.10.0** is the one behaviour change callers notice: a memory written
  `private` by one agent is invisible to the others. Pass `scope="team"` for
  knowledge the team shares, or use a collection.
- `derive(scope=…)` caps a conclusion at its narrowest premise's scope.

## Moving in from another memory system

For a timed, reversible first import from JSON or vector recall, follow the
[15-minute migration guide](guides/migrate-from-json-vector.md).

```bash
memorygovfabric --db store.db import export.jsonl --source mem0 --agent importer
```

- **Accepted formats:** a JSON list or JSONL of Mem0 records, LangChain
  documents, or plain `{"content": …}` records.
- **Every record lands as a private candidate waiting for review**, with its
  origin recorded. Nothing imported is trusted until someone approves it:
  `memorygovfabric --db store.db review`.
- **The ingest screens (secrets, prompt injection) run on every record.**
  Flagged records are quarantined, not imported silently.

## Moving between backends

SQLite and PostgreSQL hold the same event log. To move a store, take a
`backup` and replay it into the new backend with the same keys. Check the
result with `doctor` before switching traffic. There is no live dual-write.
