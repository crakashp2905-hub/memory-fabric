# MemoryGovFabric 0.19.0 — release notes

**Not yet tagged.** These notes describe source version 0.19.0 on `main`,
where the full suite, CI on every job of the exact commit, `twine check
--strict` on the wheel and sdist, and fresh-machine acceptance of the wheel
(`tools/fresh_machine.py`) passed. The Git tag `v0.19.0` has not been pushed
yet, so the latest tagged release is still `v0.11.0`. Not on PyPI: package-index publication still waits on the gates in
[MEMORY_FABRIC_RELEASE_CHECKLIST.md](MEMORY_FABRIC_RELEASE_CHECKLIST.md)
(independent review, a real pilot, name and account clearance). Every change
since v0.11.0 is listed in the [CHANGELOG](../CHANGELOG.md).

## Upgrading from v0.11.0

1. **Take a backup first**: `memorygovfabric --db <store> backup <file>
   --with-keys`. It is the only way back past a schema version.
2. **The package namespace changed** (breaking for callers, not for stores).
   Imports, the command and environment variables all moved to
   `memorygovfabric` / `memorygovfabric` / `MEMORY_FABRIC_*`, and no aliases ship.
   Follow [MIGRATING_TO_MEMORY_FABRIC.md](MIGRATING_TO_MEMORY_FABRIC.md),
   then re-register MCP clients with `memorygovfabric connect <tool>`.
3. **Stores upgrade on open.** Schema 0.12.0 through 0.19.0 are additive or
   replayed from the log on open; read the rows you cross in
   [MIGRATION.md](MIGRATION.md). 0.12.0 is the one with a behaviour change:
   servers start the background manager, and protected tools refuse evidence
   below `unverified` authority unless the rule says otherwise.
4. Run `memorygovfabric --db <store> doctor` before production use.

## New since v0.11.0

- **The Memory Control Center** (`memorygovfabric sandbox`, or `serve` for a real store): the
  story of each fact, a knowledge map, replay, agents, actions and their
  evidence, review, lifecycle and security posture, all read from the log.
- **A sixty-second tour** (`memorygovfabric tour`) and one-command setup
  (`memorygovfabric init`, `memorygovfabric connect <tool>` for ten MCP clients).
- **The background memory manager**: retraction delivery, notices,
  retention, contradiction scans and integrity checkpoints.
- **Origin-bound authority and exact-action grants**: untrusted content cannot
  authorise an action however many times it is summarised or copied.
- **Context receipts and memory branches**: what an agent was given, what was
  left out and why, and proposed changes that nothing can retrieve until merged.
  Receipts now budget for disagreement instead of hiding it.
- **Decision records**: replayable evidence graphs, alternatives and their
  reasons, durable status history, and re-evaluation receipts when evidence a
  decision relied on is corrected.
- **Claim checks against the store's own knowledge**, hostile-source
  withholding by default, and tenant-bounded copy recognition.
- **Federation across machines**, PostgreSQL for several writers, and a Helm
  chart.
- **Optional packages**, versioned separately and not needed by the core:
  `memorygovfabric-labs` (research and evaluation) and `memory-fabric-neural`
  0.1.0 (the Neural Memory Observatory, whose release gates beyond
  architecture remain on HOLD: [NMO status](../archive/docs/NMO_FINAL_STATUS_2026-11-29.md)).

## Known limitations

Unchanged in kind from v0.11.0 and listed in full in
[LIMITATIONS.md](LIMITATIONS.md): a plain false claim from a source that has
never misbehaved looks like truth until something contradicts it; injection
screens are text screens; tenancy inside one store is an authorisation
boundary, not a physical one; and there has been no independent security
review.
