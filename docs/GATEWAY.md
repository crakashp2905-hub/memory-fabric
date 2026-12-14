# Memory Security Gateway

`memory_fabric.gateway` puts governed reads and writes in front of an existing
memory provider. The Memory Fabric ledger stays the authority; the provider
holds copies. **Stability: experimental** (Python API only; no CLI or HTTP
surface yet).

```python
from memory_fabric.gateway import MemoryGateway, QdrantProvider, Mode

gateway = MemoryGateway(fabric, QdrantProvider("http://127.0.0.1:6333"),
                        path="gateway.sqlite")
receipt = gateway.write(credential, "Refunds over 500 need approval", idempotency_key="req-1")
hits = gateway.search(credential, "refund approval").hits
gateway.set_mode(operator_credential, Mode.ENFORCE, "provider qualified")
```

A runnable version is [examples/gateway_provider.py](../examples/gateway_provider.py)
(offline by default; set `MF_QDRANT_URL` to use a real Qdrant server).

## What each operation does

| operation | ledger | provider | refuses when |
|---|---|---|---|
| `write` | `remember`: ingest screen, provenance, policy | upsert through the outbox | credential invalid or revoked; request sets an authority or identity field; in `enforce`, the screen quarantined it (recorded, not forwarded) |
| `update` | `revise` with compare-and-swap on `expected_version` | upsert of the new version; older undelivered versions are superseded | version conflict; another tenant's memory (answered as not found) |
| `correct` | `quarantine`; derived memories become contested | delete, confirmed by reading back absence where the provider supports it | caller lacks `correct` (`permission_denied`; agents do not have it) |
| `search` | every hit is re-checked: tenant, version, content, lifecycle and authority (`MemoryFabric.use`) | similarity search | — (in `enforce`, failing hits are withheld and listed) |
| `guard_action` | each cited `(memory_id, version)` must be current and usable at high risk | the provider copy must be reachable and at that version | anything fails, in `enforce` (fails closed when the provider is down) |
| `authorize_action` | the protected-action proxy: the certificate must be the caller's own; its exact evidence goes through `guard_action`, then the certificate, tool and exact target and parameters through `ActionGate.authorize` (grant, approvals, authority) | as `guard_action` | either check fails, in `enforce`; in `observe`/`advisory` only the gate decides and the gateway verdict is reported. Returns a decision rather than raising |
| `reconcile` | compares the namespace with the ledger | lists every record | — (reports unknown, stale, missing, withdrawn and out-of-band-modified records; repairs in `enforce` or with `repair=True`) |
| `coverage` | — | health | — |

Search returns the **ledger's** content for an allowed hit, never the
provider's text. A record the ledger does not know is reported as `ungoverned`
and never imported: an out-of-band write has no provenance to trust.

## Modes

- `observe` (default): everything is forwarded; results carry the verdicts and
  a warning per hit that `enforce` would withhold. Protected actions are
  checked and reported, not blocked.
- `advisory`: the same, with the warnings worded as advice.
- `enforce`: withhold failing hits, refuse protected actions on stale,
  withdrawn or unverifiable evidence, and do not forward screened writes.

Changing mode needs a credential with `administer` and a reason; every change
is in `audit_log()`. `enforce` is refused unless the provider is a qualified
version with every capability in `ENFORCE_REQUIRES` (read, write, delete,
search, list, reliable acknowledgement, tenant isolation). Migration of
existing provider data is optional and not done implicitly: `reconcile` reports
what is there.

## Delivery and failures

Delivery is **at-least-once with idempotent upserts** keyed by memory id.
Exactly-once external effects are not claimed.

| failure | what the gateway does |
|---|---|
| timeout or 5xx **before** the effect | `pending`, retried with exponential backoff |
| response lost **after** the effect (outcome unknown) | `ambiguous`; the next attempt reads the record back and settles without writing again when it landed |
| rate limited | `pending`, retried after the provider's `Retry-After` when given |
| `max_attempts` exhausted, or a non-retryable error | `dead_letter`, audited; `retry_dead_letter` needs `administer` |
| a newer version is written before an older one is delivered | the older row is `superseded` and never delivered |
| provider without compare-and-swap (Qdrant) | ordering is enforced by the gateway only; a writer that bypasses it is last-writer-wins, and `reconcile` reports the result as modified out of band |
| crash between the ledger write and the outbox row | the ledger and the outbox are separate commits; `reconcile` reports the memory as `missing` and enqueues it |
| provider unreachable during a protected action | refused in `enforce` |

## Coverage: what the gateway does not see

`coverage()` reports the mode, the provider's capabilities and health, the
blockers to `enforce`, counts of observed operations per agent, the outbox by
state, the last successful sync per namespace and whether it is stale, and the
unknown external records from the last reconcile. It always lists the
unobserved paths:

- clients that call the provider directly, bypassing the gateway;
- copies, caches or replicas the provider or its clients make on their own;
- tool calls an agent makes directly, without routing them through
  `authorize_action` or `guard_action`.

Out-of-band changes are found only by `reconcile`, and only in namespaces it
has listed.

## Provider compatibility

| provider | status | tested against | supported | not supported (never emulated) |
|---|---|---|---|---|
| `LocalSQLiteProvider` | supported, local | SQLite in the running Python | everything in `ENFORCE_REQUIRES`, plus CAS | change feed, native provenance, action interception |
| `QdrantProvider` | **qualified for 1.15.x** | Qdrant 1.15.1 server: `tests/test_gateway_qdrant.py`, CI job `qdrant` | read, write, update, delete (confirmed by read-back), search, list, export, reliable ack (`wait=true`), a collection per namespace | compare-and-swap, change feed, native provenance, action interception |
| Qdrant outside 1.15.x | preview: `qualified=False`, `enforce` refused | — | as above, unverified | — |
| `Mem0Provider` | **qualified for `mem0ai` 2.2.x** (the open-source library, not the hosted Platform) | `mem0ai` 2.2.1 + fastembed 0.9.1 over a Qdrant 1.15.1 server: `tests/test_gateway_mem0.py`, CI job `mem0` | read, write, update, delete (confirmed by read-back), search, list (emulated, capped), export, reliable ack, a collection per namespace | compare-and-swap, change feed, native provenance, action interception, cursor paging |
| `mem0ai` outside 2.2.x | preview: `qualified=False`, `enforce` refused | — | as above, unverified | — |
| Zep/Graphiti, Letta | **not built** | — | — | — |

Each connector gets its own operation matrix; their APIs and guarantees are
not assumed to match Qdrant's or each other's.

### Mem0

`Mem0Provider` drives `mem0.Memory`. Its operation matrix, measured against
`mem0ai` 2.2.1:

| operation | Mem0 call | what the gateway relies on |
|---|---|---|
| put, new | `add(text, user_id=namespace, metadata=..., infer=False)` | stored verbatim, no LLM call |
| put, existing | `update(id, text, metadata=...)` | text replaced and re-embedded; metadata is *merged*, not replaced |
| get | `get_all(filters={user_id, mf_external_id})` | lookup by the connector's metadata key |
| delete | `delete(id)` | confirmed by reading it back as absent |
| search | `search(text, filters={user_id}, top_k, threshold=0)` | similarity only |
| list | `get_all(filters={user_id}, top_k=list_cap)`, paged by the connector | emulated: Mem0 has no cursor |

Where Mem0 is not Qdrant, the connector says so instead of hiding it:

- Mem0 picks the memory id. The gateway's id is stored in metadata, and a
  second memory carrying the same id (only a writer bypassing the gateway can
  make one) is an `invalid` error naming the duplicate. It is never silently
  merged.
- A memory written straight into Mem0 has no gateway id. It is listed under
  Mem0's id with revision 0, so reconcile reports it, rather than skipping it.
- `add` defaults to `infer=True`, where an LLM rewrites the text. The gateway
  always passes `infer=False`, so the stored text is the approved text.
  `qualified_memory_factory` points Mem0's required LLM setting at an
  unroutable loopback port, so an accidental inference call fails rather than
  reaching a paid API.
- `list` reads at most `list_cap` memories (10,000 by default). A larger
  namespace is refused as `unsupported` instead of truncated, so reconcile
  never reports "clean" over memories it did not read.
- Mem0 sends usage telemetry by default. `qualified_memory_factory` sets
  `MEM0_TELEMETRY=False` before importing it. fastembed's onnxruntime also tried
  one outbound connection to a Microsoft telemetry host during the
  qualification run. The sandbox blocked it, and the connector does not depend
  on it. Deployments with an egress policy should expect the attempt.

```python
from memory_fabric.gateway.mem0_provider import (Mem0Provider, installed_version,
                                                 qualified_memory_factory)

factory = qualified_memory_factory(qdrant_host="127.0.0.1", qdrant_port=6333,
                                   history_db_path="mem0-history.db")
provider = Mem0Provider(factory, version=installed_version())
```

`mem0ai` is optional (`pip install mem0ai fastembed`). Nothing imports it
until the factory builds a `Memory`.

## Serving it: HTTP, MCP and the CLI

The agents file is the agent API's (`agent_id:tenant_id:hex_key` per line,
secret, server-only), with an optional fourth field of roles:
`ops:acme:<hex>:agent,operator`. Administrative commands need `operator`.

```bash
memory-fabric --db store.db gateway serve --agents-file agents --gateway-db gw.db
memory-fabric --db store.db gateway issue --agents-file agents --agent bot   # a credential
memory-fabric --db store.db gateway mcp   --agents-file agents --agent bot --gateway-db gw.db
memory-fabric --db store.db gateway status    --gateway-db gw.db
memory-fabric --db store.db gateway reconcile --agents-file agents --agent ops --gateway-db gw.db --repair
memory-fabric --db store.db gateway retry     --agents-file agents --agent ops --gateway-db gw.db --row 7
memory-fabric --db store.db gateway mode enforce --reason "qualified" --agents-file agents --agent ops --gateway-db gw.db
```

Every command takes `--provider local --provider-db PATH` (the default) or
`--provider qdrant --provider-url URL`. The Qdrant key comes from the
environment variable `--provider-key-env` names (`MF_PROVIDER_API_KEY` by
default), never from the command line. `--allowed-host` limits where the
provider may connect.

**HTTP** (`gateway serve`, port 8767): `POST /v1/gateway/{write, update,
correct, search, reconcile, retry, mode}` with a JSON body, `GET
/v1/gateway/{coverage, outbox}`, each with `Authorization: Bearer
<credential>`. The transport rules are the agent API's: plain HTTP is refused
off loopback unless `--behind-tls`, any `Origin` header is refused, bodies are
capped at 64 KiB, and every authentication failure is one identical 401.

| status | `error` | meaning |
|---|---|---|
| 401 | `unauthenticated` | credential missing, malformed, expired or revoked (always the same body) |
| 403 | `permission_denied` | a valid credential whose role lacks the permission; `remedy` names it |
| 403 | `authority_field_refused`, `browser_origin_refused`, `provider_not_enforceable`, … | the gateway's typed refusal, with `detail` and `remedy` |
| 404 / 409 | `not_found`, `version_conflict`, `not_dead_letter` | as the refusal code says |
| 400 / 405 / 413 | `bad_request`, `method_not_allowed`, `body_too_large` | the request itself |
| 502 | `provider_<kind>` | the provider failed; `applied` is `yes`, `no` or `unknown` |

**MCP** (`gateway mcp`, stdio): one process bound to one credential, with
three tools, `gateway_write`, `gateway_search` and `gateway_correct`.
Reconcile, retry and mode are not tools: a model is not the operator.

**Reconciliation view.** `memory-fabric --db store.db serve --gateway-db gw.db`
adds a *Gateway* tab to the Control Center: mode, outbox by state, every
dead-lettered, ambiguous or pending delivery with the command that acts on it,
the last reconcile of each namespace with what it found, the paths the gateway
cannot see, and the recent gateway audit. It opens the gateway database
read-only (SQLite `mode=ro`) and does not call the provider, so it cannot
change delivery and does not show provider health; `gateway status` does.

Runnable: [examples/gateway_http_mcp.py](../examples/gateway_http_mcp.py).
Tested: `tests/test_gateway_serving.py`, and CI's `fresh-machine` job runs the
example and the CLI's refusal from the installed wheel.

## Per-tenant provider credentials

By default one provider credential serves every tenant: anyone holding the
gateway's Qdrant key can read every tenant's collection. `TenantProviders`
gives each namespace its own provider and its own credential instead, and is
passed to `MemoryGateway` wherever a single provider would be:

```python
from memory_fabric.gateway import QdrantProvider, TenantProviders, qdrant_scoped_token

def per_tenant(namespace: str) -> QdrantProvider:
    token = qdrant_scoped_token(signing_key, [f"mf_{namespace}"],
                                expires_at_s=now_s + 3600)
    return QdrantProvider(url, api_key=token, allowed_hosts={"qdrant.internal"})

providers = TenantProviders(per_tenant, probe_namespace="health")
```

- `qdrant_scoped_token` signs a Qdrant JWT (HS256) limited to the listed
  collections, read-write or read-only, with an expiry. Measured on Qdrant
  1.15.1 with `jwt_rbac` on: a token for one tenant's collection gets 403 on
  another tenant's collection and on creating collections, so a leaked tenant
  credential exposes that tenant only. The signing key is an administrator
  credential; it creates collections and must stay with the operator.
- `rotate(ns)` drops the tenant's provider so the next call builds one with a
  fresh credential; `revoke(ns)` makes every call for that tenant fail closed
  (`ProviderError("invalid")`, nothing applied) until `restore(ns)`. Other
  tenants are untouched.
- `allowed_hosts` on `QdrantProvider` is an egress allowlist: a URL whose host
  is not listed is refused at construction.

Tested: `tests/test_gateway_tenants.py`, including the whole gateway contract
with every tenant on its own scoped token against a real Qdrant with JWT RBAC
on (CI job `qdrant`).

## Testing

`tests/gateway_contract.py` is one workflow suite. It runs on the local
provider and through the fault-injecting fake (`tests/test_gateway.py`), and
against a real server when `MF_TEST_QDRANT_URL` is set
(`tests/test_gateway_qdrant.py`). Only the real-server run qualifies a
connector; the CI `qdrant` job fails if any of its tests is skipped.
The same suite runs against Mem0 in `tests/test_gateway_mem0.py` (CI job `mem0`,
which also fails on any skip).
`FaultInjectingProvider` makes chosen calls fail before or after their effect,
for sandboxed failure testing only.

## Performance

`python -m benchmarks.gateway_latency --provider qdrant` measures p50/p95/p99
per operation for three arms: direct provider access, a matched hand-governed
client doing the same ledger checks inline, and the gateway in `enforce`
mode. It also times the outbox draining after an outage. Results:
[GATEWAY_LATENCY.md](GATEWAY_LATENCY.md).

## Not done yet

- The reconciliation view is read-only; acting on it is the CLI's (or the
  HTTP API's) job, with an operator credential.
- MCP is stdio only; there is no Streamable HTTP transport for the gateway.
- Change feeds are not consumed (neither Qdrant nor Mem0 has one).
- Zep/Graphiti and Letta connectors are not built.
- The Mem0 connector is library-only: there is no `--provider mem0` on the CLI
  yet.
