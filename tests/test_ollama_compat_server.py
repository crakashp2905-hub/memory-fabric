"""The Ollama-compatible llama.cpp server in tools/, against a fake backend.

The real backend needs GGUF weights; what is tested here is everything the
server adds on top of it: message conversion, prompted tool calls parsed back
into Ollama's shape, the registry, and the HTTP surface the repository's own
`OllamaClient` talks to.
"""

from __future__ import annotations

import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ollama_compat_server as srv  # noqa: E402

from memorygovfabric.adapters.ollama import OllamaClient, OllamaError  # noqa: E402

TOOL = {"type": "function", "function": {
    "name": "recall", "description": "search memory",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}


class FakeBackend:
    def __init__(self, reply: str = "hello") -> None:
        self.reply = reply
        self.seen: list[dict] = []

    def chat(self, messages, *, temperature, top_p, seed, max_tokens, response_format):
        self.seen.append({"messages": messages, "temperature": temperature, "seed": seed,
                          "max_tokens": max_tokens, "response_format": response_format})
        return self.reply, 11, 3

    def embed(self, texts):
        return [[float(len(t)), 1.0] for t in texts], len(texts)


def test_tools_go_into_the_system_turn_and_tool_results_become_user_turns():
    out = srv.to_backend_messages(
        [{"role": "system", "content": "be brief"},
         {"role": "user", "content": "q"},
         {"role": "assistant", "content": "",
          "tool_calls": [{"function": {"name": "recall", "arguments": {"query": "x"}}}]},
         {"role": "tool", "content": "nothing found"}],
        [TOOL])
    assert out[0]["role"] == "system" and out[0]["content"].startswith("be brief")
    assert '"name": "recall"' in out[0]["content"]
    assert out[2] == {"role": "assistant",
                      "content": '{"tool": "recall", "arguments": {"query": "x"}}'}
    assert out[3]["role"] == "user" and "nothing found" in out[3]["content"]
    assert "plain text" in out[3]["content"]


def test_merge_system_folds_into_the_first_user_turn():
    merged = srv.merge_system([{"role": "system", "content": "S"},
                               {"role": "user", "content": "U"}])
    assert merged == [{"role": "user", "content": "S\n\nU"}]


@pytest.mark.parametrize("text", [
    '{"tool": "recall", "arguments": {"query": "seals"}}',
    '<tool_call>{"name": "recall", "arguments": {"query": "seals"}}</tool_call>',
    '```json\n{"name": "recall", "parameters": {"query": "seals"}}\n```',
    'Sure. {"tool": "recall", "arguments": "{\\"query\\": \\"seals\\"}"}',
])
def test_tool_call_forms_parse_to_ollama_shape(text):
    assert srv.parse_tool_calls(text, [TOOL]) == [
        {"function": {"name": "recall", "arguments": {"query": "seals"}}}]


@pytest.mark.parametrize("text", [
    "The answer is 4.",
    '{"tool": "delete_everything", "arguments": {}}',
    '{"tool": "recall", "arguments": ',
])
def test_plain_text_unknown_tools_and_broken_json_are_not_calls(text):
    assert srv.parse_tool_calls(text, [TOOL]) == []


def test_several_calls_in_one_reply_are_all_found():
    text = ('{"tool": "recall", "arguments": {"query": "a"}} '
            '{"tool": "recall", "arguments": {"query": "b"}} ANSWER: x')
    assert [c["function"]["arguments"]["query"] for c in srv.parse_tool_calls(text, [TOOL])] \
        == ["a", "b"]


def test_a_call_wrapped_in_the_schema_shape_is_unwrapped():
    text = ('{"tool": "recall", "arguments": {"properties": {"query": "seals"}, '
            '"required": ["query"]}}')
    assert srv.parse_tool_calls(text, [TOOL]) == [
        {"function": {"name": "recall", "arguments": {"query": "seals"}}}]


def test_no_tools_offered_means_no_calls_even_if_the_text_looks_like_one():
    assert srv.parse_tool_calls('{"tool": "recall", "arguments": {}}', None) == []


def test_registry_resolves_latest_and_evicts_least_recently_used():
    made: list[str] = []

    def factory(path, emb):
        made.append(path)
        return FakeBackend()

    reg = srv.Registry({"a:1b": "/a", "b": "/b", "c": "/c"}, {}, max_loaded=2,
                       n_ctx=512, threads=1, factory=factory)
    assert reg.resolve("b:latest") == "b"
    with pytest.raises(KeyError):
        reg.resolve("missing")
    reg.get("a:1b"), reg.get("b"), reg.get("a:1b"), reg.get("c")
    assert list(reg.loaded) == ["a:1b", "c"]
    assert made == ["/a", "/b", "/c"]


@pytest.fixture()
def server():
    backends = {"chat": FakeBackend(), "tool": FakeBackend(
        '{"tool": "recall", "arguments": {"query": "seals"}}')}

    def factory(path, emb):
        return backends[path]

    reg = srv.Registry({"m:3b": "chat", "t:2b": "tool"}, {"e": "chat"}, max_loaded=4,
                       n_ctx=512, threads=1, factory=factory)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(reg))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", backends
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_the_repository_client_works_against_it_end_to_end(server):
    url, backends = server
    client = OllamaClient(url, retries=0)
    assert set(client.available()) == {"m:3b", "t:2b", "e"}

    reply = client.chat("m:3b", [{"role": "user", "content": "hi"}], seed=7, num_predict=3,
                        schema={"type": "object"})
    assert reply["message"]["content"] == "hello"
    seen = backends["chat"].seen[-1]
    assert seen["seed"] == 7 and seen["max_tokens"] == 3
    assert seen["response_format"] == {"type": "json_object", "schema": {"type": "object"}}
    record = client.calls[-1]
    assert (record.prompt_tokens, record.completion_tokens) == (11, 3)
    assert record.truncated  # 3 of 3 tokens used: reported as a cut-off reply

    reply = client.chat("t:2b", [{"role": "user", "content": "q"}], tools=[TOOL])
    assert reply["message"]["tool_calls"] == [
        {"function": {"name": "recall", "arguments": {"query": "seals"}}}]
    assert reply["message"]["content"] == ""

    assert client.embed("e", ["ab", "abcd"]) == [[2.0, 1.0], [4.0, 1.0]]


def test_unknown_model_and_bad_bodies_are_errors_not_crashes(server):
    url, _ = server
    client = OllamaClient(url, retries=0)
    with pytest.raises(OllamaError):
        client.chat("nope", [{"role": "user", "content": "hi"}])
    import urllib.error
    import urllib.request
    for data in (b"[1, 2]", b"not json"):
        req = urllib.request.Request(f"{url}/api/chat", data=data,
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=5)
        assert err.value.code == 400
