# Agent knowledge map

Status: **experimental** (`knowledge_map.py`; capability `knowledge.map`).

It is surfaced in two places:

- the dashboard's **Knowledge map** tab, in the "Exposure and provenance,
  by tenant" panel under the topic map;
- `GET /api/agent-map`.

It extends the existing graph view. It is not a separate graph engine.

## What it answers

The map answers four questions for one tenant, from recorded evidence only:

| Question | Where |
|---|---|
| Who was exposed to this memory? | `exposed_to` edges (`ExposureDecided`, context receipts) |
| Where did it come from? | origin root, `derived_from`, `copy_of`, independent origins |
| What changed and what used it? | decision nodes (context bundles, gated actions with policy id), lifecycle, conflicts, staleness |
| What needs review? | withdrawn, stale or conflicting memories; refused actions; memories that left the store |

## Recorded, permitted and unknown

Every edge has a `basis`:

| basis | means | never means |
|---|---|---|
| `recorded` | an event says it happened | that an agent remembers or believes it |
| `permission` | the agent may read the memory now | that it ever saw it |
| `unknown` | the memory left this store (peer or provider); nothing after that was observed | that nobody read it |

No edge describes a model's internal state. `exposed_to` means the memory was
placed in the agent's context, and nothing more.

## API

```
GET /api/agent-map?tenant=T&view=memory|agent|source|decision&page=1&page_size=100&q=&lifecycle=&policy=
GET /api/agent-map?tenant=T&node=memory:<id>&depth=1..3&limit=1..500     # bounded drill-down
GET /api/agent-map?tenant=T&memory=<id>                                    # the four answers
GET /api/agent-map?tenant=T&export=1                                       # redacted export
GET /api/agent-map?tenant=T&since_revision=<seq>                           # only what changed
```

From Python, call `knowledge_map.build(fabric, tenant, ...)`. It also accepts:

- `since_ts` and `until_ts` for a time window;
- `include_labels=True` for masked content previews;
- `gateway_db` to add the provider namespaces the gateway delivered to.

That last join is read-only and does not call the provider.

## Leakage rules

- Every node, edge, count, search hit and export comes from the requested
  tenant's memories. Another tenant's ids, agents, labels and totals never
  appear. Asking for another tenant's node is refused the same way as asking
  for a node that does not exist.
- Labels are ids by default. Previews are opt-in and have secret values
  masked. Exports drop labels and keep ids, kinds and edges, with an
  `export_digest`.
- Nothing is cached between requests, so there is no cache that one tenant's
  request could fill for another's.

`tests/test_knowledge_map.py::Leakage` checks all of this, including through
the dashboard route.

## Bounds

- Pages are at most 500 rows.
- Drill-down depth is at most 3 and returns at most 500 nodes, with
  `truncated` set when the limit is hit.
- The map carries `revision`, the log head it was built at.
  `since_revision` returns only the nodes and edges touched after it.

## Accessibility

The panel is a form and a table. Each node is a native button, so it is
keyboard-focusable, and drill-down results go to an `aria-live` region. The
canvas topic map above it keeps its keyboard-accessible list of key
memories.

## Limits

- The map is rebuilt from the log on every request and paginated afterwards.
  It is not an incremental index, so a very large store pays the whole build
  per request.
- Independent origins are counted per claim (identifier and value) from
  distinct origin roots. Two independent sources that word a claim
  differently enough to parse to different claims are not grouped.
