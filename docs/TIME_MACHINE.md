# Decision time machine

Status: **experimental** (`time_machine.py`, `time_machine_cli.py`; capability
`decision.time_machine`).

```
memorygovfabric --db store.db timemachine list
memorygovfabric --db store.db timemachine show ctx_01J...          # or action:<seq>
memorygovfabric --db store.db timemachine compare ctx_01J... --policy-id <current>
memorygovfabric --db store.db timemachine counterfactual action:42
memorygovfabric --db store.db timemachine export ctx_01J... --viewer auditor [--include-content]
memorygovfabric --db store.db timemachine timeline [memory-id]
```

Every subcommand is read-only and takes `--tenant`. A decision in another
tenant gets the same answer as one that does not exist (exit 4).

| Exit | Meaning |
|---|---|
| 0 | reconstructed |
| 3 | `NON_REPLAYABLE` |
| 4 | no such decision in this tenant |

## Decision points

There are two kinds of decision point:

- **context**: a context bundle, with its receipt (`ContextBuilt`, see
  ADR-003);
- **action**: a gated tool call (`ActionGated`).

`reconstruct` uses only the event log.

## What a reconstruction contains

| Field | Source | Meaning |
|---|---|---|
| `clocks.ingestion_seq` | log sequence | The one authoritative order. |
| `clocks.event_time_ms` | the writer's timestamp | As recorded; can be skewed. |
| `clocks.late_events` | events recorded after the decision with an earlier timestamp | The decision could not have seen them. |
| `exposed[].valid_from/valid_to`, `valid_at_decision` | each memory's validity window | Valid time, kept separate from the two clocks above. |
| `available` | replay to the decision's seq, same visibility rule as retrieval | What the agent could have been shown. |
| `exposed` | receipt `selected` / gate `evidence` | What it was shown: id, version, lifecycle then, content SHA-256. |
| `omitted` | receipt `excluded` / gate missing and disputed claims | What was left out, with its recorded reason code. |
| `policy_id` | receipt or gate | The policy in force. With [policy as code](POLICY_AS_CODE.md) this is the revision digest. |
| `authorization` | gate | Allowed or refused, reason codes, grant, binding, required checks. |
| `outcome` | `ActionExecuted` with the same binding | Recorded, not recorded, or not linked. |
| `replay` | — | `REPLAYABLE` or `NON_REPLAYABLE`, the missing inputs, the input digest, the log chain digest at the decision, and the event schema versions read. |
| `unknown` | — | Always `model_reasoning` and `candidate_relevance_without_query`. |

Two things are never reconstructed:

- **Why an available memory was not a candidate.** The query is stored only as
  a digest.
- **What the model thought.** A receipt records what an agent was given, not
  its reasoning.

## Replay completeness

Each exposed version must be present in the replay with readable content. If
one is not, the decision is `NON_REPLAYABLE` and the input is listed with its
reason:

- `MISSING_AT_DECISION`
- `VERSION_NOT_IN_REPLAY`
- `ERASED`
- `CONTENT_UNREADABLE`

Erased content is never returned, by `show` or by `export --include-content`.

## Compare and counterfactual

`compare` lists each exposed memory then and now (version, lifecycle,
erasure) and the events after the decision that changed it. It also reports
whether the policy id changed, if you pass the current one.

`counterfactual` asks one question: with the store's current lifecycle and versions,
which of the same exposed evidence would still be admissible? Its output is
labelled `HYPOTHETICAL`. It runs on recorded state, writes no event, calls no
tool and runs no decision model, because CDM stays advisory.

## Export

`export` contains ids, versions, digests and reason codes, plus an
`export_digest` over the whole document. `--include-content` adds text only
when all of these hold:

- the version is still current;
- the viewer may read it now;
- it was not erased.

Anything else is marked redacted.

## Tests

`tests/test_time_machine.py` covers:

- reconstruction of context and action decisions;
- determinism of the input digest;
- that a reconstruction contains no content and writes nothing;
- tenant isolation;
- corrections, withdrawals and erasure after the decision;
- missing artifacts;
- late events and clock regression;
- valid time;
- timeline order;
- the same digest after reopening the store;
- the command line.

## Limits

- Replay walks the log once for each decision. There is no index by decision
  yet.
- Event payloads are read through the projection, so "replay across upgrades"
  covers schema versions the current projection reads. Events from a schema
  the projection skips are not reconstructed. The report lists the schema
  versions it read.
