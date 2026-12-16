# Exact action grant binding

`ActionGate.issue_grant` binds a short-lived grant to the tool, agent, tenant, canonical action target and parameters, and the certificate's evidence IDs and versions. The event log is authoritative for grant expiry; changing a caller's copied `Grant.expires_ms` cannot extend the grant. Execution checks the stored expiry and binding before the effect, and the first allowed use consumes the grant.

`tests/test_authority.py` checks changes to each bound field, target and argument mutation through authorization, expiry, revocation, and single-use behavior. The tests are local contract evidence; they do not prove an external tool honors the idempotency key or that a remote identity provider has no revocation delay.

## The contract, and where each part is tested

| Property | What holds | Test |
|---|---|---|
| Exact grant | a grant names one tool, agent, tenant, target, parameter set and evidence version set; any change is `grant_binding_mismatch` | `test_authority.py::ExactActionGrants` |
| Expiry | the issued expiry in the log decides; a forged client copy cannot extend it | `ExactActionGrants::test_grant_binding_covers_every_action_field_and_uses_issued_expiry` |
| Replay | the first allowed use consumes a grant; a second is `grant_replayed`, also after the store is reopened | `ExactActionGrants::test_a_grant_is_required_and_works_once`, `test_action_contract.py::AcrossARestart` |
| Evidence change between recall and execution | a corrected premise (`evidence_version_moved`) or a withdrawn one (`evidence_withdrawn`) voids an issued grant; a fresh certificate needs a fresh grant | `test_action_contract.py::EvidenceChangesBetweenRecallAndExecution` |
| Approval scope | an approval names one request, one tenant and one certificate, from a listed approver who is not the actor, before its expiry | `test_action_contract.py::ApprovalScope`, `test_action_fence_typed.py::ApprovalBinding` |
| No window | verification and the effect run in one store write transaction, so no withdrawal commits between them | `test_action_fence_typed.py` (`a_concurrent_retraction_waits_for_the_action`, `a_writer_in_another_process_waits_for_the_action`) |
| Idempotency | a key that `executed` is not run again, also after a restart; a different request under a used key is `idempotency_conflict` | `test_action_fence_typed.py::IdempotencyBinding`, `test_action_contract.py::AcrossARestart` |
| Crash | a crash after the effect started leaves the attempt recorded and its outcome unknown; the next call is refused until an explicit retry, which re-verifies | `test_action_crash_typed.py` |

## External effect ambiguity

The store decides and records; the tool acts somewhere the store cannot see.
Three cases cannot be resolved from the store alone, and the gate does not
pretend otherwise:

- **Effect done, record lost.** The process died after the tool acted and
  before the outcome committed. The attempt is recorded; the outcome is not.
  The next call with that key is refused with `retry_required`, never run on
  the assumption that nothing happened.
- **Effect overran its lease** (`timed_out`). The fence was released so a hung
  tool could not stop every write. The record says `fenced: false`, and
  `unfenced_changes()` lists any change to the evidence after that point. The
  window is bounded and recorded, not closed.
- **The tool ignores the idempotency key.** The gate hands the key to the tool
  on every attempt. Whether the external system deduplicates on it is that
  system's property; these tests use a tool that does.

## Reconciliation

For an `uncertain` or `timed_out` key, an operator:

1. checks the external system for an effect carrying the idempotency key;
2. if it happened, records nothing new: a later `execute(..., retry=True)`
   with the same key re-verifies the evidence and lets the tool deduplicate;
3. if it did not, calls `execute(..., retry=True)`, which re-verifies against
   the store as it is now, so evidence withdrawn in the meantime refuses it;
4. reviews `unfenced_changes()` for `timed_out` runs, because the evidence may
   have changed while the effect was in flight.

A retry never reuses the old verification. It cannot run a different action
under the same key (`idempotency_conflict`).

## Policy binding

A grant is also bound to the policy it was issued under: the gate stores
`grant_policy_binding(binding, policy.policy_id)`. If the gate's policy changes
(for example, a new revision is activated in the policy registry), every
pending grant is refused with `grant_binding_mismatch` and must be issued
again under the new policy. Covered by
`tests/test_policy_code.py::WithTheGate::test_a_policy_change_voids_pending_grants`;
see [POLICY_AS_CODE.md](POLICY_AS_CODE.md).
