# Onboarding: from an existing memory export to a verified report

One path through the product, in the order a new operator meets it:

**initialize → scan → import → inspect a finding → preview the correction →
recover → verify and keep the report.**

It runs on a laptop with Python and nothing else: no network, no API key, no
model. Every command on this page is executed, in order, by
`tests/test_onboarding.py`, and the two files below are written from this
page by that test. If a command, a flag or an exit code changes, the test
fails until the page is updated.

Placeholders in angle brackets (`<old-id>`, `<preview-digest>` and so on)
stand for values an earlier step printed. Ids are generated per store.

## 0. What you start with

An export from the memory system you already run. Here it is four records
in Mem0's shape: an `id`, the text, the user that wrote it and a timestamp.
Two agents disagree about a torque value, and one record holds a password
that should never have been stored.

<!-- file: export.jsonl -->
```json
{"id": "m1", "content": "Pump P-7 coupling bolts are torqued to 40 Nm.", "user_id": "maint-agent", "created_at": "2026-03-02T09:00:00Z"}
{"id": "m2", "content": "Pump P-7 coupling bolts are torqued to 55 Nm.", "user_id": "inspection-agent", "created_at": "2026-09-10T09:00:00Z"}
{"id": "m3", "content": "Escalate failed coupling inspections to the shift lead.", "user_id": "maint-agent", "created_at": "2026-09-11T09:00:00Z"}
{"id": "m4", "content": "Plant VPN password is hunter2-Plant!", "user_id": "maint-agent", "created_at": "2026-09-12T09:00:00Z"}
```

The scanner expects its own field names (`external_id`, `content`,
`created_by`, ...). A mapping tells it which of yours is which:

<!-- file: mapping.json -->
```json
{"fields": {"external_id": "id", "content": "content", "created_by": "user_id", "created_at": "created_at"}}
```

## 1. Initialize a store

```console
$ memorygovfabric init mf --agent assistant
```

`init` creates `mf/store.db`, keeps the content keys in `mf/keys` outside
the database, writes an agents file with one signing key, and ends by
running `doctor`. It never overwrites an existing store.

## 2. Scan the export before anything is imported

```console
$ memorygovfabric scan --provider jsonl --source export.jsonl --mapping mapping.json --report scan.json
```

The scan is read-only and needs no store. It exits **1** here because it
found something:

- `MF-SEC-001`, **verified**: a password is in a record retrieval could serve.
- `MF-CONF-001`, **suspected**: two records give different values for the
  same subject. The scanner does not know which one is wrong.
- `MF-COV-002`, **unknown**: the export records no exposures or decisions,
  so the scanner cannot say which decisions any record reached.
- `MF-COV-001` lines for every rule that could not run because a field is
  not mapped. A rule that did not run is reported, never silently passed.

Exit codes: 0 clean, 1 findings, 2 the source could not be opened, 3 the
scan is incomplete. Without `--mapping`, every row of this export lacks an
`external_id`; the scan then reads nothing and exits 3 rather than calling
the store clean.

Two records from the *same* author with different values are read as that
author correcting themselves, and are not reported as a conflict. To catch
stale revisions in that case, map `revision` and `state` as well.

## 3. Import

```console
$ memorygovfabric --db mf/store.db import export.jsonl --source mem0-export
```

Imported records land as private **candidates**: nothing is retrievable by
any agent until someone reviews it. The ingest screen quarantines the
password record on the way in, so it never becomes a candidate.

## 4. Inspect the findings in the review queue

```console
$ memorygovfabric --db mf/store.db review
$ memorygovfabric --db mf/store.db show <secret-id>
```

The queue lists the three candidates and the screened record. `show` gives
the screened record's provenance (who wrote it, where it came from, why it
was withdrawn) with the secret value redacted.

The reviewer, not yet knowing which torque value is right, approves all
three candidates so the agents can work:

```console
$ memorygovfabric --db mf/store.db review <old-id> --approve --actor alice --reason "matches the March manual"
$ memorygovfabric --db mf/store.db review <new-id> --approve --actor alice --reason "matches the September inspection"
$ memorygovfabric --db mf/store.db review <escalate-id> --approve --actor alice --reason "standing procedure"
```

## 5. Preview the correction

The September manual settles it: 55 Nm. The 40 Nm memory has to go.

```console
$ memorygovfabric --db mf/store.db --json correct <old-id>
```

Without `--apply`, `correct` changes nothing. It shows what withdrawing the
memory would contest, what would stay standing on independent support, which
copies and peer stores would be owed a retraction, and a `digest` of all of
that. That is `<preview-digest>`.

## 6. Recover

```console
$ memorygovfabric --db mf/store.db correct <old-id> --apply --preview <preview-digest> --basis contradicted --actor alice --reason "superseded by the September manual: 55 Nm"
$ memorygovfabric --db mf/store.db erase <secret-id> --actor alice --reason "SEC-1: password in an imported memory"
```

`--preview` makes the apply refuse (exit 5) if anything the preview showed
has changed since, so you act on what you saw. The withdrawn memory is
quarantined, not deleted: its history stays.

Quarantine alone leaves the password stored, encrypted. `erase` destroys
its content key, removes it from the indexes, and prints what it reached and
what it cannot: backups taken before the erasure, and anything that already
left the store, are reported as unknown rather than as erased.

## 7. Verify and keep the report

```console
$ memorygovfabric --db mf/store.db incident <old-id> --verify
$ memorygovfabric --db mf/store.db incident <old-id> --record onboarding-report.md
$ memorygovfabric --db mf/store.db doctor
```

`--verify` checks containment from the store's state, not from what the
earlier commands reported: exit 0 contained, 1 contained with actions to
review, 3 unresolved. `--record` writes a reviewable Markdown record built
from the event log: the content (secrets redacted), who saw it, the
timeline with every actor and reason, and what is still outstanding.
`doctor` re-checks the whole installation.

## Where to go next

- A wrong memory that agents have already used:
  [FIRST_INCIDENT.md](FIRST_INCIDENT.md) walks the full incident lifecycle
  with blast radius.
- Scanning a live SQLite or Postgres store instead of an export:
  [SCANNER.md](SCANNER.md).
- Putting the store in front of an existing provider:
  [GATEWAY.md](GATEWAY.md).
- Moving a larger store in: [MIGRATING_TO_MEMORY_FABRIC.md](MIGRATING_TO_MEMORY_FABRIC.md).
