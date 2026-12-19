# Support, issue reporting and end of life

What a user of MemoryGovFabric can expect, and what they cannot. This is alpha
software maintained by one person; nothing below is a service-level agreement.

## Who is supported

- **Supported versions** are the tagged releases listed in
  [VERSIONING.md](VERSIONING.md#supported-versions). An untagged source
  version, including the current one, is not a supported release, however
  green its CI is.
- **Supported platforms** are the Python, operating system and PostgreSQL
  versions CI runs, listed in the same section. Anything else may work and is
  not claimed to.
- **Supported capabilities** are those in [SUPPORTED_SCOPE.md](SUPPORTED_SCOPE.md).
  Experimental modules (`__stability__ = "experimental"`), research code in
  `memorygovfabric_labs`, and capabilities marked "not built" (for example the
  Mem0, Zep and Letta gateway connectors in [GATEWAY.md](GATEWAY.md)) carry
  no support commitment.

## Reporting a problem

The repository is private. Report a bug as an issue in the repository if you
have access to it, otherwise by email to the maintainer listed in
`pyproject.toml`. Include:

1. `memorygovfabric --version` and the output of `memorygovfabric doctor`;
2. a support bundle where it helps ([SUPPORT_BUNDLE.md](SUPPORT_BUNDLE.md)):
   it is redacted by construction, and you should still read it before
   sending it;
3. what you ran, what you expected, and what happened.

Never include real credentials, customer data or memory content you would not
publish.

Response is best effort. There is no committed response time for bugs.

## Reporting a vulnerability

Report it privately, never in an issue or pull request. The channel, what to
include and the acknowledgement time are in
[SECURITY.md](../SECURITY.md#reporting). A fix lands on the latest minor
first, then on the previous minor if that is still in its support window, and
is described in the CHANGELOG once released.

## End of life and upgrades

- **Pre-1.0.** Only the latest minor of a tagged release receives fixes by
  default. Its predecessor receives security fixes only while it is in the
  support window in [VERSIONING.md](VERSIONING.md#supported-versions).
- **Stores are never stranded.** Upgrades run on open, are idempotent and
  are recorded in [MIGRATION.md](MIGRATION.md). Every schema change there is
  additive or comes with a migration, so a store written by any earlier
  version opens in the current one. CI's `rollback` job runs a real drill
  on every push (`experiments/rollback_drill.py`): back up on the last tagged
  release (`v0.11.0`), upgrade and write with the current commit, check the
  old code refuses the upgraded store, restore the backup, and check both
  versions call it sound.
- **Rollback** to an earlier package version is supported only where that
  migration table says the change is additive. Otherwise restore the backup
  taken before the upgrade ([OPERATIONS.md](OPERATIONS.md)).
- **Deprecations** are announced in the CHANGELOG at least one minor release
  before the removal. Dropping a Python version is announced the same way.

## What this policy does not cover

Hosted service, uptime, data recovery from a store the operator did not back
up, and integrations with providers that are not in the gateway's
compatibility table. Paid support has not been offered.
