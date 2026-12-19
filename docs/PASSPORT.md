# Memory trust passports

A **trust passport** (`mf-trust-passport/1`) is a signed statement one MemoryGovFabric
instance makes about one memory, for one named recipient. The recipient can check it
with the issuer's public key alone, without trusting or reaching the issuer's store.

Status: **experimental** (checklist §12, gate R7). Interoperability has been shown
between two instances of this implementation only. External interoperability is
unqualified until another implementation passes the published test vectors.

## What a passport proves, and what it does not

A passport that verifies as `valid` proves four things:

- the named issuer signed it, with a key the recipient chose to trust for that tenant and scope;
- it has not been altered since it was signed;
- it is inside its validity window and addressed to this recipient;
- it was not revoked, according to the latest revocation list the recipient was given.

It does **not** prove that the memory is true. It also grants no authority: an
imported memory arrives **quarantined**, and only the recipient's own review can
activate it. Every verification result says this in its `note`.

## Envelope

The full schema is in [passport/schema.json](passport/schema.json).

| Field | Meaning |
|---|---|
| `format` | `mf-trust-passport/1`. Any other value is `UNSUPPORTED_VERSION`. |
| `passport_id` | `pp_` followed by 32 hex characters. The replay guard keys on this. |
| `issuer` | `issuer_id`, `key_id`, `algorithm` (`ed25519` only) |
| `audience` | Store id of the one recipient this passport is for |
| `issued_at_ms`, `not_before_ms`, `expires_at_ms` | Integer milliseconds. The lifetime is at most 30 days. |
| `subject` | The statement itself (see the next table) |
| `disclosure` | Whether `content` is included, the permission it left under, and what was withheld |
| `content` | Present only under an explicit permission. Its SHA-256 must equal `subject.content_sha256`. |
| `signature` | Base64 Ed25519 signature over the canonical bytes |

`subject` carries:

- **The memory:** `memory_id`, `version`, `type`, `content_sha256`, `tenant_id`, `scope`, `security_class`.
- **`origin`:** the issuer store's id, a SHA-256 of the authoring agent's id, the provenance method, and the federation root if the memory was itself imported.
- **`revision`:** the issuer log's sequence number and chain digest at issue time.
- **Times:** `recorded_at_ms` and `valid_time` (`valid_from`, `valid_to`).
- **`derivation`:** each parent's id and version, with that version's content digest. An erased parent is marked `"status": "erased"` and carries no digest.
- **`policy_digest`:** set when the issuer passes one, for example `PolicyRegistry.effective(tenant).digest`.
- **`receipt_refs`:** up to 50 recorded decisions (context receipts, gated actions) that exposed this memory.
- **`correction_status`:** lifecycle state, latest version, `withdrawn`, `erased`.

### Canonical form

The signed bytes are the envelope without `signature`, serialised as follows:

- JSON encoded as UTF-8;
- keys sorted;
- separators `,` and `:` with no whitespace;
- non-ASCII characters left unescaped;
- no floating-point numbers and no NaN.

The issuer refuses to sign a float. A verifier that receives one reports `MALFORMED`.

## Minimum disclosure

By default a passport carries no content. The authoring agent's id appears only as a
digest, and context and structured fields are not included.

To include content, the issuer must pass both of these:

- `include_content=True`;
- `content_permission`, naming the permission under which the content may leave. The envelope records this name.

Content is never included in these cases:

- the memory is **restricted** class (refused with `RESTRICTED_CONTENT`);
- the memory is withdrawn (`WITHDRAWN`);
- the memory is erased. No passport is issued at all (`ERASED`).

## Local receipts versus passports

The store's own receipts, such as context receipts and `receipts.py`, are HMACs under
a key the store holds. Only the key holder can check them, so they never cross an
organisational boundary.

Passports are signed with Ed25519, using the reviewed `cryptography` package
(`pip install memorygovfabric[crypto]`). A passport whose `algorithm` names anything
else, including `hmac-sha256`, is refused with `ALGORITHM_NOT_ACCEPTED`. Without
`cryptography`, signing and verifying raise `PassportUnavailable`. Neither ever falls
back to an unsigned passport.

## Trust roots, rotation and revocation

The recipient keeps its trust roots in a `TrustStore`, a JSON file of format
`mf-passport-trust/1`. Each entry is one issuer key, with these fields:

- **`tenants`:** the tenants this issuer may speak for. The list is empty by default: trust is explicit. A passport for any other tenant fails with `TENANT_NOT_AUTHORIZED`, which is how the store blocks one tenant's passport being substituted for another's.
- **`scopes`:** the scopes accepted from this issuer (default `team` and `federated`).
- **`not_before_ms`, `not_after_ms`:** the key's window. A passport must be *issued* inside its key's window (`KEY_NOT_VALID_AT_ISSUE`). Rotating a key means adding the new one and closing the old one's window. Passports the old key signed inside its window stay valid until they expire.
- **`revoked_at_ms`:** a revoked key invalidates **every** passport it signed, including earlier ones, because a compromised key can backdate (`KEY_REVOKED`).

The issuer signs **revocation lists** (`mf-passport-revocations/1`). Each list has a
`sequence`, `revoked_passports` and `revoked_keys`, and the highest valid sequence
wins. A list that does not verify under a trusted, unrevoked key is ignored. It is
never trusted. Through such a list an issuer can declare one of its own keys
compromised, and recipients honour that.

**Freshness is disclosed, never assumed.**

| Revocation list supplied | Status if every other check passes | Reason |
|---|---|---|
| A current list (by default, issued within the last hour) | `valid` | — |
| An older list | `valid_offline` | `REVOCATION_STALE` |
| No list | `valid_offline` | `REVOCATION_UNAVAILABLE` |

`import_passport(..., require_fresh=True)` refuses anything but `valid`.

**Replay.** A `ReplayGuard` (a SQLite file) records each imported passport id. It
claims the id *before* writing, so two concurrent imports cannot both succeed. A
second import of the same passport is refused with `REPLAYED`. The audience binding
(`WRONG_AUDIENCE`) stops a passport issued for one recipient being replayed at another.

## Verification

`verify(doc, trust, audience=..., revocations=[...], now_ms=..., replay=...)` never
raises for a bad passport. It returns a `status` (`valid`, `valid_offline` or
`invalid`), the result of each check, reason codes, and the freshness.

The checks run in this order. The first failure decides the result.

| Check | Failure codes |
|---|---|
| format | `MALFORMED`, `TOO_LARGE` (over 256 KiB), `UNSUPPORTED_VERSION` |
| algorithm | `ALGORITHM_NOT_ACCEPTED` |
| issuer | `UNKNOWN_ISSUER`, `UNKNOWN_KEY` |
| integrity | `BAD_SIGNATURE` |
| key | `KEY_REVOKED`, `KEY_NOT_VALID_AT_ISSUE` |
| validity | `TTL_TOO_LONG`, `NOT_YET_VALID` (more than 5 minutes of clock skew), `EXPIRED` |
| audience | `WRONG_AUDIENCE` |
| authorization | `TENANT_NOT_AUTHORIZED`, `SCOPE_NOT_AUTHORIZED` |
| disclosure | `UNDECLARED_CONTENT`, `CONTENT_DIGEST_MISMATCH` |
| replay | `REPLAYED` (only when a guard is passed) |
| revocation | `PASSPORT_REVOKED` |

## Import

`import_passport(fabric, doc, trust, recipient_agent=..., replay=...)` first verifies
the passport against this store's id as the audience. It then refuses the import, and
writes nothing, in any of these cases:

| Code | Cause |
|---|---|
| (verification code) | The passport failed verification |
| `NO_CONTENT` | A reference-only passport. It verifies, but it cannot be imported. |
| `WITHDRAWN_AT_ISSUER` | The issuer recorded the memory as withdrawn |
| `TENANT_MISMATCH` | The local tenant differs from the passport's |
| `TOMBSTONED` | This store holds a durable tombstone for that origin version |
| `REPLAYED` | This passport was already imported |

Otherwise the memory is written as an `imported` candidate and immediately
quarantined. Its context records the passport id, the issuer, the origin, the
verification status and `"trust": "unverified-claim"`. It is not retrievable until an
operator activates it through the normal lifecycle.

## CLI

```
memorygovfabric passport keygen --issuer plant-a --out issuer.key          # 0600 key file
memorygovfabric passport trust-add --trust trust.json --issuer plant-a \
    --public-key <base64> --tenants tn_default
memorygovfabric --db a.db passport issue <memory-id> --key issuer.key --audience <store-id> \
    [--include-content --permission dpa-2026-07] [--ttl-hours 24] [--policy-digest ...]
memorygovfabric passport revoke [pp_...,pp_...] --key issuer.key --sequence 2 [--revoke-key k1]
memorygovfabric --db b.db passport verify passport.json --trust trust.json [--revocations rl.json]
memorygovfabric --db b.db passport import passport.json --trust trust.json [--require-fresh]
```

The CLI exits with one of these codes:

| Code | Meaning |
|---|---|
| 0 | Valid, or the command completed |
| 2 | Refused or invalid. The output is `{"refused": {"code", "message"}}` or the verification result. |
| 3 | Valid only offline: freshness is unknown |

## Test vectors and interoperability

[passport/test-vectors.json](passport/test-vectors.json) holds 14 vectors, generated
by `tools/gen_passport_vectors.py`. Each vector is a fixed-key envelope with these
fields:

- its canonical bytes;
- the time to verify at;
- the revocation lists to use;
- the expected status and reason codes.

The vectors cover valid (online and offline), stale freshness, tampering, expiry,
issue in the future, wrong audience, a revoked passport, a key revoked by the issuer,
an unsupported version, an HMAC algorithm, an unauthorized tenant and a content-digest
mismatch.

The key in that file is a **published test key**. Never trust it.
`tests/test_passport.py::Vectors` re-verifies every vector, and
`python tools/gen_passport_vectors.py --check` fails if the file would change.

`experiments/passport_interop.py` runs two isolated instances. Each has its own
directory, store and keys, every step runs in a separate process, and only files pass
between them. The example walks through these steps:

1. Instance B adds instance A's public key to its trust roots.
2. A issues a passport for B.
3. B verifies it offline (exit 3).
4. B verifies it with A's current list (exit 0).
5. B imports it, and the memory arrives quarantined.
6. B's second import of the same passport is refused as a replay.
7. A revokes the passport, and B rejects it.
8. B rejects a tampered copy.

`tests/test_passport.py::Interop` runs this example in CI.

## Limitations

- Only this implementation has verified the vectors. Until an independent implementation does, external interoperability is unqualified.
- Trust roots are a file the operator maintains. There is no key discovery, directory or certificate chain.
- Revocation is pull-based. The recipient must obtain the issuer's latest list, and until it does it sees `valid_offline`.
- The passport states the issuer's record at issue time. A later correction at the issuer reaches the recipient only through a new passport or a revocation.
