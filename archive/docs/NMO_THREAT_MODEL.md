# Neural Memory Observatory: threat model

Checklist 8.2: "threat model covering malicious tenants, models, trace files, agents, insiders
and resource abuse." Each threat has a control, a test, and a residual risk, following the
convention of `docs/VEGA_CDM_THREAT_MODEL.md`. Tests are under `tests/test_neural_*.py` unless
named otherwise. Where no control exists yet, that is stated as the residual risk, not hidden.

| Threat | Control | Test | Residual risk |
|---|---|---|---|
| A malicious or corrupted checkpoint executes code on load | `checkpoint_security.inspect_checkpoint` allow-lists safetensors/gguf by extension and magic bytes, rejecting pickle-based formats regardless of claimed extension | `test_neural_checkpoint_security.py::RenamedFileIsNotTrustedByExtension` | A real backend's own loader is not wired to call this yet (NMO-023, BLOCKED_RESOURCE: no tensor runtime installed) |
| A malicious or corrupted checkpoint declares an oversized tensor shape to exhaust memory | `checkpoint_security.validate_tensor_shape` rejects a declared element count above a stated cap before any allocation | `test_neural_checkpoint_security.py::TensorShapeValidation` | The cap is a static constant, not derived from measured available memory |
| A tenant reads, intervenes on, or exports another tenant's traces/receipts | `permissions.require()` checks both the capability and the resource's own tenant; a credential with every capability still cannot cross tenants | `test_neural_permissions.py::TenantBinding` | Not yet wired into `ActivationRecorder`/`causality`/`provenance` call sites — the enforcement primitive exists, the call-site integration does not |
| A credential with one capability (e.g. capture) is used for another (e.g. export) | Four separate `Capability` values, checked independently | `test_neural_permissions.py::CapabilitySeparation` | None known in the tested paths |
| Two concurrent agents' sessions read or corrupt each other's state | `sessions.SessionManager` gives each session its own cache and rejects cross-agent access, checked under real thread contention | `test_neural_sessions.py::CrossAgentIsolation`, `::ConcurrentAccess` | The reference backend has no real KV cache to isolate yet; this models the contract a real backend's cache would need |
| A forged or tampered receipt is presented as evidence | `receipts.sign`/`verify` (HMAC-SHA256, this repository's existing primitive) detect any changed field | `test_neural_receipts.py::Signing::test_tampering_with_any_field_invalidates_the_signature` | The signing key's own distribution/rotation is out of scope for this package |
| A receipt is copied from one tenant onto another ("cross-tenant substitution") | `tenant` is part of the signed body; copying a signature onto a different tenant fails verification | `test_neural_receipts.py::Signing::test_copying_a_signature_onto_a_different_tenant_fails_cross_tenant_substitution` | None known in the tested paths |
| A model proposes a semantic-role label that reads as a governance/authority claim | `semantic_roles.screen_model_generated_label` rejects authority-escalation vocabulary in any label marked `model_generated=True` before construction | `test_neural_semantic_roles.py::InjectionScreening` | The term list is a fixed denylist, not a learned classifier — a sufficiently indirect phrasing could still pass |
| A mechanistic receipt is treated as sufficient authority for an action | `MechanisticReceipt.__post_init__` refuses any `authority` other than `"none"`; `DependencyClosure` test asserts no neural module imports `ActionGate`/`elevate`/`grant`/`authorize` | `test_neural_receipts.py::ReceiptAuthorityIsAlwaysNone`, `test_neural_receipts.py::DependencyClosure` | None known — this is the core trust boundary from ADR 0005 and is checked on every push |
| A causal intervention permanently alters a runtime's weights | Every intervention mutates only local forward-pass state (`ReferenceRuntime._do_forward`); never `self._layer_weights`/`self._embedding` | `test_neural_causality.py::NoPermanentWeightModification` | Only checked against the reference backend; a real backend needs its own such test |
| An insider with filesystem access reads raw activation tensors from an on-disk sidecar | None implemented — no sidecar storage exists yet (checklist 8.1) | — | `NOT_STARTED`; recorded honestly rather than assumed covered by the in-memory-only current design |
| A worker process capturing activations is compromised and reaches live tools or the network | None implemented — no worker-process sandboxing exists yet; this package runs in-process | — | `NOT_STARTED` (checklist 8.2's "sandbox workers... no live tool access"); this in-process design has no live-tool surface to reach, but that is an absence of opportunity, not a designed sandbox |
| Raw activations or fingerprints leak recoverable sensitive content | `sensitivity.classify()` marks raw activations and traces `RESTRICTED`, the highest level, so downstream storage code has an explicit signal | `test_neural_sensitivity.py::Classification` | No measurement of *actual* recoverability (checklist: "evaluate sensitive information recoverability from activations") has been done — that needs a real model and real content to attempt extraction against |
| Resource abuse: an agent opens unbounded sessions or runs unbounded interventions | `capture/bounded.py`'s `CapturePolicy` bounds buffer size, sampling and retention per capture call | `test_neural_bounded_capture.py::BoundedBuffer` | No cap yet on total sessions per agent or total interventions per time window |

## What this threat model does not cover

Independent security review (checklist 8.2's own closing bullet: "obtain independent security
review before high-assurance claims; record external blocker honestly") has not happened and is
recorded `BLOCKED_EXTERNAL` in `research/checklist/nmo-ledger.json`, not claimed here. This
document is the implementing agent's own analysis, which per NMO-012 is explicitly not a
substitute for one.
