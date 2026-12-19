"""Letta archival memory as a provider, over the Letta server's REST API.

This connector talks to a self-hosted Letta server (the `letta` package up to
0.16.x, or its container image), not Letta Cloud. From PyPI 0.32 on, `letta`
is a different product (Letta Code, a terminal agent) with no memory server.

Supported operation matrix (tested end to end against a real Letta 0.16.8
server on Postgres + pgvector with real embeddings,
`tests/test_gateway_letta.py`, versions in `QUALIFIED_VERSIONS`):

| operation | how | guarantee the gateway relies on |
|---|---|---|
| put (new) | `POST /v1/agents/{a}/archival-memory` with tags | stored verbatim and embedded; readable when it returns |
| put (existing) | **emulated**: insert the new revision, then delete the old passages | not atomic: between the two calls both revisions exist |
| get | `GET /v1/agents/{a}/archival-memory/search` filtered on the id tag | lookup by the connector's tag; highest revision wins |
| delete | `DELETE /v1/agents/{a}/archival-memory/{passage}` | applied when it returns; confirmed by a read-back |
| search | `GET /v1/agents/{a}/archival-memory/search?query=` | semantic (embedding) similarity; **no scores are returned** |
| list | `GET /v1/agents/{a}/archival-memory?after=` | native cursor, oldest first |

**What differs, and is not papered over:**

* Letta has no passage update. The connector inserts the new revision first and
  deletes older ones after, so a failure in between leaves an extra *older*
  copy, never a missing one; `get` returns the highest revision and the next
  `put` or reconcile removes the rest. Two copies at the *same* revision can
  only come from a writer bypassing the gateway, and are an `invalid` error.
* Letta assigns passage ids. The gateway id, revision and metadata ride in tags
  (`mf:id:`, `mf:rev:`, `mf:meta:`).
* Search returns no similarity score; the connector reports rank-derived scores
  (1.0, 0.5, 0.33...) and says so in `info().notes`.
* In Letta 0.16.8 the delete route does not check that the passage belongs to
  the agent in the path. The connector only deletes ids it has just read from
  that namespace's own agent.
* Each namespace is its own Letta agent (`mf_<namespace>`). They share one
  server, organization and credential: isolation is by agent, as with a shared
  Qdrant key. The server's password, if set, is sent as a bearer token.
* Letta needs an embedding endpoint for every passage. The agent's embedding
  configuration is given at construction; the qualified run used a local model
  behind the OpenAI embeddings format, so no paid API is involved. The agent's
  LLM is never called: archival memory is read and written directly, not
  through agent messages.

Transport is hardened like the Qdrant connector: no credentials in the URL,
no key over plain HTTP except to loopback, redirects refused, response size
capped, optional egress allowlist.
"""

from __future__ import annotations

__stability__ = "experimental"

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Collection, Mapping

from .contract import Capability, ProviderError, ProviderInfo, ProviderRecord, check_id
from .qdrant import MAX_RESPONSE_BYTES, _RefuseRedirects

QUALIFIED_VERSIONS = ("0.16.",)
"""Letta server version prefixes the gateway was tested against end to end."""

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_NAME = re.compile(r"[^A-Za-z0-9_\-]")
_ID, _REV, _META = "mf:id:", "mf:rev:", "mf:meta:"
_SEARCH_CAP = 1000


class LettaProvider:
    NAME = "letta"

    def __init__(self, url: str, *, embedding: Mapping[str, Any], token: str | None = None,
                 timeout: float = 30.0, prefix: str = "mf_", instance: str | None = None,
                 allowed_hosts: Collection[str] | None = None) -> None:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Letta url must be http(s)://host[:port][/path]")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Letta url must not carry credentials; pass token")
        if parts.query or parts.fragment:
            raise ValueError("Letta url must not carry a query or fragment")
        if allowed_hosts is not None and parts.hostname not in set(allowed_hosts):
            raise ValueError(f"host {parts.hostname!r} is not in allowed_hosts")
        if token and parts.scheme == "http" and parts.hostname not in _LOOPBACK:
            raise ValueError("refusing to send a token over plain http to a non-loopback host; "
                             "use https")
        for key in ("embedding_endpoint_type", "embedding_endpoint", "embedding_model",
                    "embedding_dim"):
            if key not in embedding:
                raise ValueError(f"embedding config needs {key!r}")
        self.url = url.rstrip("/")
        self._token = token
        self.timeout = timeout
        self.prefix = prefix
        self.embedding = dict(embedding)
        self._instance = check_id(instance or re.sub(r"[^A-Za-z0-9_.:\-]", "_",
                                                     parts.netloc + parts.path.rstrip("/"))[:200],
                                  "instance")
        self._version: str | None = None
        self._agents: dict[str, str] = {}
        self._opener = urllib.request.build_opener(_RefuseRedirects)

    def __repr__(self) -> str:
        return f"LettaProvider({self.url!r}, {'token set' if self._token else 'no token'})"

    # --- transport -----------------------------------------------------

    def _call(self, method: str, path: str, body: Any = None, *, mutating: bool = False,
              query: Mapping[str, Any] | None = None) -> Any:
        if query:
            path += "?" + urllib.parse.urlencode(
                [(k, v) for k, v in query.items() if v is not None], doseq=True)
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self._token:
            request.add_header("Authorization", f"Bearer {self._token}")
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
                raise ProviderError("rate_limited", detail) from None
            if exc.code >= 500:
                raise ProviderError("unavailable", f"{exc.code} {detail}",
                                    applied=None if mutating else False) from None
            raise ProviderError("invalid", f"{exc.code} {detail}") from None
        except (socket.timeout, TimeoutError) as exc:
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
        return json.loads(raw) if raw else None

    def agent_name(self, namespace: str) -> str:
        check_id(namespace, "namespace")
        return self.prefix + _NAME.sub("_", namespace)

    def _agent(self, namespace: str) -> str:
        if namespace not in self._agents:
            self.ensure_namespace(namespace)
        return self._agents[namespace]

    def _copies(self, namespace: str, external_id: str) -> list[dict[str, Any]]:
        """Every passage carrying this gateway id, highest revision first."""
        check_id(external_id, "external_id")
        body = self._call("GET", f"/v1/agents/{self._agent(namespace)}/archival-memory/search",
                          query={"query": external_id, "tags": _ID + external_id,
                                 "tag_match_mode": "all", "top_k": _SEARCH_CAP})
        hits = [h for h in (body or {}).get("results", []) if _ID + external_id in h.get("tags", [])]
        return sorted(hits, key=lambda h: _tags(h.get("tags", []))[1], reverse=True)

    # --- contract ------------------------------------------------------

    def server_version(self) -> str:
        if self._version is None:
            body = self._call("GET", "/v1/health/")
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
                 "no change feed: out-of-band changes are found only by reconcile",
                 "update is emulated (insert new revision, then delete old): not atomic",
                 "search returns no similarity scores; scores are rank-derived",
                 "isolation is one agent per namespace on a shared server and credential"]
        if not qualified:
            notes.append(f"server {version} is outside the qualified versions {QUALIFIED_VERSIONS}")
        return ProviderInfo(self.NAME, version, self._instance, caps, qualified, tuple(notes))

    def health(self) -> dict[str, Any]:
        body = self._call("GET", "/v1/health/")
        return {"ok": (body or {}).get("status") == "ok", "version": self.server_version()}

    def ensure_namespace(self, namespace: str) -> None:
        if namespace in self._agents:
            return
        name = self.agent_name(namespace)
        found = self._call("GET", "/v1/agents/", query={"name": name, "limit": 2})
        matches = [a for a in (found or []) if a.get("name") == name]
        if len(matches) > 1:
            raise ProviderError("invalid", f"{len(matches)} Letta agents are named {name!r}")
        if matches:
            self._agents[namespace] = str(matches[0]["id"])
            return
        created = self._call("POST", "/v1/agents/", {
            "name": name, "include_base_tools": False, "memory_blocks": [],
            "description": "MemoryGovFabric gateway namespace (archival memory only)",
            # Required by the server; never called: the gateway reads and writes
            # archival memory directly and never sends the agent a message.
            "llm_config": {"model": "not-called", "model_endpoint_type": "openai",
                           "model_endpoint": "http://127.0.0.1:9/v1", "context_window": 8192},
            "embedding_config": self.embedding,
        }, mutating=True)
        self._agents[namespace] = str(created["id"])

    def put(self, namespace: str, record: ProviderRecord,
            expected_revision: int | None = None) -> int:
        if expected_revision is not None:
            raise ProviderError("unsupported", "Letta has no conditional write")
        agent = self._agent(namespace)
        old = self._copies(namespace, record.external_id)
        tags = [_ID + record.external_id, _REV + str(record.revision)]
        if record.metadata:
            tags.append(_META + json.dumps(dict(record.metadata), sort_keys=True,
                                           separators=(",", ":")))
        self._call("POST", f"/v1/agents/{agent}/archival-memory",
                   {"text": record.text, "tags": tags}, mutating=True)
        for passage in old:
            self._delete_passage(agent, str(passage["id"]))
        return record.revision

    def _delete_passage(self, agent: str, passage_id: str) -> bool:
        try:
            self._call("DELETE", f"/v1/agents/{agent}/archival-memory/{passage_id}", mutating=True)
        except ProviderError as exc:
            if exc.kind == "not_found":
                return False
            raise
        return True

    def get(self, namespace: str, external_id: str) -> ProviderRecord | None:
        copies = self._copies(namespace, external_id)
        if not copies:
            return None
        if len(copies) > 1 and _tags(copies[0]["tags"])[1] == _tags(copies[1]["tags"])[1]:
            raise ProviderError("invalid", f"{len(copies)} Letta passages carry {_ID}{external_id} "
                                           "at the same revision; remove the duplicate written "
                                           "outside the gateway, then reconcile")
        return _record(copies[0]["id"], copies[0].get("content", ""), copies[0]["tags"])

    def delete(self, namespace: str, external_id: str) -> bool:
        agent = self._agent(namespace)
        existed = False
        for passage in self._copies(namespace, external_id):
            existed = self._delete_passage(agent, str(passage["id"])) or existed
        return existed

    def search(self, namespace: str, text: str, limit: int) -> list[tuple[ProviderRecord, float]]:
        body = self._call("GET", f"/v1/agents/{self._agent(namespace)}/archival-memory/search",
                          query={"query": text, "top_k": int(limit)})
        hits = (body or {}).get("results", [])
        return [(_record(h["id"], h.get("content", ""), h.get("tags", [])), 1.0 / (rank + 1))
                for rank, h in enumerate(hits)]

    def list(self, namespace: str, cursor: str | None, size: int
             ) -> tuple[list[ProviderRecord], str | None]:
        body = self._call("GET", f"/v1/agents/{self._agent(namespace)}/archival-memory",
                          query={"after": cursor, "limit": int(size), "ascending": "true"})
        page = list(body or [])
        nxt = str(page[-1]["id"]) if len(page) == int(size) and page else None
        return [_record(p["id"], p.get("text", ""), p.get("tags") or []) for p in page], nxt

    def drop_namespace(self, namespace: str) -> None:
        """Delete a namespace's agent and its archival memory. For tests and sandbox teardown."""
        name = self.agent_name(namespace)
        found = self._call("GET", "/v1/agents/", query={"name": name, "limit": 10})
        for agent in found or []:
            if agent.get("name") == name:
                cursor = None
                while True:
                    page = self._call("GET", f"/v1/agents/{agent['id']}/archival-memory",
                                      query={"after": cursor, "limit": 100})
                    for passage in page or []:
                        self._delete_passage(str(agent["id"]), str(passage["id"]))
                    if not page or len(page) < 100:
                        break
                    cursor = page[-1]["id"]
                self._call("DELETE", f"/v1/agents/{agent['id']}", mutating=True)
        self._agents.pop(namespace, None)

    def write_directly(self, namespace: str, record: ProviderRecord) -> None:
        """An out-of-band writer: what a client that bypasses the gateway does."""
        self.put(namespace, record)


def _tags(tags: list[str]) -> tuple[str | None, int, dict[str, Any]]:
    external, revision, meta = None, 0, {}
    for tag in tags:
        if tag.startswith(_ID):
            external = tag[len(_ID):]
        elif tag.startswith(_REV):
            try:
                revision = int(tag[len(_REV):])
            except ValueError:
                revision = 0
        elif tag.startswith(_META):
            try:
                loaded = json.loads(tag[len(_META):])
            except ValueError:
                loaded = None
            meta = loaded if isinstance(loaded, dict) else {}
    return external, revision, meta


def _record(passage_id: Any, text: Any, tags: list[str]) -> ProviderRecord:
    """A passage as a provider record.

    A passage the gateway did not write (for example one the agent itself
    stored) has no `mf:id:` tag; it is reported under Letta's passage id with
    revision 0, so reconcile sees it instead of skipping it.
    """
    external, revision, meta = _tags(list(tags))
    if external is None:
        return ProviderRecord(str(passage_id), str(text or ""), 0, {})
    return ProviderRecord(external, str(text or ""), revision, meta)
