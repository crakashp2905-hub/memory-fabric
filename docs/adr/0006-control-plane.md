# ADR 0006 — The Agent Memory Control Plane around the existing ledger

**Status:** accepted 2026-12-14 (product-completion checklist §1, CP01-06 and CP01-10).

**Context.** The product-completion checklist turns the governed store into a
control plane that sits in front of memory systems an organisation already
runs (Qdrant, Mem0, Zep/Graphiti, Letta, SQL). It adds a read-only scanner, a
blast-radius traversal, an incident workflow and a provider gateway. Each of
those could have become a second source of truth: a provider's copy, a
scanner's index or an incident's snapshot. Two authorities for the same memory
disagree silently, and the one that loses is usually the one with the
provenance.

**Decision.**

1. **The MemoryGovFabric event log stays the only authority.** Lifecycle,
   provenance, authority, tenant and version come from it. Providers hold
   projections or are linked external stores, reconciled against the ledger;
   nothing a provider returns can raise a memory's authority, and a record the
   ledger does not know is reported as `ungoverned`, never imported.
2. **New surfaces reuse the existing primitives.** Containment goes through
   `correction.apply`, action checks through `ActionGate`, recovery checks
   through `response.verify_recovery`, and incident state is new event types in
   the same log. Nothing is reimplemented to be renamed.
3. **Observation before enforcement.** The gateway starts in `observe` and
   enters `enforce` only for a qualified provider with every capability in
   `ENFORCE_REQUIRES`. The scanner never writes to the store it scans.
4. **Mass withdrawal needs two people.** The incident workflow withdraws only
   memories whose blast radius digest was shown, and above `MASS_LIMIT` or
   across several authors it needs a second approver.
5. **Unknown is a first-class answer.** Every surface reports what it did not
   see (`CoverageReport`, MF-COV findings, the blast radius's unknown part),
   and never reports a gap as safe.
6. **Boundary contracts are versioned.** `gateway/contract.py` holds the
   references, receipts, coverage reports and refusals at `CONTRACT_VERSION`;
   another version is refused, not guessed.

**Consequences.**

- A remote effect is never committed atomically with the ledger. The outbox
  states (`pending`, `acknowledged`, `unconfirmed`, `ambiguous`, `dead_letter`,
  `superseded`, `refused`) are reported as they are, and an executed external
  action is reconciled by a person.
- Providers without compare-and-swap are ordered by the gateway only. A client
  that bypasses the gateway is last-writer-wins at the provider, and
  `reconcile` reports the result as modified out of band.
- The supported feature set for the first control-plane release is what
  docs/STABILITY.md marks `stable` or `beta`, plus the gateway (experimental)
  with its qualified providers. Vega stays shadow or off, CDM advisory, and
  the archived NMO package is not a dependency.

**Migration.** None is implicit. Adding the gateway in `observe` changes no
stored data, and `reconcile` reports what a provider already holds. The
incident events (schema 0.20.0) are new event types, so older stores replay
unchanged.

**Rollback.** Put the gateway back in `observe`, or remove it: the ledger and
each provider keep their data. A 0.19.x package ignores the incident event
types it does not know (docs/EVENT_SCHEMA_COMPATIBILITY.md).

**See** [docs/CONTROL_PLANE.md](../CONTROL_PLANE.md) for the path map,
deployment profiles, delivery semantics and transaction states.
