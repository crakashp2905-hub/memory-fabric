"""H4c's reader loop against a scripted client: the one-test budget as registered."""

from __future__ import annotations

from typing import Any

from experiments.h4c_live_retest import final_answer, read
from memorygovfabric import MemoryFabric


class Scripted:
    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict[str, Any]]] = []

    def chat(self, model, messages, tools=None, **_: Any) -> dict[str, Any]:
        self.seen.append([dict(m) for m in messages])
        return {"message": self.replies.pop(0)}


def call(action: str) -> dict[str, Any]:
    return {"content": "", "tool_calls": [
        {"function": {"name": "test_action", "arguments": {"action": action}}}]}


def run(replies):
    client = Scripted(replies)
    store = MemoryFabric(seed=1)
    try:
        text, tested, _, calls = read(1, "E31", "replace_rcd", "no_memory", "m", store, client)
    finally:
        store.close()
    return text, tested, calls, client


def test_one_test_then_an_answer():
    text, tested, calls, client = run([call("reseat_contactor"),
                                       {"content": "ANSWER: replace_rcd"}])
    assert tested == "reseat_contactor" and calls == 2
    assert final_answer(text) == "replace_rcd"
    assert "did NOT clear" in client.seen[1][-1]["content"]


def test_a_second_test_written_as_text_is_refused_not_scored():
    text, tested, calls, client = run([
        call("swap_pilot_cable"),
        {"content": 'I would like to test another. {"tool": "test_action", '
                    '"arguments": {"action": "replace_rcd"}}'},
        {"content": "ANSWER: replace_rcd"}])
    assert tested == "swap_pilot_cable" and calls == 3
    assert final_answer(text) == "replace_rcd"
    assert client.seen[2][-1] == {"role": "user", "content": "No tests left. Give your answer."}


def test_an_answer_that_mentions_the_tool_is_still_an_answer():
    text, _, calls, _ = run([call("swap_pilot_cable"),
                             {"content": 'test_action said no. ANSWER: replace_rcd'}])
    assert calls == 2 and final_answer(text) == "replace_rcd"
