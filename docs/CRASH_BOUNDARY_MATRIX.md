# Core lifecycle crash-boundary matrix

`tests/test_multiprocess_crash.py` uses child processes that terminate with
`os._exit(70)`: no Python cleanup, database close, or `finally` handler runs.
For every core lifecycle operation—append, correct, withdraw, erase, branch
commit, and governed merge—the same operation is killed at three boundaries:

| Boundary | Injection point | Required reopened state |
|---|---|---|
| Event inserted, chain not extended | `IntegrityChain.extend` is replaced in the child with a hard exit | No event, no projection change, original valid hash chain |
| Event and chain staged, transaction not committed | Operation runs inside an outer store transaction, then hard exit | No operation effect, original head and valid hash chain |
| Transaction committed | Operation returns, then immediate hard exit | Entire operation visible, advanced head and valid hash chain |

Every reopened database is replayed and its integrity chain verified. Branch
commit and merge cover multi-event operations, not only single-row lifecycle
changes. The surrounding suite also kills durable retraction/outbox commits,
forwarded retractions, lost acknowledgements, and repeated mixed boundaries.

The guarantee is database atomicity on the local SQLite implementation. It
does not claim filesystem durability beyond SQLite's configured guarantees or
equivalence on PostgreSQL; backend-specific crash qualification remains a
separate deployment gate.


## Restart during a correction, and clock skew

`tests/test_correction_restart.py` kills a real child process inside the
transaction `correction.apply` opens (nothing survives: the memory stays active,
nothing is owed, the chain verifies) and after it commits (the memory is
quarantined, every recipient is still owed, and the restart converges).

`tests/test_clock_skew.py` asserts that a clock jumping an hour backward
reorders nothing, because order is the sequence number and not the timestamp,
and that a rebuild from the log gives the live state. It also asserts a limit:
credential expiry is checked against the verifying store's clock and there is
no not-before check, so a clock set back extends a credential's life. Revoking
the credential closes that gap, because revocation does not read the clock.
