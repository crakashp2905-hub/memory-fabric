# Memory pull requests

Status: **experimental** (`memory_prs.py`, `memory_prs_cli.py`; capability
`memory.pull_requests`). Built on [branches](architecture/ADR-001-branch-commit-model.md)
(`branching.py`).

```
memorygovfabric --db s.db pr open fix-p4 --actor ana --title "Correct P-4 rating" --evidence mem_...
memorygovfabric --db s.db pr show pr_01J... --actor rev1
memorygovfabric --db s.db pr review pr_01J... --actor rev1 --verdict approve --comment "matches datasheet"
memorygovfabric --db s.db pr resolve pr_01J... --actor rev2 --resolve 0=take_branch
memorygovfabric --db s.db pr merge pr_01J... --actor rev1 --key merge-1
memorygovfabric --db s.db pr revert pr_01J... --actor rev2 --comment "datasheet was for P-5"
memorygovfabric --db s.db pr list [--state open]
```

Every command except `list` and `show` writes. The registry defaults to
`<db>.prs` or `$MEMORY_FABRIC_PR_REGISTRY`. A refusal exits 2 with
`{"refused": {"code", "message"}}`.

## Before approval nothing changes

A branch's changes are **candidates**, and candidates are not exposable. So
until a proposal is merged it cannot reach retrieval, another branch, a
context bundle or a protected action. An approval on its own changes
nothing. The merge goes through the store's ordinary write path:

| Branch change | Applied with |
|---|---|
| addition | `validate` |
| revision | `revise` |
| withdrawal | `quarantine`, which propagates like any other withdrawal |

## What a reviewer sees (`show`)

- the proposal: id, branch, the head and base revision it was opened on, the
  tenant, the ids in scope, cited evidence, required approvals, expiry and
  history;
- the diff: one row per change, ids and digests only;
- the merge preview: each change's class (`identical`, `compatible`,
  `content_conflict`, `evidence_conflict`, `governance_conflict`,
  `dependency_conflict`, `unknown`) and the decision for it;
- the main memories that contradict a proposed one;
- the recorded decisions (context bundles and gated actions) whose evidence
  includes a memory the proposal revises or withdraws;
- the authority (trust, kind, reasons) of each proposed memory;
- what blocks the merge, by code.

## Who may do what

| Step | Who |
|---|---|
| open | a writer of the branch (owner or member) |
| approve, reject, request changes, resolve | a **named reviewer** of the branch who is not the proposer and did not author a commit on it |
| comment | anyone who may read the branch |
| merge | the owner or a named reviewer, once approvals are current |
| close | the proposer |
| revert | a named reviewer other than the proposer |

A branch with fewer independent reviewers than the approvals required cannot
be proposed (`not_permitted`). Nobody certifies their own change.

## Stale approvals and conflicts

An approval records the digest of the preview the reviewer saw. That digest
covers the branch head, every main record the merge touches (version and
lifecycle), the merge policy and the resolutions. If any of them changes
after the approval, the approval is **stale**. Merge refuses it with
`stale_approval` and the reviewer must approve again.

When main revised a memory after the branch's base, that change is a
`content_conflict`. It is never applied silently. A reviewer resolves it:

- `take_branch`: apply the branch's version;
- `keep_main`: leave main as it is.

A resolution changes what an approval signs, so approvals made before it go
stale.

Two proposals that touch the same memory cannot both merge blind. The first
merge changes main, which makes the second proposal's approvals stale and
its change a conflict to resolve.

## Refusal codes

| Code | Meaning |
|---|---|
| `not_a_reviewer` | not a named reviewer of the branch |
| `self_approval` | the reviewer proposed or authored the change |
| `not_enough_approvals` | fewer current approvals than required |
| `stale_approval` | approvals predate a change to the branch, main or the resolutions |
| `unresolved_conflict` | a content conflict has no resolution |
| `governance_block` | a change is not admissible now: withdrawn target, erased content, other tenant |
| `cannot_determine` | the merge policy could not classify a change |
| `changes_requested` | a reviewer's current verdict is `request_changes` |
| `expired` | past `--ttl-hours` |
| `not_open` | already merged, rejected, closed or reverted |
| `not_permitted` | the actor may not do this step |
| `unknown_proposal` | no such proposal in this tenant |
| `invalid` | malformed input |

## Records

Every step is a new row in an append-only, hash-chained registry
(`verify_chain`). Each row holds:

- the proposal id;
- the kind of step;
- the actor;
- the time;
- a body of ids, digests, verdicts, comments and resolutions.

Memory content is never stored. Rejection, closing, expiry and revert add
records and delete nothing. Revert is a compensating merge: additions are
deprecated and revisions are revised back. Withdrawals are listed as not
reverted, because releasing a quarantined memory is a review decision.

The registry is written **after** the store commits a merge, so it never
claims a merge the store did not make. If the process stops between the
two, retrying with the same `--key` finds the store's own merge record and
records it (`recovered`) without applying anything twice.

## Notifications

`ProposalLedger(..., notify=callable)` calls `callable` with every record as
it is appended. A failing callback never blocks the review. No webhook or
email delivery is built in.

## Tests

`tests/test_memory_prs.py` covers:

- no influence before merge;
- the review view;
- separation of duties;
- unauthorised reviewers and mergers;
- one and two required approvals;
- approvals going stale on a branch change and on a resolution;
- `take_branch` and `keep_main`;
- withdrawn targets and erased dependencies;
- concurrent proposals on one memory;
- crash recovery;
- comments, requested changes and rejection;
- expiry;
- revert;
- tamper detection;
- tenant isolation;
- the command line.

`tests/test_branching.py::Merge::test_an_erased_branch_change_is_never_merged`
covers the merge fix found while writing these.

## Limits

- Proposal records live in their own SQLite file, not in the store's event
  log. Back them up with the store.
- Branches of branches are not supported, and nothing merges into anything
  but main.
- There is no dashboard view yet. Use `pr show`.
