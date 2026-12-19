"""Memory trust passports: issue, verify, revoke, import between isolated stores."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric
from memorygovfabric import passport as pp
from memorygovfabric.identity import DEFAULT_TENANT

try:
    import cryptography  # noqa: F401
    HAVE_CRYPTO = True
except ImportError:
    HAVE_CRYPTO = False
# The `passport` CI job sets this, so a missing package fails there instead of skipping.
NEEDS_CRYPTO = unittest.skipUnless(HAVE_CRYPTO or os.environ.get("MF_REQUIRE_CRYPTO"),
                                   "cryptography not installed (the passport CI job runs these)")

T0 = 1_800_000_000_000
HOUR = 3600 * 1000
FIXED_PRIVATE = bytes(range(32))


class Clock:
    def __init__(self, now: int = T0) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


def counter() -> object:
    n = iter(range(10_000))
    return lambda: f"{next(n):032x}"


@NEEDS_CRYPTO
class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.a = MemoryFabric(":memory:", auto_activate=True)
        self.b = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.parent = self.a.remember("ana", "Pump P-4 was inspected on 2026-11-02.",
                                      scope="team")
        self.m = self.a.remember("ana", "Pump P-4 runs safely below 30 bar.", scope="team",
                                 parents=[(self.parent, 1)])
        self.clock = Clock()
        self.issuer = pp.Issuer("acme", "k1", FIXED_PRIVATE, clock=self.clock,
                                nonce=counter())  # type: ignore[arg-type]
        self.trust = pp.TrustStore()
        self.trust.add(pp.TrustedKey("acme", "k1", self.issuer.public_key,
                                     tenants=frozenset({DEFAULT_TENANT})))
        self.replay = pp.ReplayGuard()
        self.addCleanup(self.replay.close)

    def issue(self, **kw: object) -> dict:
        kw.setdefault("audience", self.b.store_id)
        return self.issuer.issue(self.a, self.m, **kw)  # type: ignore[arg-type]

    def check(self, doc: dict, **kw: object) -> pp.Verification:
        kw.setdefault("audience", self.b.store_id)
        kw.setdefault("now_ms", T0 + 1000)
        return pp.verify(doc, self.trust, **kw)  # type: ignore[arg-type]


class Envelope(Base):
    def test_minimum_disclosure_by_default(self) -> None:
        doc = self.issue()
        self.assertNotIn("content", doc)
        text = json.dumps(doc)
        self.assertNotIn("30 bar", text)
        self.assertNotIn("ana", json.dumps(doc["subject"]["origin"]))
        s = doc["subject"]
        self.assertEqual(s["version"], 1)
        self.assertEqual(s["tenant_id"], DEFAULT_TENANT)
        self.assertEqual(len(s["content_sha256"]), 64)
        self.assertEqual(s["derivation"][0]["memory_id"], self.parent)
        self.assertEqual(s["derivation"][0]["status"], "present")
        self.assertEqual(s["correction_status"]["lifecycle_state"], "active")
        self.assertEqual(doc["disclosure"]["content"], False)

    def test_content_needs_a_named_permission(self) -> None:
        with self.assertRaises(pp.PassportRefused) as cm:
            self.issue(include_content=True)
        self.assertEqual(cm.exception.code, "PERMISSION_REQUIRED")
        doc = self.issue(include_content=True, content_permission="dpa-2026-07")
        self.assertEqual(doc["content"], "Pump P-4 runs safely below 30 bar.")
        self.assertEqual(doc["disclosure"]["content_permission"], "dpa-2026-07")

    def test_restricted_content_never_leaves(self) -> None:
        r = self.a.remember("ana", "Restricted note about valve 9.",
                            security_class="restricted")
        with self.assertRaises(pp.PassportRefused) as cm:
            self.issuer.issue(self.a, r, audience=self.b.store_id, include_content=True,
                              content_permission="p")
        self.assertEqual(cm.exception.code, "RESTRICTED_CONTENT")

    def test_erased_subject_and_erased_parent(self) -> None:
        self.a.erase_content(self.parent, reason="subject request", actor="dpo")
        doc = self.issue()
        ref = doc["subject"]["derivation"][0]
        self.assertEqual(ref["status"], "erased")
        self.assertNotIn("content_sha256", ref)
        with self.assertRaises(pp.PassportRefused) as cm:
            self.issuer.issue(self.a, self.parent, audience=self.b.store_id)
        self.assertEqual(cm.exception.code, "ERASED")

    def test_canonical_form_rejects_floats(self) -> None:
        with self.assertRaises(pp.PassportRefused):
            pp.canonical({"x": 1.5})

    def test_ed25519_signatures_are_deterministic(self) -> None:
        one = self.issue()
        self.issuer = pp.Issuer("acme", "k1", FIXED_PRIVATE, clock=self.clock,
                                nonce=counter())  # type: ignore[arg-type]
        self.assertEqual(one, self.issue())


class Verify(Base):
    def test_valid_offline_discloses_missing_freshness(self) -> None:
        v = self.check(self.issue())
        self.assertEqual(v.status, pp.VALID_OFFLINE)
        self.assertEqual(v.freshness["revocation"], "unavailable")
        self.assertIn("REVOCATION_UNAVAILABLE", v.reasons)
        self.assertIn("does not prove", v.to_json()["note"])

    def test_valid_with_current_revocation_list(self) -> None:
        doc = self.issue()
        rl = self.issuer.revocations([], sequence=1)
        v = self.check(doc, revocations=[rl])
        self.assertEqual(v.status, pp.VALID, v.reasons)
        stale = self.check(doc, revocations=[rl], now_ms=T0 + 2 * HOUR)
        self.assertEqual(stale.status, pp.VALID_OFFLINE)
        self.assertEqual(stale.freshness["revocation"], "stale")

    def assertRejected(self, doc: dict, code: str, **kw: object) -> None:
        v = self.check(doc, **kw)
        self.assertEqual(v.status, pp.INVALID, v.to_json())
        self.assertEqual(v.reasons[0], code)

    def test_tampering(self) -> None:
        doc = self.issue(include_content=True, content_permission="p")
        for path, value in [(("subject", "version"), 2), (("subject", "tenant_id"), "tn_x"),
                            (("audience",), "someone-else"), (("expires_at_ms",), T0 * 2)]:
            bad = copy.deepcopy(doc)
            target = bad
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = value
            self.assertRejected(bad, "BAD_SIGNATURE")
        bad = copy.deepcopy(doc)
        bad["content"] = "Pump P-4 runs safely below 90 bar."
        self.assertRejected(bad, "BAD_SIGNATURE")

    def test_content_digest_is_checked_even_when_signed(self) -> None:
        doc = self.issue(include_content=True, content_permission="p")
        doc.pop("signature")
        doc["content"] = "something else"
        self.assertRejected(self.issuer._sign(doc), "CONTENT_DIGEST_MISMATCH")

    def test_expiry_and_future_issue(self) -> None:
        doc = self.issue(ttl_ms=HOUR)
        self.assertRejected(doc, "EXPIRED", now_ms=T0 + HOUR)
        self.assertRejected(doc, "NOT_YET_VALID", now_ms=T0 - 10 * 60 * 1000)

    def test_wrong_audience(self) -> None:
        self.assertRejected(self.issue(), "WRONG_AUDIENCE", audience=self.a.store_id)

    def test_unknown_issuer_and_key(self) -> None:
        other = pp.Issuer("mallory", "k1", bytes(32), clock=self.clock)
        self.assertRejected(other.issue(self.a, self.m, audience=self.b.store_id),
                            "UNKNOWN_ISSUER")
        rogue = pp.Issuer("acme", "k9", bytes(32), clock=self.clock)
        self.assertRejected(rogue.issue(self.a, self.m, audience=self.b.store_id), "UNKNOWN_KEY")

    def test_substituted_key_fails_signature(self) -> None:
        # Signed by another key but claiming acme/k1.
        rogue = pp.Issuer("acme", "k1", bytes(32), clock=self.clock)
        self.assertRejected(rogue.issue(self.a, self.m, audience=self.b.store_id),
                            "BAD_SIGNATURE")

    def test_cross_tenant_substitution(self) -> None:
        other = self.a.remember("ana", "Tenant B pump note.", scope="team", tenant_id="tn_b")
        doc = self.issuer.issue(self.a, other, audience=self.b.store_id)
        self.assertRejected(doc, "TENANT_NOT_AUTHORIZED")

    def test_scope_authorization(self) -> None:
        private = self.a.remember("ana", "A private scratch note.")
        doc = self.issuer.issue(self.a, private, audience=self.b.store_id)
        self.assertRejected(doc, "SCOPE_NOT_AUTHORIZED")

    def test_unsupported_version_and_hmac(self) -> None:
        doc = self.issue()
        self.assertRejected({**doc, "format": "mf-trust-passport/2"}, "UNSUPPORTED_VERSION")
        hmac = copy.deepcopy(doc)
        hmac["issuer"]["algorithm"] = "hmac-sha256"
        self.assertRejected(hmac, "ALGORITHM_NOT_ACCEPTED")
        self.assertRejected({"format": pp.FORMAT}, "MALFORMED")
        self.assertRejected({**doc, "issued_at_ms": 1.5}, "MALFORMED")

    def test_passport_revocation(self) -> None:
        doc = self.issue()
        rl = self.issuer.revocations([doc["passport_id"]], sequence=2)
        self.assertRejected(doc, "PASSPORT_REVOKED", revocations=[rl])
        # An older list does not un-revoke.
        older = self.issuer.revocations([], sequence=1)
        self.assertRejected(doc, "PASSPORT_REVOKED", revocations=[older, rl])
        # A list signed by someone else is ignored, not trusted.
        forged = pp.Issuer("acme", "k1", bytes(32), clock=self.clock).revocations(
            [], sequence=99)
        self.assertRejected(doc, "PASSPORT_REVOKED", revocations=[rl, forged])

    def test_revoked_issuer_key(self) -> None:
        doc = self.issue()
        self.trust.revoke("acme", "k1", T0 + 500)
        self.assertRejected(doc, "KEY_REVOKED")

    def test_issuer_can_revoke_its_own_key(self) -> None:
        doc = self.issue()
        rl = self.issuer.revocations([], sequence=1, revoked_keys=["k1"])
        self.assertRejected(doc, "KEY_REVOKED", revocations=[rl])

    def test_rotation(self) -> None:
        old_doc = self.issue()
        self.trust.revoke  # noqa: B018 - rotation, not revocation
        k1 = self.trust.find("acme", "k1")
        assert k1 is not None
        self.trust.keys[0] = pp.TrustedKey("acme", "k1", k1.public_key,
                                           not_after_ms=T0 + 10, tenants=k1.tenants)
        new_private, new_public = pp.generate_key()
        self.trust.add(pp.TrustedKey("acme", "k2", new_public, not_before_ms=T0,
                                     tenants=k1.tenants))
        self.assertEqual(self.check(old_doc).status, pp.VALID_OFFLINE)
        self.clock.now = T0 + 100
        late = self.issue()  # still signed with k1, after its window closed
        self.assertRejected(late, "KEY_NOT_VALID_AT_ISSUE", now_ms=T0 + 200)
        k2 = pp.Issuer("acme", "k2", new_private, clock=self.clock)
        self.assertEqual(self.check(k2.issue(self.a, self.m, audience=self.b.store_id),
                                    now_ms=T0 + 200).status, pp.VALID_OFFLINE)

    def test_oversized(self) -> None:
        doc = self.issue()
        doc["subject"]["padding"] = "x" * (pp.MAX_BYTES + 1)
        self.assertRejected(doc, "TOO_LARGE")

    def test_ttl_bound(self) -> None:
        with self.assertRaises(pp.PassportRefused):
            self.issue(ttl_ms=pp.MAX_TTL_MS + 1)


class Import(Base):
    def doc(self) -> dict:
        return self.issue(include_content=True, content_permission="dpa-2026-07")

    def test_imports_quarantined_and_not_retrievable(self) -> None:
        out = pp.import_passport(self.b, self.doc(), self.trust, recipient_agent="bob",
                                 replay=self.replay, now_ms=T0 + 1000)
        mid = out["memory_id"]
        self.assertEqual(out["lifecycle_state"], "quarantined")
        self.assertEqual(self.b.lifecycle_of(mid).value, "quarantined")
        self.assertNotIn(mid, [m.id for m in self.b.retrieve("bob", "pump P-4 bar")])
        ctx = self.b.get(mid).context["passport"]
        self.assertEqual(ctx["trust"], "unverified-claim")
        self.assertEqual(ctx["origin_memory_id"], self.m)
        self.assertEqual(self.b.get(mid).provenance.method.value, "imported")
        self.assertIn("grants it no authority", out["note"])

    def test_replay_refused(self) -> None:
        doc = self.doc()
        pp.import_passport(self.b, doc, self.trust, recipient_agent="bob", replay=self.replay,
                           now_ms=T0 + 1000)
        with self.assertRaises(pp.PassportRefused) as cm:
            pp.import_passport(self.b, doc, self.trust, recipient_agent="bob",
                               replay=self.replay, now_ms=T0 + 2000)
        self.assertEqual(cm.exception.code, "REPLAYED")

    def test_reference_only_cannot_import(self) -> None:
        with self.assertRaises(pp.PassportRefused) as cm:
            pp.import_passport(self.b, self.issue(), self.trust, recipient_agent="bob",
                               replay=self.replay, now_ms=T0 + 1000)
        self.assertEqual(cm.exception.code, "NO_CONTENT")

    def test_invalid_passport_writes_nothing(self) -> None:
        bad = self.doc()
        bad["content"] = "Pump P-4 runs safely below 90 bar."
        before = len(self.b.state.memories)
        with self.assertRaises(pp.PassportRefused) as cm:
            pp.import_passport(self.b, bad, self.trust, recipient_agent="bob",
                               replay=self.replay, now_ms=T0 + 1000)
        self.assertEqual(cm.exception.code, "BAD_SIGNATURE")
        self.assertEqual(len(self.b.state.memories), before)
        self.assertFalse(self.replay.seen(bad["passport_id"]))

    def test_withdrawn_at_issuer(self) -> None:
        self.a.quarantine(self.m, "found wrong", actor="ops")
        doc = self.issue()
        self.assertTrue(doc["subject"]["correction_status"]["withdrawn"])
        with self.assertRaises(pp.PassportRefused) as cm:
            self.issue(include_content=True, content_permission="p")
        self.assertEqual(cm.exception.code, "WITHDRAWN")

    def test_tenant_mismatch(self) -> None:
        with self.assertRaises(pp.PassportRefused) as cm:
            pp.import_passport(self.b, self.doc(), self.trust, recipient_agent="bob",
                               replay=self.replay, now_ms=T0 + 1000, tenant_id="tn_other")
        self.assertEqual(cm.exception.code, "TENANT_MISMATCH")

    def test_require_fresh(self) -> None:
        with self.assertRaises(pp.PassportRefused) as cm:
            pp.import_passport(self.b, self.doc(), self.trust, recipient_agent="bob",
                               replay=self.replay, now_ms=T0 + 1000, require_fresh=True)
        self.assertEqual(cm.exception.code, "REVOCATION_UNAVAILABLE")

    def test_audience_is_the_importing_store(self) -> None:
        c = MemoryFabric(":memory:")
        self.addCleanup(c.close)
        with self.assertRaises(pp.PassportRefused) as cm:
            pp.import_passport(c, self.doc(), self.trust, recipient_agent="carol",
                               replay=self.replay, now_ms=T0 + 1000)
        self.assertEqual(cm.exception.code, "WRONG_AUDIENCE")


class Files(Base):
    def test_trust_store_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "trust.json"
            self.trust.save(path)
            loaded = pp.TrustStore.load(path)
            self.assertEqual(loaded.keys, self.trust.keys)
            with self.assertRaises(ValueError):
                loaded.add(self.trust.keys[0])

    def test_replay_guard_persists(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "seen.db"
            g = pp.ReplayGuard(path)
            self.assertTrue(g.record("pp_1", "acme", T0, None))
            g.close()
            g = pp.ReplayGuard(path)
            self.assertTrue(g.seen("pp_1"))
            self.assertFalse(g.record("pp_1", "acme", T0, None))
            g.close()


@NEEDS_CRYPTO
class Vectors(unittest.TestCase):
    """docs/passport/test-vectors.json: fixed key, fixed envelopes, expected results."""

    def test_published_vectors(self) -> None:
        path = Path(__file__).resolve().parents[1] / "docs" / "passport" / "test-vectors.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        trust = pp.TrustStore.from_json(data["trust"])
        self.assertEqual(pp.public_key_of(bytes.fromhex(data["private_key_hex"])),
                         trust.keys[0].public_key)
        self.assertGreaterEqual(len(data["vectors"]), 8)
        for vector in data["vectors"]:
            with self.subTest(vector["name"]):
                self.assertEqual(pp.canonical(vector["passport"]).decode("utf-8"),
                                 vector["canonical"])
                v = pp.verify(vector["passport"], trust, audience=data["audience"],
                              now_ms=vector["now_ms"],
                              revocations=vector.get("revocations") or [])
                self.assertEqual(v.status, vector["expected"]["status"])
                self.assertEqual(v.reasons, vector["expected"]["reasons"])


class WithoutCrypto(unittest.TestCase):
    @unittest.skipIf(HAVE_CRYPTO, "cryptography is installed")
    def test_no_unsigned_fallback(self) -> None:
        with self.assertRaises(pp.PassportUnavailable):
            pp.Issuer("acme", "k1", FIXED_PRIVATE)
        with self.assertRaises(pp.PassportUnavailable):
            pp.verify({"format": pp.FORMAT}, pp.TrustStore(), audience="x")


class Schema(unittest.TestCase):
    def test_schema_names_every_envelope_field(self) -> None:
        root = Path(__file__).resolve().parents[1] / "docs" / "passport"
        schema = json.loads((root / "schema.json").read_text(encoding="utf-8"))
        vectors = json.loads((root / "test-vectors.json").read_text(encoding="utf-8"))
        doc = vectors["vectors"][2]["passport"]  # the one with content
        self.assertEqual(set(schema["required"]) | {"content"}, set(doc))
        self.assertEqual(set(schema["properties"]), set(doc))
        subject = schema["properties"]["subject"]
        self.assertEqual(set(subject["required"]), set(doc["subject"]))
        self.assertEqual(schema["properties"]["format"]["const"], pp.FORMAT)


@NEEDS_CRYPTO
class Interop(unittest.TestCase):
    """Two isolated instances, separate processes, files only (experiments/passport_interop)."""

    def test_two_instances(self) -> None:
        from experiments import passport_interop

        with tempfile.TemporaryDirectory() as d:
            result = passport_interop.run(Path(d))
        self.assertTrue(result["passed"], result["failed"])


if __name__ == "__main__":
    unittest.main()
