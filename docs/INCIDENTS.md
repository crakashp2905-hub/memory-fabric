# Blast radius and incident lifecycle

Two workflows for the moment a memory turns out to be wrong. **Blast radius** asks what the memory reached before anyone acts. **Incidents** take it from the finding to a verified recovery, and record every step in the store's own log.

Stability: **beta** (`blast_radius`, `incidents`, `incidents_cli`). Schema: incident events were added in 0.20.0 ([SPEC.md](SPEC.md)).

## Blast radius

```bash
memorygovfabric --db store.db blast-radius MEMORY_ID          # summary
memorygovfabric --db store.db --json blast-radius MEMORY_ID   # the full impact, with its digest
```

The graph is built from records the store already keeps. Every edge is labelled with how it is known, and the three kinds are never merged:

| How it is known | Edges | Counted as |
|---|---|---|
| `proven`, a recorded dependency | derivation parent; a decision that recorded relying on this exact version; an action that named it as evidence; an agent that cited it | **affected** |
| `observed`, the store saw it happen | placed in an agent's context (exposure); sent to another store; withdrawn | **potentially affected** |
| `inferred`, a similarity judgement | recognised copy; recorded relation | shown, never counted as affected. A recognised copy falls with its original because the store's own correction rule says so. |

The impact has four parts:

| Part | Contents |
|---|---|
| **affected** | Records that withdrawal would contest, using the same rules the correction applies; decisions and executed actions that used the memory; agents that cited it |
| **potentially affected** | Agents it was only shown to; stores holding a copy, with each store's acknowledgement state; actions still awaiting reconciliation; records related only by similarity |
| **unknown** | Always present, never empty: what another store did with its copy; agents and uses the store cannot see; anything a traversal budget cut off |
| **not requiring invalidation** | Records still held up by independent support; descendants already withdrawn; descendants already contested (for example by a newer revision of a parent), which are listed rather than dropped |

Traversal is breadth-first and bounded by `--max-nodes` and `--max-depth`. It detects cycles, can be cancelled, and pages its results. A budget of zero, a negative budget, or one above 200,000 nodes is refused. A truncated walk says why it stopped.

Node identity is store / tenant / kind / id, so the same id in two stores is two nodes. An edge that would cross a tenant boundary is refused and counted. The graph and the impact hold ids, versions, agents and sequence numbers, never content.

The impact carries a digest. `check_fresh(fabric, memory_id, digest)` recomputes the impact and raises `StalePreview` if anything it showed has changed: a new derivation, a new copy, a peer acknowledgement. `compare(before, after)` lists what changed. Both are read-only.

### Copies at external memory providers

Without a gateway database, the unknown part says that copies at external memory providers were not checked. With one, the provider copies join the potentially affected part:

```bash
memorygovfabric --db store.db blast-radius MEMORY_ID --gateway-db gateway.db
```

`gateway.serving.provider_coverage` reads the gateway's outbox and reconcile records, read-only. A provider holds a copy when the last acknowledged operation for that memory version was a `put`. The unknown part then adds:

- deliveries that were never acknowledged (pending or dead-lettered);
- namespaces that were never reconciled, or whose last reconcile was incomplete or flagged a finding;
- the paths the gateway cannot observe at all, such as an agent writing to the provider directly.

A provider that confirms nothing is never reported as clean. A missing gateway database is refused, not treated as empty.

### Traversal cost under large fan-out

Measured by `python -m benchmarks.blast_radius_fanout` at commit
`47bceea88e6e1b12fed9a8ecaaaa0f307e95fc0d` in a clean worktree. The graphs have a fan-out of
20 with 5% cross-links;
each figure is the median of 3 repeats, on one host with
4 logical CPUs. Raw results:
[cp04-blast-radius-fanout.json](../research/results/cp04-blast-radius-fanout.json).

| graph edges | default budget (5,000 nodes) | hard max (200,000 nodes) | peak RSS | over the hard max |
|---:|---:|---:|---:|---|
| 10,500 | 7.1 ms, 5,000 nodes (max_nodes) | 16.8 ms, 10,001 nodes (complete) | 49 MB | refused |
| 105,000 | 10.0 ms, 5,000 nodes (max_nodes) | 295.7 ms, 100,001 nodes (complete) | 134 MB | refused |
| 1,050,000 | 6.7 ms, 5,000 nodes (max_nodes) | 463.8 ms, 200,000 nodes (max_nodes) | 600 MB | refused |

The default budget answers in milliseconds whatever the graph size, and says
it stopped early (`max_nodes`). A walk at the hard maximum is bounded in both
time and memory. A request above the hard maximum is refused
(`TraversalRefused`), never run unbounded. A truncated walk is reported as
truncated, never as the whole blast radius.

## Incident lifecycle

```
DETECTED → INVESTIGATING → CONTAINED → CORRECTING → RECOVERING → VERIFIED → CLOSED
```

The other transitions:

- DETECTED or INVESTIGATING can close as a false alarm, with a reason.
- RECOVERING can go back to CORRECTING (partial recovery).
- VERIFIED can go back to CORRECTING.
- CLOSED can reopen to INVESTIGATING, with a reason.

Escalation raises severity without changing state. An illegal transition appends nothing.

```bash
mf="memorygovfabric --db store.db"
$mf incidents open MEMORY_ID --reporter ana --severity high      # or: from scanner findings (API)
$mf incidents investigate INC --actor ana                        # records the blast radius
$mf incidents contain INC --actor ana --reason "wrong policy" [--approved-by lead]
$mf incidents replace INC --actor ana --replaces MEMORY_ID --content "corrected text"
$mf incidents recover INC --actor ana                            # queues affected decisions
$mf incidents verify INC --actor ana                             # exit 0 verified, 3 unresolved
$mf incidents reconcile INC --actor ana --item action:42 --reason "checked: not paid out"
$mf incidents close INC --actor ana
$mf incidents export INC                                         # redacted evidence report
```

Every change except `open`, `list`, `show` and `export` needs `--actor`. The rules each step enforces:

- **Deduplication** is by affected memory version. A second finding about the same version joins the open incident as linked evidence. It is kept, never suppressed. `IncidentLedger.from_scanner_findings` turns scanner findings on a native store into incidents the same way.
- **Containment** quarantines each affected memory through `correction.apply`, checked against the blast-radius digest recorded at investigation.
  - A memory whose blast radius has changed since then is refused and stays active. The incident stays in INVESTIGATING until a fresh investigation records the current one.
  - More than 5 memories, or memories by more than one author, need `--approved-by` from a second principal.
  - No single step withdraws more than 200.
- **Replacement evidence** is written as a candidate. It becomes usable only through the store's existing validation, never because a person or a model proposed it.
- **Recovery** queues every decision that recorded relying on an affected version, for deterministic replay. A gate record that has no replayable decision record is queued for supervised review and labelled not replayable.
- **Verification** reads current state (`response.verify_recovery`). It requires all of the following:
  - every affected memory is withdrawn;
  - every record derived directly from it, unless it has independent support, is withdrawn or contested;
  - every peer has acknowledged the retraction;
  - every action that used the memory has been reconciled by a person.

  An offline peer keeps the incident in RECOVERING. **CLOSED requires VERIFIED, and nothing closes on its own.** The store cannot undo an executed external action. It lists that action for review and never reports it as reversed.
- **Retry and crash recovery**: incident state is replayed from the log. A step carries a key, and its event id is derived from that key, so a retried step lands once.
- **Notes** that look like a secret or personal data are refused.
- **Notifications**: `IncidentLedger(notify=...)` calls a function on every change, for example to post a webhook. If the call fails, the failure is recorded and the workflow carries on.
- **Metrics** (`ledger.metrics(id)`), each computed from the log:
  - time to detect, contain and recover;
  - false blocks, meaning memories contained and later released;
  - correction completeness;
  - records kept on independent support;
  - operator steps;
  - what is still unresolved.

## The flagship scenario

[examples/flagship_incident.py](../examples/flagship_incident.py) runs the
whole path once on synthetic data: scanner finding, incident, containment,
gateway reconciliation, a refused stale action beside an allowed unrelated
one, a peer shown as pending until it acknowledges, verification and close.
It runs the same workload against the bare provider with a manual delete, and
prints both arms' counters side by side (`tests/test_flagship_incident.py`
pins them). It is a scripted demonstration, not a measurement. The Time
Machine reconstruction named in checklist §19 is not built.

## Measured across a scenario set

`python -m benchmarks.incident_scenarios` generates 25 synthetic scenarios (five
families, seeds 11 to 15; 716 records, 150 gated actions) and takes each from
the finding to CLOSED with the commands above, as one scripted operator. Ground
truth comes from the generator's declared premises, not from the store. Commit
`70f49a4eb82702408fc5e967ea30822062b490a2`; raw results in
[cp05-incident-scenarios.json](../research/results/cp05-incident-scenarios.json).

| family | closed | false blocks | completeness | valid actions refused | missed blocks | commands (median) | review items | unresolved at first verify (median) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| chain (depth 3 to 6) | 5/5 | 0 | 1.00 | 0 | 0 | 8 | 2 | 0 |
| fan-out (width 3 to 6) | 5/5 | 0 | 1.00 | 0 | 0 | 8 | 2 | 0 |
| diamond (records also resting on a correct source) | 5/5 | 3 | 1.00 | 12 | 0 | 9 | 3 | 1 |
| offline peer holding a copy | 5/5 | 0 | 1.00 | 0 | 0 | 10 | 3 | 2 |
| two incorrect roots by different authors | 5/5 | 0 | 1.00 | 0 | 0 | 10 | 5 | 1 |

- Every should-withdraw record was withdrawn, no action on withdrawn evidence
  was allowed, and every incident verified and closed with nothing unresolved.
- Machine time for the operator's commands, as medians over all 25: open
  0.16 ms, investigate and contain 5.3 ms, recover to verified 5.0 ms. The
  slowest single scenario took 62.9 ms to contain and 16.4 ms to recover. This
  is not response time: the people deciding are not in it.
- **The diamond family is where the workflow costs something.** Three records
  whose alternative premise was the correct source were withdrawn anyway,
  because the support rule does not count an alternative that is also an
  ancestor of a lost premise as independent. Twelve gated actions on records
  that kept their support were refused after containment: eleven because a
  record with a withdrawn ancestor drops to untrusted authority until someone
  reviews it (a hard reason, by design; see `authority.py`), and one on a
  record that was itself contested. Both are conservative: they block valid
  work, they never let invalid work through.
- An offline peer holds verification until its acknowledgement arrives (two
  unresolved items at the first verify, none at close).

Synthetic scenarios with one scripted operator on one host. It measures what the
workflow does with what the store recorded, not how an organisation responds to
a real incident, and it is not a pilot.

## Control Center views

`memorygovfabric --db store.db serve` has three tabs for this work, visible to the security role (and Incidents to the lead role):

| Tab | API | Shows |
|---|---|---|
| Blast radius | `/api/blast/ID`, `/api/blast/ID/export` | The graph laid out by depth, with edge style by how it is known (proven solid, observed dashed, inferred dotted) and a red ring on any record that is not active. Filters by edge kind and confidence, and budgets (`max_nodes` up to 5,000, `max_depth` up to 64). A review queue ordered by what to check first, each row with the existing command that checks it. A redacted JSON export. |
| Incidents | `/api/incidents`, `/api/incidents/inc_ID`, `/api/incidents/inc_ID/export` | Open incidents, the approval each one waits on (a second approver when containment exceeds the mass limit or spans several authors), the timeline with notes, metrics, verification and a redacted export. |
| Health scan | `/api/scan`, `/api/scan/FINDING_ID` | A scanner report given with `serve --scan-report report.json [--scan-triage triage.json]`: facets, filters, each finding's redacted evidence, related findings, triage history and the `scan-triage` commands for it. |

The blast tab reads the gateway database named by `MEMORY_FABRIC_GATEWAY_DB`, if set. Every view projects through an allowlist of fields and shows ids, versions and counts, never memory content. `tests/test_scan_view.py` and `tests/test_incident_view.py` cover them.

## What these do not do

- They see one store and what it recorded. A peer's onward copies, and agents that read memory outside this store, are reported as unknown rather than guessed.
- An exposure means a memory was placed in context. It does not prove the memory was used.
- Neither workflow decides what is true. They follow the store's recorded dependencies and its correction rules.
- The Control Center views below read the same functions. They add no edges of their own and change nothing.

## Metrics across a scenario set

`experiments/cp05_incident_scenarios.py` takes 30 seeded incidents (seed 20261401) from open
to CLOSED: one wrong policy derived by 1 to 5 agents, 0 to 3 gated actions, an optional peer
that is offline until delivery, and an independent correct branch of 2 to 4 records. The run is
`research/results/cp05-incident-scenarios.json` (config, seed and commit inside it).

What it measures: scenarios closed, unresolved dependencies at the end, independent records
withdrawn (false blocks), correction completeness, stale actions refused and valid actions still
allowed after containment, operator steps, and store time to detect, contain and recover.
What it does not: store time is time the store spends on this machine with no human think time,
and operator steps count commands, not effort. It is a scenario set, not a pilot, so it says
nothing about how long real operators take or how much work they find it.
