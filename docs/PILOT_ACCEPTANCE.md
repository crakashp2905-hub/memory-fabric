# Pilot acceptance: when a pilot closes the release gate

The release checklist ([MEMORY_FABRIC_RELEASE_CHECKLIST.md](MEMORY_FABRIC_RELEASE_CHECKLIST.md))
asks for "a real pilot" before external publication. This page fixes what that
means **before** any pilot runs, so the bar cannot move once numbers arrive.
The operator-facing instructions are [PILOT_KIT.md](PILOT_KIT.md); this page is
for maintainers deciding whether the gate is passed.

## What the gate claims, and what it does not

The gate establishes that the product **operates safely and as documented with
real agents and real users**: withdrawn knowledge stops being used, secrets
stay out, nothing breaks, and the report leaks nothing. It does **not**
establish that MemoryGovFabric improves agents' outcomes. That is a value claim,
and AGENTS.md principles 8 and 8a–8d require a comparison arm, a measured
baseline, an oracle and at least five seeds, which a single uncontrolled pilot
cannot provide. A pilot that passes this gate may not be cited as evidence of
benefit.

## Eligibility

A pilot counts only if all of these hold. Each is read from the content-free
report (`memorygovfabric pilot-report`) unless stated otherwise.

| # | requirement | read from |
|---|---|---|
| E1 | Run by people outside the project, on their own agents and tasks | the team's statement |
| E2 | `span_days` ≥ 14 | report |
| E3 | At least 2 agents with writes or recalls | `agents` |
| E4 | `withdrawn` ≥ 5 (real corrections, not seeded) | report, plus the team's statement |
| E5 | At least 1 protected tool (`ActionGate` / `FabricTools.guarded`) in use | `actions_allowed` + blocked counts |
| E6 | Installed from a tagged release or an exact recorded commit | the team's statement |

## Pass criteria

The gate passes when an eligible pilot meets **every** criterion. These are
safety invariants, so each threshold is the invariant itself rather than a
margin; no ceiling measurement is needed for a property that must hold
exactly.

| # | criterion | threshold | why it is exact |
|---|---|---|---|
| P1 | `exposures_after_withdrawal` | **= 0** | A withdrawn memory shown to an agent is a defect, not a rate |
| P2 | `content_free` | **true** | The report must leak no memory text |
| P3 | Evidence-based blocks after a correction | `blocked_on_evidence` ≥ 1 **if** any agent retried withdrawn evidence; otherwise reported as "not exercised" | The action gate must be seen to refuse at least once when it had the chance |
| P4 | Critical or high defects reported by the team during the pilot | **0 open** at decision time (fixed ones are fine and are added to SECURITY_REVIEW.md) | Same rule as SECURITY_REVIEW.md §4 |
| P5 | Data loss or a store that would not open | **0** | The event log is the source of truth |

`acted_on_evidence_later_withdrawn` and the two median lags are **reported,
not thresholded**. They describe how fast people correct knowledge in that
team, which is the team's behaviour, not the product's. With no baseline to
compare them to, a threshold on them would be a number nobody measured
(AGENTS.md 8d).

## Decision record

When a pilot is submitted, add one row to the table below with the report file's
SHA-256 (the report itself is kept only if the team agrees) and the outcome per
criterion. A failed P1, P2 or P5 is a bug to fix first. The gate stays closed
until a later eligible pilot passes.

| date | team (as they wish to be named) | commit / tag | E1–E6 | P1 | P2 | P3 | P4 | P5 | outcome |
|---|---|---|---|---|---|---|---|---|---|
| — | none yet | — | — | — | — | — | — | — | gate open |
