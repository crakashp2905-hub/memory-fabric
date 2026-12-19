# MemoryGovFabric 0.20.0 — release notes

**Not yet tagged.** These notes describe source version 0.20.0 on the
development branch. Release qualification for 0.20.0 (CI on every job of the
exact commit, `twine check --strict`, fresh-machine acceptance of the wheel)
has **not** been run yet; until it has, treat 0.20.0 as unqualified source.
The latest tagged release is still `v0.11.0`, and nothing is on PyPI.
Publication still waits on the gates in
[MEMORY_FABRIC_RELEASE_CHECKLIST.md](MEMORY_FABRIC_RELEASE_CHECKLIST.md).

## Upgrading from 0.19.0

1. **Take a backup first**: `memorygovfabric --db <store> backup <file>
   --with-keys`.
2. **Schema 0.20.0 is additive.** It adds two event types, `IncidentOpened`
   and `IncidentChanged` ([SPEC.md](SPEC.md) §0.20.0). Stores written by
   0.19.0 open unchanged. A 0.19.0 reader ignores the new events, because the
   projection skips event types it does not know, so it never sees an
   incident's state.
3. Run `memorygovfabric --db <store> doctor` before production use.

## New since 0.19.0

- **Memory Health Scanner** (`memorygovfabric scanner`): read-only checks over
  SQLite, JSONL and PostgreSQL memory stores, with resumable checkpoints and
  redacted reports ([SCANNER.md](SCANNER.md)).
- **Blast radius** (`memorygovfabric blast-radius`): what a wrong memory reached
  (derived memories, copies, exposures, decisions that relied on it, gated or
  executed actions, shares). Every edge carries a confidence (proven, observed
  or inferred), and the unknowns are reported explicitly
  ([INCIDENTS.md](INCIDENTS.md)).
- **Incident lifecycle** (`memorygovfabric incidents`): detect, investigate,
  contain, correct, recover, verify and close, recorded as events. Mass
  containment needs a second approver
  ([INCIDENTS.md](INCIDENTS.md)).
- **Memory Security Gateway** (`memorygovfabric.gateway`, experimental, Python
  API only): governed reads and writes in front of a provider, with a local
  SQLite provider and a Qdrant connector qualified for 1.15.x
  ([GATEWAY.md](GATEWAY.md)).

## Security fixes and supply chain

- The Qdrant connector refuses redirects (it would otherwise replay the API key
  to the new host), credentials or a query in the URL, and an API key over
  plain `http` to a non-loopback host. Check your `QdrantProvider` URL if you
  passed `user:password@` in it.
- The scanner no longer stops on a JSONL row nested deeply enough to raise
  `RecursionError`, and it reports rows over 1 MiB as malformed.
- The release bundle's SBOM is built from `uv.lock` and is now accompanied by
  an **unsigned** SLSA provenance statement. Artifacts are not signed.
- Gateway threat model: SECURITY.md GW1–GW13. Support and end-of-life policy:
  [SUPPORT.md](SUPPORT.md).

Every change is listed in the [CHANGELOG](../CHANGELOG.md).
