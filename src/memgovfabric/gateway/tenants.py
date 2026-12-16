"""One provider credential per tenant, with rotation and revocation (checklist CP14-02).

A single provider key serving every tenant means a routing bug, or anyone who
reads the gateway's configuration, reaches every tenant's records. With
`TenantProviders`, each namespace gets its own provider instance, built by a
deployment-supplied factory with that tenant's own credential. The
provider then enforces isolation too: a Qdrant JWT scoped to one collection
is refused (403) on every other collection, measured against Qdrant 1.15.1 in
`tests/test_gateway_tenants.py`.

- `rotate(namespace)` drops the cached provider, so the next call builds a
  new one from the factory (which returns the new credential).
- `revoke(namespace)` stops the gateway using the tenant's provider at once:
  every call fails with `ProviderError("invalid", applied=False)` until
  `restore`. Revocation at the provider itself is the issuer's job (short
  token lifetimes, or rotating the signing key).
- Credentials never pass through this class's own state in readable form: it
  holds provider objects, and `repr` and `info()` name namespaces only.

The factory decides where credentials come from (a secret store, an
environment variable per tenant). Minting tokens inside the gateway process
from the provider's master key would put that key back in the process, which is
what per-tenant credentials are meant to avoid. `qdrant_scoped_token` exists
for the issuing side and for tests.
"""

from __future__ import annotations

__stability__ = "experimental"

import base64
import hashlib
import hmac
import json
import threading
from typing import Callable, Iterable

from .contract import ProviderError, ProviderInfo, ProviderRecord, check_id
from .providers import Provider


class TenantProviders:
    """A `Provider` that routes each namespace to its own provider and credential."""

    NAME = "tenant-routed"

    def __init__(self, factory: Callable[[str], Provider], *, probe_namespace: str) -> None:
        self._factory = factory
        self._probe = check_id(probe_namespace, "probe_namespace")
        self._providers: dict[str, Provider] = {}
        self._revoked: set[str] = set()
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return (f"TenantProviders(namespaces={sorted(self._providers)}, "
                f"revoked={sorted(self._revoked)})")

    def provider(self, namespace: str) -> Provider:
        check_id(namespace, "namespace")
        with self._lock:
            if namespace in self._revoked:
                raise ProviderError("invalid", f"credential for {namespace} is revoked",
                                    applied=False)
            found = self._providers.get(namespace)
            if found is None:
                found = self._providers[namespace] = self._factory(namespace)
            return found

    def rotate(self, namespace: str) -> None:
        """Forget the cached provider; the next call asks the factory for a new credential."""
        with self._lock:
            self._providers.pop(check_id(namespace, "namespace"), None)

    def revoke(self, namespace: str) -> None:
        with self._lock:
            self._revoked.add(check_id(namespace, "namespace"))
            self._providers.pop(namespace, None)

    def restore(self, namespace: str) -> None:
        with self._lock:
            self._revoked.discard(check_id(namespace, "namespace"))

    @property
    def revoked(self) -> frozenset[str]:
        return frozenset(self._revoked)

    # --- Provider protocol ----------------------------------------------

    def info(self) -> ProviderInfo:
        inner = self.provider(self._probe).info()
        return ProviderInfo(inner.name, inner.version, f"per-tenant:{inner.instance}",
                            inner.capabilities, inner.qualified,
                            tuple(inner.notes) + ("one credential per tenant namespace",))

    def health(self) -> None:
        self.provider(self._probe).health()

    def ensure_namespace(self, namespace: str) -> None:
        self.provider(namespace).ensure_namespace(namespace)

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        return self.provider(namespace).put(namespace, record, expected_revision)

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        return self.provider(namespace).get(namespace, external_id)

    def delete(self, namespace: str, external_id: str) -> bool:
        return self.provider(namespace).delete(namespace, external_id)

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        return self.provider(namespace).search(namespace, text, limit)

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        return self.provider(namespace).list(namespace, cursor, size)

    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        """An out-of-band writer on that tenant's own credential, for tests and demos."""
        self.provider(namespace).put(namespace, record)


def _b64(data: bytes) -> bytes:
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def qdrant_scoped_token(signing_key: str, collections: Iterable[str], *, access: str = "rw",
                        expires_at_s: int) -> str:
    """An HS256 JWT that Qdrant (with `jwt_rbac`) accepts for these collections only.

    `signing_key` is the Qdrant server's API key. Use this on the issuing side,
    not in the gateway process. `access` is "r" or "rw". Qdrant allows some
    leeway on `exp`: a token 10 s past it was still accepted in our test, one
    an hour past it was refused.
    """
    if access not in ("r", "rw"):
        raise ValueError("access must be 'r' or 'rw'")
    claims = {"access": [{"collection": c, "access": access} for c in collections],
              "exp": int(expires_at_s)}
    if not claims["access"]:
        raise ValueError("a scoped token needs at least one collection")
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode())
    signature = _b64(hmac.new(signing_key.encode(), header + b"." + payload,
                              hashlib.sha256).digest())
    return (header + b"." + payload + b"." + signature).decode()
