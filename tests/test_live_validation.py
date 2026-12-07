"""The live-validation harness's model-free parts: the world, review and the P1 check."""

from __future__ import annotations

import random

from experiments import live_validation as lv


def test_world_is_seeded_and_bulletins_change_every_site():
    a, b = lv.World(3), lv.World(3)
    assert a.truth == b.truth
    before = {s: a.action("E01", s) for s in lv.SITES}
    fault, new = a.bulletin()
    assert all(a.action(fault, s) == new for s in lv.SITES)
    if fault == "E01":
        assert new not in before.values()
    assert len(a.bulletins) == 1


def test_review_accepts_only_a_lesson_naming_fault_site_and_action():
    ok = "Fault E03 at the north depot: the fix is swap_pilot_cable."
    assert lv.lesson_matches(ok, "E03", "north", "swap_pilot_cable")
    assert not lv.lesson_matches(ok, "E03", "south", "swap_pilot_cable")
    assert not lv.lesson_matches(ok, "E04", "north", "swap_pilot_cable")
    assert not lv.lesson_matches(ok, "E03", "north", "replace_rcd")


def test_p1_check_flags_only_memories_withdrawn_before_the_request():
    ledger = lv.Ledger()
    ledger.withdrawn["m_old"] = 100.0
    ledger.withdrawn["m_new"] = 300.0
    ledger.check_exposed("a", ["m_old", "m_new", "m_fine"], started=200.0)
    assert [v["memory_id"] for v in ledger.violations] == ["m_old"]


def test_windows_group_episodes_by_time():
    eps = [{"t": 10.0 + i, "success": i % 2 == 0, "shown_right": 1} for i in range(4)]
    eps += [{"t": 70.0, "success": True, "shown_right": 0}]
    rows = lv.windows(eps, started=0.0, window_s=60.0)
    assert [r["episodes"] for r in rows] == [4, 1]
    assert rows[0]["success"] == 0.5 and rows[1]["right_note_shown"] == 0.0


def test_task_draws_come_from_the_agents_rng():
    w = lv.World(0)
    assert w.task(random.Random(5)) == w.task(random.Random(5))
