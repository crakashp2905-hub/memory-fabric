# Your first memory incident

This walkthrough handles one wrong memory from report to closed incident,
using only the command line and a local SQLite store. It needs no network,
no API key and no model. It takes about five minutes.

Every command below is executed, in this order, by
`tests/test_first_incident.py`. If a command or its flags change, that test
fails until this page is updated.

The situation: an agent learned "The staging cluster runs in eu-west-2."
Staging has moved to eu-central-1. Agents that read the old memory will
deploy to the wrong region. You need to stop it being shown, find out who
saw it, put the right fact in its place, and leave a record.

Placeholders in angle brackets (`<memory-id>`, `<incident-id>`,
`<replacement-id>`) stand for ids that an earlier step printed. Ids are
generated per store, so yours will differ.

## 1. Get a store with something in it

```console
$ memorygovfabric --db first.db demo
```

`demo` seeds ten memories and 42 episodes. On your own deployment you would
skip this and point `--db` at your store (or use `memorygovfabric init`).

## 2. Find the memory

```console
$ memorygovfabric --db first.db search "staging cluster"
```

`search` reads the index directly and logs nothing, so looking cannot change
any value estimate. Note the id of "The staging cluster runs in eu-west-2."
That is `<memory-id>`. With `--json` before the command name, the full id is
at `memories[0].id`.

## 3. Assess it before acting

```console
$ memorygovfabric --db first.db incident <memory-id>
$ memorygovfabric --db first.db blast-radius <memory-id>
```

`incident` shows who wrote it, who has seen it, and whether other memories
rest on it. `blast-radius` splits what withdrawing it would touch into
**affected** (records derived from it, decisions and executed actions that
cited it), **potentially affected** (agents that were shown it but did not
cite it, peer stores holding a copy) and **unknown**. The unknown lines are
always printed: agents outside this store, and uses of retrieved text that
nobody cited, cannot be seen from here. Blast radius is a lower bound on
consequences, not a list of them.

In the demo store the memory was shown to `ops-agent` six times and cited by
no recorded decision, so it lands under "potentially affected".

## 4. Open an incident

```console
$ memorygovfabric --db first.db --json incidents open <memory-id> --actor alice --reporter bob --severity high --reason "staging moved to eu-central-1"
```

This prints `incident_id`; that is `<incident-id>`. Opening changes nothing
about the memory. It starts a record, in state `DETECTED`, that every later
step appends to with the actor and reason.

## 5. Investigate and contain

```console
$ memorygovfabric --db first.db incidents investigate <incident-id> --actor alice --reason "confirmed in the cloud console"
$ memorygovfabric --db first.db incidents contain <incident-id> --actor alice --reason "wrong region"
```

`investigate` freezes a blast-radius snapshot into the incident, so the
record shows what was known when the decision was taken. `contain` withdraws
the memory: it is no longer retrieved, memories that rest on it are
contested, and retractions are owed to any peer store that holds a copy.
Nothing is deleted; the memory and its history stay inspectable with
`memorygovfabric show` and `memorygovfabric audit`.

A containment that would withdraw many memories at once needs a second
person: pass `--approved-by`.

## 6. Put the right fact in its place

```console
$ memorygovfabric --db first.db --json incidents replace <incident-id> --actor alice --replaces <memory-id> --content "The staging cluster runs in eu-central-1." --reason "region moved"
$ memorygovfabric --db first.db validate <replacement-id> --actor alice --reason "checked against the cloud console"
```

`replace` prints the new memory's id as `candidate`; that is
`<replacement-id>`. The replacement starts as a candidate, linked to the
memory it corrects, and is not shown to agents until someone validates it.
That keeps an incident from being "fixed" by an unreviewed guess.

## 7. Recover, verify, close

```console
$ memorygovfabric --db first.db incidents recover <incident-id> --actor alice --reason "replacement validated"
$ memorygovfabric --db first.db incidents verify <incident-id> --actor alice --reason "checked"
$ memorygovfabric --db first.db incidents close <incident-id> --actor alice --reason "resolved"
```

`verify` re-checks containment from the store's state rather than trusting
the earlier steps: it reports `verified: true` only when the withdrawn
memory is no longer retrievable and nothing it reached is left unresolved.
If verification finds an action that still needs review, use
`incidents reconcile <incident-id> --item action:<n>` before closing.

## 8. Check the result and keep the record

```console
$ memorygovfabric --db first.db search "staging cluster"
$ memorygovfabric --db first.db incidents export <incident-id>
```

The search no longer returns the withdrawn memory, and `memorygovfabric list` shows the replacement as active (how high the replacement ranks depends on the query).
`export` prints the whole incident as JSON (format
`memory-fabric-incident/1`): who reported it, every transition with its actor
and reason, the frozen blast-radius snapshot, and the replacement. Attach it
to your ticket.

## What this does not cover

- **Copies outside this store.** If agents also write to an external memory
  provider through the gateway, pass `--gateway-db` to `blast-radius` so the
  provider's copies are checked. Without it the report says they were not.
- **Secrets in memory.** For a leaked credential, start from
  `memorygovfabric scan` and `memorygovfabric erase` instead; containment alone
  leaves the content stored. See [SECURITY.md](../SECURITY.md).
- **Several memories from one bad source.** `memorygovfabric incident` with no
  id lists candidates the store already suspects, and an incident can hold
  more than one affected memory.

Next: [TROUBLESHOOTING.md](TROUBLESHOOTING.md) for when a step refuses, and
[REFERENCE_DEPLOYMENT.md](REFERENCE_DEPLOYMENT.md) for running a store
others share.
