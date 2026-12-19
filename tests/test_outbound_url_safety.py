"""Outbound URLs are http(s) only, and the knowledge compiler refuses DTDs (DefectDojo review: B310, B314)."""

from __future__ import annotations

import io
import types
import zipfile

import pytest

from memorygovfabric import cli
from memorygovfabric.adapters.ollama import OllamaClient
from memorygovfabric_labs.adapters.systemone import SystemOneClient
from memorygovfabric.knowledge_compiler import compile_docx
from memorygovfabric.transport import Peer, TransportError, _peer_url
from memorygovfabric.urls import require_http_url

BAD = ["file:///etc/passwd", "ftp://example.com/x", "gopher://h/", "localhost:11434", "http://", ""]


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "https://peer.example.com/base", "HTTPS://H"])
def test_http_urls_pass(url: str) -> None:
    assert require_http_url(url) == url


@pytest.mark.parametrize("url", BAD)
def test_other_schemes_and_hostless_urls_are_refused(url: str) -> None:
    with pytest.raises(ValueError):
        require_http_url(url)


@pytest.mark.parametrize("url", BAD[:3])
def test_clients_refuse_non_http_hosts(url: str) -> None:
    with pytest.raises(ValueError):
        OllamaClient(host=url)
    with pytest.raises(ValueError):
        SystemOneClient(host=url)
    peer = Peer(store_id="s", endpoint=url, key=b"k" * 32)  # inbound-only peers carry placeholders
    with pytest.raises(TransportError) as caught:
        _peer_url(peer, "/federation/offer")
    assert caught.value.permanent


def test_clients_accept_http_hosts() -> None:
    assert OllamaClient(host="http://127.0.0.1:11434/").host == "http://127.0.0.1:11434"
    assert SystemOneClient(host="https://h.example/").host == "https://h.example"
    peer = Peer(store_id="s", endpoint="http://127.0.0.1:1/", key=b"k" * 32)
    assert _peer_url(peer, "/federation/offer") == "http://127.0.0.1:1/federation/offer"


def test_doctor_webhook_refuses_file_url(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    called: list[object] = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: called.append(a))
    fabric = types.SimpleNamespace(log=types.SimpleNamespace(path="x"), store_id="s")
    failure = types.SimpleNamespace(name="f", to_json=lambda: {"name": "f"})
    args = types.SimpleNamespace(webhook="file:///etc/passwd", webhook_on="fail")
    cli._doctor_alert(fabric, args, [failure], [])  # type: ignore[arg-type]
    assert not called
    assert "http or https" in capsys.readouterr().err


def _docx(xml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_knowledge_compiler_refuses_entity_declarations() -> None:
    bomb = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b"<w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>")
    with pytest.raises(ValueError, match="entity"):
        compile_docx(_docx(bomb), doc_id="d", version="1")


_ORIGINAL_IDENT = __import__("re").compile(
    r"\b(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b"
    r"|\b[A-Z]{1,4}-?\d+[A-Za-z]?\b")


def test_identifiers_match_the_original_regex_and_run_in_linear_time() -> None:
    import random
    import time

    from memorygovfabric_labs.causal_replay.semantic.support import identifiers

    rng = random.Random(7)
    for _ in range(20000):
        text = "".join(rng.choice("aB1-_ é.Z9x-") for _ in range(rng.randint(0, 16)))
        assert identifiers(text) == {m.group(0).lower() for m in _ORIGINAL_IDENT.finditer(text)}, text
    assert identifiers("pack P-7a reads TB2 and probe-3b") == {"p-7a", "tb2", "probe-3b"}
    start = time.perf_counter()
    identifiers("a-" * 20000 + "_")
    assert time.perf_counter() - start < 0.5


def test_container_image_declares_a_healthcheck() -> None:
    from pathlib import Path

    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "\nHEALTHCHECK " in dockerfile


def test_documents_extra_excludes_pypdf_versions_with_known_advisories() -> None:
    import tomllib
    from pathlib import Path

    project = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["optional-dependencies"]["documents"] == ["pypdf>=6.21.4,<7"]
