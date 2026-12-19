"""Qdrant as a provider, over its REST API with the standard library only.

Supported operation matrix (tested end to end against a real Qdrant server,
`tests/test_gateway_qdrant.py`, versions in `QUALIFIED_VERSIONS`):

| operation | how | guarantee the gateway relies on |
|---|---|---|
| put | `PUT /collections/{c}/points?wait=true` | applied and readable when it returns (`wait=true`) |
| get | `GET /collections/{c}/points/{id}` | read of the current point |
| delete | `POST /collections/{c}/points/delete?wait=true` | applied when it returns; confirmed by a read-back |
| search | `POST /collections/{c}/points/search` | vector similarity, no lifecycle knowledge |
| list | `POST /collections/{c}/points/scroll` | paged by point id |

**Not supported, and not emulated:** compare-and-swap (Qdrant has no
conditional upsert), change feeds, native provenance, action interception. Point
ids are UUIDv5 of the external id, so two gateways writing the same memory id
write the same point. Each namespace is its own collection, which is the
isolation Qdrant offers. A version outside `QUALIFIED_VERSIONS` reports
`qualified=False`, and the gateway then refuses `enforce` mode for it.

Vectors come from `HashingEmbedder`, which is deterministic and local; a
deployment with a trained embedder passes its own.

**Transport hardening** (SECURITY.md, "Memory Security Gateway"): the URL may
not carry credentials, a query or a fragment, because the instance id built
from it is written to the gateway's audit; an API key is refused over plain
HTTP to anything but loopback; redirects are refused rather than followed, so
the key is never replayed to a host the operator did not name; and a response
larger than `MAX_RESPONSE_BYTES` is refused rather than read into memory.
`allowed_hosts`, when given, is an egress allowlist: any other host is refused
at construction.
"""

from __future__ import annotations

__stability__ = "experimental"

import json
import re
import socket
import urllib.error
import urllib.request
import urllib.parse
import uuid
from typing import Any, Collection

from ..vectors import Embedder, HashingEmbedder
from .contract import Capability, ProviderError, ProviderInfo, ProviderRecord, check_id

QUALIFIED_VERSIONS = ("1.15.",)
"""Version prefixes the gateway was tested against end to end."""

_NS = uuid.UUID("6f1d3c2e-8a4b-5c7d-9e0f-a1b2c3d4e5f6")
_COLLECTION = re.compile(r"[^A-Za-z0-9_\-]")

MAX_RESPONSE_BYTES = 32 * 1024 * 1024
"""Largest response body read from the provider; a bigger one is refused."""

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """urllib would follow a redirect and copy the `api-key` header to the new host."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any,
                         newurl: str) -> None:
        raise ProviderError("invalid", f"provider answered {code} redirect; redirects are refused",
                            applied=False)


class QdrantProvider:
    NAME = "qdrant"

    def __init__(self, url: str, *, api_key: str | None = None, timeout: float = 10.0,
                 embedder: Embedder | None = None, prefix: str = "mf_",
                 instance: str | None = None,
                 allowed_hosts: Collection[str] | None = None) -> None:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Qdrant url must be http(s)://host[:port][/path]")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Qdrant url must not carry credentials; pass api_key")
        if parts.query or parts.fragment:
            raise ValueError("Qdrant url must not carry a query or fragment")
        if allowed_hosts is not None and parts.hostname not in set(allowed_hosts):
            raise ValueError(f"host {parts.hostname!r} is not in allowed_hosts")
        if api_key and parts.scheme == "http" and parts.hostname not in _LOOPBACK:
            raise ValueError("refusing to send an api_key over plain http to a non-loopback "
                             "host; use https")
        self.url = url.rstrip("/")
        self._key = api_key
        self.timeout = timeout
        self.embedder = embedder or HashingEmbedder(256)
        self.prefix = prefix
        self._instance = check_id(instance or re.sub(r"[^A-Za-z0-9_.:\-]", "_",
                                                     parts.netloc + parts.path.rstrip("/"))[:200],
                                  "instance")
        self._version: str | None = None
        self._opener = urllib.request.build_opener(_RefuseRedirects)

    def __repr__(self) -> str:
        key_state = "key set" if self._key else "no key"
        return f"QdrantProvider({self.url!r}, {key_state})"

    # --- transport -----------------------------------------------------

    def _call(self, method: str, path: str, body: Any = None, *, mutating: bool = False) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self._key:
            request.add_header("api-key", self._key)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:  # nosec B310 - scheme checked in __init__
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            if exc.code == 404:
                raise ProviderError("not_found", detail) from None
            if exc.code == 409:
                raise ProviderError("conflict", detail) from None
            if exc.code == 429:
                after = exc.headers.get("Retry-After")
                raise ProviderError("rate_limited", detail, retry_after_ms=(
                    int(float(after) * 1000) if after and after.replace(".", "", 1).isdigit() else None)
                ) from None
            if exc.code >= 500:
                raise ProviderError("unavailable", f"{exc.code} {detail}",
                                    applied=None if mutating else False) from None
            raise ProviderError("invalid", f"{exc.code} {detail}") from None
        except (socket.timeout, TimeoutError) as exc:
            # The request may have reached the server: a lost response after a
            # write is the ambiguous case, and is reported as such.
            raise ProviderError("timeout", str(exc), applied=None if mutating else False) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise ProviderError("timeout", str(exc.reason),
                                    applied=None if mutating else False) from None
            raise ProviderError("unavailable", str(exc.reason), applied=False) from None
        except ConnectionError as exc:
            raise ProviderError("unavailable", str(exc), applied=None if mutating else False) from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("invalid", f"response larger than {MAX_RESPONSE_BYTES} bytes",
                                applied=None if mutating else False)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            # /readyz and /healthz answer in plain text.
            return {"text": raw[:200].decode("utf-8", "replace")}

    def _collection(self, namespace: str) -> str:
        check_id(namespace, "namespace")
        return self.prefix + _COLLECTION.sub("_", namespace)

    @staticmethod
    def point_id(external_id: str) -> str:
        return str(uuid.uuid5(_NS, external_id))

    def _vector(self, text: str) -> list[float]:
        vector = self.embedder.embed(text)
        if not any(vector):
            vector = [1.0] + [0.0] * (len(vector) - 1)
        return vector

    # --- contract ------------------------------------------------------

    def server_version(self) -> str:
        if self._version is None:
            body = self._call("GET", "/")
            self._version = str((body or {}).get("version", "unknown"))
        return self._version

    def info(self) -> ProviderInfo:
        version = self.server_version()
        qualified = any(version.startswith(p) for p in QUALIFIED_VERSIONS)
        caps = frozenset({Capability.READ, Capability.WRITE, Capability.UPDATE, Capability.DELETE,
                          Capability.SEARCH, Capability.LIST, Capability.EXPORT,
                          Capability.DELETE_CONFIRMATION, Capability.TENANT_ISOLATION,
                          Capability.RELIABLE_ACK})
        notes = ["no compare-and-swap: concurrent writers outside the gateway are last-writer-wins",
                 "no change feed: out-of-band changes are found only by reconcile"]
        if not qualified:
            notes.append(f"server {version} is outside the qualified versions {QUALIFIED_VERSIONS}")
        return ProviderInfo(self.NAME, version, self._instance, caps, qualified, tuple(notes))

    def health(self) -> dict[str, Any]:
        self._call("GET", "/readyz")
        return {"ok": True, "version": self.server_version()}

    def ensure_namespace(self, namespace: str) -> None:
        name = self._collection(namespace)
        exists = self._call("GET", f"/collections/{name}/exists")
        if (exists or {}).get("result", {}).get("exists"):
            return
        try:
            self._call("PUT", f"/collections/{name}",
                       {"vectors": {"size": self.embedder.dim, "distance": "Cosine"}},
                       mutating=True)
        except ProviderError as exc:
            if exc.kind not in ("conflict", "invalid") or "already exists" not in exc.detail:
                raise

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        if expected_revision is not None:
            raise ProviderError("unsupported", "Qdrant has no conditional upsert")
        payload = {"external_id": record.external_id, "text": record.text,
                   "revision": record.revision, "metadata": dict(record.metadata)}
        self._call("PUT", f"/collections/{self._collection(namespace)}/points?wait=true",
                   {"points": [{"id": self.point_id(record.external_id),
                                "vector": self._vector(record.text), "payload": payload}]},
                   mutating=True)
        return record.revision

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        try:
            body = self._call("GET", f"/collections/{self._collection(namespace)}/points/"
                                     f"{self.point_id(external_id)}")
        except ProviderError as exc:
            if exc.kind == "not_found" and "collection" not in exc.detail.lower():
                return None
            if exc.kind == "not_found" and "not found" in exc.detail.lower() and "point" in exc.detail.lower():
                return None
            raise
        return _from_payload((body or {}).get("result", {}).get("payload") or {})

    def delete(self, namespace: str, external_id: str) -> bool:
        existed = self.get(namespace, external_id) is not None
        self._call("POST", f"/collections/{self._collection(namespace)}/points/delete?wait=true",
                   {"points": [self.point_id(external_id)]}, mutating=True)
        return existed

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        body = self._call("POST", f"/collections/{self._collection(namespace)}/points/search",
                          {"vector": self._vector(text), "limit": int(limit), "with_payload": True})
        return [(_from_payload(hit.get("payload") or {}), float(hit.get("score", 0.0)))
                for hit in (body or {}).get("result", [])]

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        request: dict[str, Any] = {"limit": int(size), "with_payload": True, "with_vector": False}
        if cursor:
            request["offset"] = cursor
        body = self._call("POST", f"/collections/{self._collection(namespace)}/points/scroll",
                          request)
        result = (body or {}).get("result", {})
        nxt = result.get("next_page_offset")
        return ([_from_payload(p.get("payload") or {}) for p in result.get("points", [])],
                None if nxt is None else str(nxt))

    def drop_namespace(self, namespace: str) -> None:
        """Delete a namespace's collection. For tests and sandbox teardown."""
        try:
            self._call("DELETE", f"/collections/{self._collection(namespace)}", mutating=True)
        except ProviderError as exc:
            if exc.kind != "not_found":
                raise

    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        """An out-of-band writer: what a client that bypasses the gateway does."""
        self.put(namespace, record)


def _from_payload(payload: dict[str, Any]) -> ProviderRecord:
    return ProviderRecord(str(payload.get("external_id", "")), str(payload.get("text", "")),
                          int(payload.get("revision", 0) or 0),
                          dict(payload.get("metadata") or {}))
