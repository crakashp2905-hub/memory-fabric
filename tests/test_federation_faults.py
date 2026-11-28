"""F10-03: the federation world converges under skew, duplicates and late, reordered deliveries."""

from __future__ import annotations

import random
import types

import pytest

from benchmarks.federation_faults import FaultyTransport, run


@pytest.mark.parametrize("fault", ["skew", "duplicate", "loss", "combined"])
def test_world_converges_and_replays_are_idempotent(fault: str) -> None:
    row = run(2, "star", fault)
    assert row["converged"] and row["replays_idempotent"], row
    assert row["passes_to_converge"] <= row["window_passes"]


def test_faults_are_actually_injected() -> None:
    stats = run(3, "chain", "combined")["transport"]
    assert stats["replays"] > 0 and stats["lost"] > 0


def test_a_replay_that_changes_state_is_detected() -> None:
    """Negative control: a recipient that appends on every delivery must be caught."""
    log: list[int] = []
    store = types.SimpleNamespace(log=log)

    class Appending:
        def send(self, recipient: str, retraction: object) -> object:
            log.append(1)
            return types.SimpleNamespace(state="enforced", retraction_id="r1")

    transport = FaultyTransport(Appending(), {"s": store}, random.Random(0), duplicates=2, loss=0.0)
    transport.send("s", types.SimpleNamespace(retraction_id="r1"))
    assert transport.stats["replay_changed_log"] == 2
