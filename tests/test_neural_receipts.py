"""NMO trust boundary (ADR 0005, checklist 8.3): a mechanistic receipt can only ever carry
authority='none', and memory_fabric_neural never imports any governance mutation path."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from memory_fabric_neural.provenance.receipts import (
    RECEIPT_KINDS,
    SCHEMA_ID,
    SCHEMA_ID_V1,
    MechanisticReceipt,
    is_expired,
    migrate_v1_to_v2,
    sign,
    verify,
    with_signature,
)

ROOT = Path(__file__).resolve().parents[1]


class ReceiptAuthorityIsAlwaysNone(unittest.TestCase):
    def test_default_authority_is_none(self) -> None:
        r = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=0.5)
        self.assertEqual(r.authority, "none")

    def test_constructing_with_any_other_authority_is_rejected(self) -> None:
        for bad in ("elevated", "full", "read-write", "admin"):
            with self.assertRaises(ValueError):
                MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c",
                                   confidence=0.5, authority=bad)

    def test_confidence_outside_unit_interval_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=1.5)

    def test_wrong_schema_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MechanisticReceipt(schema_id="bogus.v0", execution_id="e1", claim="c", confidence=0.5)


class DependencyClosure(unittest.TestCase):
    """Mirrors tests/test_release_guards.py::DependencyClosure for the labs boundary: no module
    under memory_fabric_neural may import an ActionGate/elevate/grant path, so a future NMO
    feature cannot accidentally wire mechanistic evidence into an authority decision."""

    FORBIDDEN_NAMES = {"ActionGate", "elevate", "grant", "authorize"}

    def test_no_neural_module_imports_a_governance_mutation_symbol(self) -> None:
        src = ROOT / "neural" / "src" / "memory_fabric_neural"
        for path in sorted(src.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        self.assertNotIn(alias.name, self.FORBIDDEN_NAMES,
                                          f"{path.relative_to(ROOT)} imports {alias.name}")

    def test_no_mandatory_runtime_dependency_beyond_the_core(self) -> None:
        import tomllib

        project = tomllib.loads((ROOT / "neural" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["dependencies"], ["memory-fabric==0.19.0"])
        self.assertNotIn("memory-fabric-labs", project["dependencies"])


class ReceiptKinds(unittest.TestCase):
    def test_default_kind_is_capture(self) -> None:
        r = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=0.5)
        self.assertEqual(r.kind, "capture")

    def test_all_nine_checklist_kinds_are_accepted(self) -> None:
        self.assertEqual(len(RECEIPT_KINDS), 9)
        for kind in RECEIPT_KINDS:
            MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c",
                               confidence=0.5, kind=kind)

    def test_an_unknown_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c",
                               confidence=0.5, kind="not-a-real-kind")


class Signing(unittest.TestCase):
    """checklist 8.3: 'protect receipts against forgery, tampering, replay and cross-tenant
    substitution.'"""

    def setUp(self) -> None:
        self.key = b"test-signing-key"
        self.receipt = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c",
                                           confidence=0.8, tenant="tenant-a", score=0.9)

    def test_an_unsigned_receipt_fails_verification(self) -> None:
        self.assertFalse(verify(self.receipt, self.key))

    def test_a_properly_signed_receipt_verifies(self) -> None:
        signed = with_signature(self.receipt, self.key)
        self.assertTrue(verify(signed, self.key))

    def test_verification_fails_under_the_wrong_key(self) -> None:
        signed = with_signature(self.receipt, self.key)
        self.assertFalse(verify(signed, b"wrong-key"))

    def test_tampering_with_any_field_invalidates_the_signature(self) -> None:
        import dataclasses
        signed = with_signature(self.receipt, self.key)
        tampered = dataclasses.replace(signed, confidence=0.1)
        self.assertFalse(verify(tampered, self.key))

    def test_copying_a_signature_onto_a_different_tenant_fails_cross_tenant_substitution(self) -> None:
        import dataclasses
        signed = with_signature(self.receipt, self.key)
        substituted = dataclasses.replace(signed, tenant="tenant-b")  # signature copied over
        self.assertFalse(verify(substituted, self.key))

    def test_sign_is_deterministic_for_the_same_body(self) -> None:
        self.assertEqual(sign(self.receipt, self.key), sign(self.receipt, self.key))


class ExpiryAndRevocation(unittest.TestCase):
    def test_a_receipt_with_no_expiry_never_expires(self) -> None:
        r = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=0.5)
        self.assertFalse(is_expired(r, current_revision="rev-99"))

    def test_a_revoked_receipt_is_always_expired(self) -> None:
        r = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=0.5,
                               revoked=True)
        self.assertTrue(is_expired(r))

    def test_an_expiry_bound_to_a_stale_revision_is_expired(self) -> None:
        r = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1", claim="c", confidence=0.5,
                               expiry="rev-1")
        self.assertTrue(is_expired(r, current_revision="rev-2"))
        self.assertFalse(is_expired(r, current_revision="rev-1"))


class IntegrityAttestationIsNotScientificCorrectness(unittest.TestCase):
    """checklist 12 (NMO-188): 'distinguish integrity attestation from scientific correctness.'
    A valid signature proves the receipt wasn't forged, tampered with, replayed or
    cross-tenant-substituted after it was sealed (Signing, above) -- it says nothing about
    whether the claim it carries is actually true. verify() must pass identically for a
    correct claim and a flatly wrong one, since a scientifically false claim, signed honestly
    at capture time, was never tampered with."""

    def setUp(self) -> None:
        self.key = b"test-signing-key"

    def test_a_correctly_signed_but_scientifically_false_claim_still_verifies(self) -> None:
        false_claim = MechanisticReceipt(
            schema_id=SCHEMA_ID, execution_id="e1",
            claim="neuron 42 causes the model to always answer 'yes'", confidence=0.97,
        )
        signed = with_signature(false_claim, self.key)
        self.assertTrue(verify(signed, self.key))

    def test_verification_cannot_tell_a_true_claim_from_a_false_one(self) -> None:
        true_claim = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e1",
                                         claim="ablating neuron 42 reduces output by 0.1",
                                         confidence=0.6)
        false_claim = MechanisticReceipt(schema_id=SCHEMA_ID, execution_id="e2",
                                          claim="ablating neuron 42 reduces output by 99.0",
                                          confidence=0.6)
        self.assertEqual(verify(with_signature(true_claim, self.key), self.key),
                          verify(with_signature(false_claim, self.key), self.key))


class SchemaMigration(unittest.TestCase):
    def test_a_v1_record_migrates_with_conservative_defaults(self) -> None:
        v1 = {"schema_id": SCHEMA_ID_V1, "execution_id": "e1", "claim": "c", "confidence": 0.5,
              "authority": "none", "supporting_trace_ids": []}
        migrated = migrate_v1_to_v2(v1)
        self.assertEqual(migrated["schema_id"], SCHEMA_ID)
        self.assertEqual(migrated["kind"], "capture")
        self.assertFalse(migrated["revoked"])

    def test_migrating_a_non_v1_record_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            migrate_v1_to_v2({"schema_id": SCHEMA_ID})


if __name__ == "__main__":
    unittest.main()
