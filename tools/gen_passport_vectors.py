"""Write docs/passport/test-vectors.json: fixed-key passports and their expected verdicts.

Another implementation of `mf-trust-passport/1` can check itself against this
file: each vector gives the envelope, its canonical signed bytes, the time to
verify at, any revocation lists, and the expected status and reason codes.

The private key is a published TEST key (bytes 0..31). Never trust it.

    python tools/gen_passport_vectors.py           # rewrite the file
    python tools/gen_passport_vectors.py --check   # fail if it would change
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

from memorygovfabric import MemoryFabric
from memorygovfabric import passport as pp
from memorygovfabric.identity import DEFAULT_TENANT

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "passport" / "test-vectors.json"
T0 = 1_800_000_000_000
AUDIENCE = "store-b-test-vector"
PRIVATE = bytes(range(32))


def build() -> dict[str, Any]:
    fabric = MemoryFabric(":memory:", auto_activate=True)
    try:
        nonces = iter(f"{i:032x}" for i in range(100))
        issuer = pp.Issuer("example-issuer", "k1", PRIVATE, clock=lambda: T0,
                           nonce=lambda: next(nonces))
        parent = fabric.remember("author", "Pump P-4 was inspected on 2026-11-02.",
                                 scope="team")
        memory = fabric.remember("author", "Pump P-4 runs safely below 30 bar.",
                                 scope="team", parents=[(parent, 1)])
        other_tenant = fabric.remember("author", "Another tenant's note.", scope="team",
                                       tenant_id="tn_other")
        # Times inside the subject are recorded times; pin them for reproducibility.
        def pin(doc: dict[str, Any]) -> dict[str, Any]:
            doc.pop("signature", None)
            doc["subject"]["recorded_at_ms"] = T0 - 1000
            doc["subject"]["revision"]["chain_digest"] = "0" * 64
            doc["subject"]["origin"]["store_id"] = "store-a-test-vector"
            ids = {parent: "mem_vector_parent", memory: "mem_vector_subject",
                   other_tenant: "mem_vector_other_tenant"}
            doc["subject"]["memory_id"] = ids[doc["subject"]["memory_id"]]
            for ref in doc["subject"]["derivation"]:
                ref["memory_id"] = ids[ref["memory_id"]]
            return issuer._sign(doc)

        base = pin(issuer.issue(fabric, memory, audience=AUDIENCE))
        with_content = pin(issuer.issue(fabric, memory, audience=AUDIENCE, include_content=True,
                                        content_permission="test-permission"))
        foreign = pin(issuer.issue(fabric, other_tenant, audience=AUDIENCE))
        elsewhere = pin(issuer.issue(fabric, memory, audience="some-other-store"))
        rl_empty = issuer.revocations([], sequence=1)
        rl_revoked = issuer.revocations([base["passport_id"]], sequence=2)
        rl_key = issuer.revocations([], sequence=3, revoked_keys=["k1"])
        tampered = copy.deepcopy(base)
        tampered["subject"]["version"] = 2
        unsupported = {**base, "format": "mf-trust-passport/2"}
        hmac = copy.deepcopy(base)
        hmac["issuer"]["algorithm"] = "hmac-sha256"
        mismatch = copy.deepcopy(with_content)
        mismatch["content"] = "Pump P-4 runs safely below 90 bar."
        mismatch = issuer._sign({k: v for k, v in mismatch.items() if k != "signature"})
        cases: list[tuple[str, dict[str, Any], int, list[dict[str, Any]]]] = [
            ("valid_offline_no_revocation_list", base, T0 + 1000, []),
            ("valid_with_current_revocation_list", base, T0 + 1000, [rl_empty]),
            ("valid_with_content", with_content, T0 + 1000, [rl_empty]),
            ("stale_revocation_list_is_offline", base, T0 + 2 * 3600 * 1000, [rl_empty]),
            ("tampered_subject", tampered, T0 + 1000, []),
            ("expired", base, T0 + 25 * 3600 * 1000, []),
            ("not_yet_valid", base, T0 - 10 * 60 * 1000, []),
            ("wrong_audience", elsewhere, T0 + 1000, []),
            ("passport_revoked", base, T0 + 1000, [rl_empty, rl_revoked]),
            ("issuer_key_revoked", base, T0 + 1000, [rl_key]),
            ("unsupported_version", unsupported, T0 + 1000, []),
            ("hmac_algorithm_refused", hmac, T0 + 1000, []),
            ("tenant_not_authorized", foreign, T0 + 1000, []),
            ("content_digest_mismatch", mismatch, T0 + 1000, []),
        ]
        trust = pp.TrustStore()
        trust.add(pp.TrustedKey("example-issuer", "k1", issuer.public_key,
                                tenants=frozenset({DEFAULT_TENANT})))
        vectors = []
        for name, doc, now, lists in cases:
            v = pp.verify(doc, trust, audience=AUDIENCE, now_ms=now, revocations=lists)
            vectors.append({"name": name, "now_ms": now, "passport": doc,
                            "canonical": pp.canonical(doc).decode("utf-8"),
                            "revocations": lists,
                            "expected": {"status": v.status, "reasons": v.reasons}})
        return {"format": "mf-trust-passport-vectors/1",
                "note": "TEST KEY ONLY. The private key below is public; never trust it.",
                "private_key_hex": PRIVATE.hex(), "audience": AUDIENCE,
                "trust": trust.to_json(), "vectors": vectors}
    finally:
        fabric.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the file would change")
    args = parser.parse_args(argv)
    text = json.dumps(build(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print(f"{OUT.relative_to(ROOT)} is stale; run tools/gen_passport_vectors.py")
            return 1
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(json.loads(text)['vectors'])} vectors)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
