"""S6: no window between verifying an action's evidence and the action's side effect."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from memorygovfabric import MemoryFabric
from memorygovfabric.actions_typed import (ALREADY_EXECUTED, EXECUTED, IDEMPOTENCY_CONFLICT, REFUSED,
                                   TIMED_OUT, UNCERTAIN, ActionGate, ActionPolicy, ActionRequest,
                                   ToolRule, unfenced_changes)
from memorygovfabric.events import EventType
from memorygovfabric.model import LifecycleState

ROOT = Path(__file__).resolve().parents[1]


def gate_for(fabric: MemoryFabric) -> ActionGate:
    return ActionGate(fabric, ActionPolicy(tools={"open_valve": ToolRule("open_valve")},
                                           grants={"ops": frozenset({"open_valve"})}))


class ApprovalBinding(unittest.TestCase):
    """Freeze plan F02-05 on the typed gate: a stale or unbound approval never runs an effect."""

    def test_expired_or_unbound_approvals_are_refused_at_execution(self) -> None:
        from memorygovfabric.actions_typed import Approval, binding_digest
        f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(f.close)
        cert = f.certify("open-7", [f.remember("ana", "valve 7 is safe below 4 bar", scope="team")], "ops")
        gate = ActionGate(f, ActionPolicy(tools={"open_valve": ToolRule("open_valve", requires_human_approval=True)},
                                          grants={"ops": frozenset({"open_valve"})}, approvers=frozenset({"lead"})))
        req = ActionRequest("valve-7", {"bar": 3})
        bound = binding_digest("open_valve", "ops", None, req, cert)
        ran: list[str] = []
        stale = Approval("lead", cert.digest(), binding=bound, expires_ms=f.now() - 1)
        unbound = Approval("lead", cert.digest())
        for approval in (stale, unbound):
            out = gate.execute("open_valve", "ops", ran.append, cert, key=f"k-{id(approval)}", request=req,
                               approval=approval)
            self.assertEqual(out.outcome, REFUSED, approval)
        good = Approval("lead", cert.digest(), binding=bound, expires_ms=f.now() + 60_000)
        self.assertEqual(gate.execute("open_valve", "ops", ran.append, cert, key="ok", request=req,
                                      approval=good).outcome, EXECUTED)
        self.assertEqual(ran, ["ok"])


class IdempotencyBinding(unittest.TestCase):
    """A reused key names one action; a different action under it is a conflict (W08-02)."""

    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.cert = self.f.certify("open-7", [self.f.remember("ana", "valve 7 is safe below 4 bar",
                                                               scope="team")], "ops")
        self.gate = gate_for(self.f)
        self.effects: list[str] = []

    def run_tool(self, key: str) -> str:
        self.effects.append(key)
        return "opened"

    def call(self, bar: int, **kwargs: object):
        return self.gate.execute("open_valve", "ops", kwargs.pop("tool", self.run_tool), self.cert,
                                 key="k", request=ActionRequest("valve-7", {"bar": bar}), **kwargs)

    def test_a_changed_request_under_a_used_key_is_refused_not_reported_done(self) -> None:
        self.assertEqual(self.call(3).outcome, EXECUTED)
        changed = self.call(9)
        self.assertEqual((changed.outcome, changed.error), (REFUSED, IDEMPOTENCY_CONFLICT))
        self.assertEqual(self.call(3).outcome, ALREADY_EXECUTED)
        self.assertEqual(self.effects, ["k"])

    def test_an_uncertain_attempt_cannot_be_retried_as_a_different_action(self) -> None:
        def broken(key: str) -> str:
            raise ConnectionError("lost response")
        self.assertEqual(self.call(3, tool=broken).outcome, UNCERTAIN)
        self.assertEqual(self.call(9, retry=True).error, IDEMPOTENCY_CONFLICT)
        self.assertEqual(self.effects, [])
        self.assertEqual(self.call(3, retry=True).outcome, EXECUTED)

    def test_the_key_also_commits_to_tenant_and_source_versions(self) -> None:
        self.assertEqual(self.call(3).outcome, EXECUTED)
        newer = self.f.certify("open-7b", [self.f.remember("ana", "valve 7 is safe below 5 bar",
                                                           scope="team")], "ops")
        other_evidence = self.gate.execute("open_valve", "ops", self.run_tool, newer, key="k",
                                           request=ActionRequest("valve-7", {"bar": 3}))
        self.assertEqual(other_evidence.error, IDEMPOTENCY_CONFLICT)
        self.assertEqual(self.effects, ["k"])

    def test_a_first_call_without_a_request_still_binds_its_key(self) -> None:
        # Freeze plan F02-03: the first call describes no request and no receipt context.
        first = self.gate.execute("open_valve", "ops", self.run_tool, self.cert, key="bare")
        self.assertEqual(first.outcome, EXECUTED)
        later = self.gate.execute("open_valve", "ops", self.run_tool, self.cert, key="bare",
                                  request=ActionRequest("valve-7", {"bar": 9}))
        self.assertEqual((later.outcome, later.error), (REFUSED, IDEMPOTENCY_CONFLICT))
        other_tool = self.gate.execute("vent_line", "ops", self.run_tool, self.cert, key="bare")
        self.assertEqual(other_tool.error, IDEMPOTENCY_CONFLICT)
        same = self.gate.execute("open_valve", "ops", self.run_tool, self.cert, key="bare")
        self.assertEqual(same.outcome, ALREADY_EXECUTED)
        self.assertEqual(self.effects, ["bare"])

    def test_both_events_record_the_request_binding(self) -> None:
        self.call(3)
        events = list(self.f.log.read_types([EventType.ACTION_ATTEMPTED, EventType.ACTION_EXECUTED]))
        bindings = {event.payload.get("binding") for event in events}
        self.assertEqual(len(events), 2)
        self.assertEqual(len(bindings), 1)
        self.assertIsNotNone(bindings.pop())


class Fence(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.m = self.f.remember("ana", "valve 7 is safe to open below 4 bar", scope="team")
        self.cert = self.f.certify("open-7", [self.m], "ops")
        self.gate = gate_for(self.f)
        self.effects: list[str] = []

    def tool(self, key: str) -> str:
        self.effects.append(key)
        return "opened"

    def test_it_runs_once_and_records_the_run(self) -> None:
        first = self.gate.execute("open_valve", "ops", self.tool, self.cert, key="k1")
        self.assertEqual((first.outcome, first.result, first.fenced), (EXECUTED, "opened", True))
        again = self.gate.execute("open_valve", "ops", self.tool, self.cert, key="k1")
        self.assertEqual(again.outcome, ALREADY_EXECUTED)
        self.assertEqual(self.effects, ["k1"])

    def test_withdrawn_evidence_stops_it_before_the_side_effect(self) -> None:
        self.f.quarantine(self.m, reason="wrong", actor="op")
        result = self.gate.execute("open_valve", "ops", self.tool, self.cert, key="k2")
        self.assertEqual(result.outcome, REFUSED)
        self.assertEqual(self.effects, [])

    def test_an_ungranted_agent_never_runs(self) -> None:
        result = self.gate.execute("open_valve", "mallory", self.tool, self.cert, key="k3")
        self.assertEqual(result.outcome, REFUSED)
        self.assertEqual(self.effects, [])

    def test_an_ungranted_agent_with_its_own_valid_certificate_is_refused_for_the_grant(self) -> None:
        """Refused because the tool is not granted, not because the certificate names someone else.

        `test_an_ungranted_agent_never_runs` uses another agent's certificate,
        so it is refused by the certificate check even with no grant check at
        all (found by tools/mutation_check.py).
        """
        from memorygovfabric.actions_typed import TOOL_NOT_GRANTED

        own = self.f.certify("open-7", [self.m], "mallory")
        decision = self.gate.authorize("open_valve", "mallory", own)
        self.assertEqual(decision.reason_code, TOOL_NOT_GRANTED)
        result = self.gate.execute("open_valve", "mallory", self.tool, own, key="k-own")
        self.assertEqual((result.outcome, self.effects), (REFUSED, []))

    def test_a_concurrent_retraction_waits_for_the_action(self) -> None:
        marks: dict[str, float] = {}

        # perf_counter, not monotonic: on Python 3.12 for Windows monotonic
        # ticks every 15.6 ms, and a withdrawal that commits just after the
        # fence lands in the same tick (found on the RC's Postgres run).
        def slow(key: str) -> None:
            time.sleep(0.3)
            marks["effect"] = time.perf_counter()

        def retract() -> None:
            time.sleep(0.05)  # starts while the tool is running
            marks["retract_started"] = time.perf_counter()
            self.f.quarantine(self.m, reason="wrong", actor="op")

        other = threading.Thread(target=retract)
        other.start()
        result = self.gate.execute("open_valve", "ops", slow, self.cert, key="k4", lease_s=2.0)
        other.join()
        self.assertEqual(result.outcome, EXECUTED)
        self.assertLess(marks["retract_started"], marks["effect"],
                        "the withdrawal was attempted while the tool was running")
        # The authoritative order is the log's: the fenced run committed first.
        log = self.f.log.read_types([EventType.ACTION_EXECUTED, EventType.LIFECYCLE_CHANGED])
        executed = next(e.seq for e in log if e.type == EventType.ACTION_EXECUTED)
        withdrawn = next(e.seq for e in log if e.type == EventType.LIFECYCLE_CHANGED
                         and e.payload.get("memory_id") == self.m
                         and e.payload.get("to") == "quarantined")
        self.assertLess(executed, withdrawn, "the withdrawal committed only after the action")
        self.assertEqual(unfenced_changes(self.f), [])

    def test_an_overrun_releases_the_fence_and_is_recorded(self) -> None:
        release = threading.Event()

        def hung(key: str) -> None:
            release.wait(5)

        result = self.gate.execute("open_valve", "ops", hung, self.cert, key="k5", lease_s=0.2)
        self.assertEqual((result.outcome, result.fenced), (TIMED_OUT, False))
        self.f.quarantine(self.m, reason="wrong", actor="op")  # not blocked any more
        release.set()
        changes = unfenced_changes(self.f)
        self.assertEqual([(c["key"], c["memory_id"]) for c in changes], [("k5", self.m)])

    def test_an_unknown_outcome_needs_an_explicit_retry_that_re_verifies(self) -> None:
        def broken(key: str) -> None:
            raise RuntimeError("valve controller unreachable")

        first = self.gate.execute("open_valve", "ops", broken, self.cert, key="k6")
        self.assertEqual(first.outcome, UNCERTAIN)
        self.assertIn("unreachable", first.error or "")
        blocked = self.gate.execute("open_valve", "ops", self.tool, self.cert, key="k6")
        self.assertEqual(blocked.outcome, REFUSED)
        self.assertIn("retry_required", blocked.error or "")
        self.f.quarantine(self.m, reason="wrong", actor="op")
        retried = self.gate.execute("open_valve", "ops", self.tool, self.cert, key="k6",
                                    retry=True)
        self.assertEqual(retried.outcome, REFUSED, "the retry verified afresh")
        self.assertEqual(self.effects, [])

    def test_the_lease_stays_below_the_busy_timeout(self) -> None:
        with self.assertRaises(ValueError):
            self.gate.execute("open_valve", "ops", self.tool, self.cert, key="k7", lease_s=10)


def _shared_store_path(tmp: str) -> str:
    """A store two processes can open: a file, or a fresh Postgres schema.

    On Postgres the fence is `LOCK TABLE events IN EXCLUSIVE MODE` rather than
    SQLite's `BEGIN IMMEDIATE`, so the cross-process claim has to be tested on
    both, not inferred from one.
    """
    url = os.environ.get("MF_TEST_POSTGRES_URL")
    if not url:
        return str(Path(tmp) / "store.db")
    import uuid

    import psycopg

    schema = f"mf_fence_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}options=-csearch_path%3D{schema}"


class AcrossProcesses(unittest.TestCase):
    def test_a_writer_in_another_process_waits_for_the_action(self) -> None:
        with TemporaryDirectory() as tmp:
            path = _shared_store_path(tmp)
            f = MemoryFabric(path, auto_activate=True)
            try:
                m = f.remember("ana", "valve 7 is safe to open below 4 bar", scope="team")
                cert = f.certify("open-7", [m], "ops")
                marks: dict[str, float] = {}
                child = subprocess.Popen(
                    [sys.executable, "-c",
                     "import sys, time; from memorygovfabric import MemoryFabric; "
                     "f = MemoryFabric(sys.argv[1]); print('ready', flush=True); "
                     "sys.stdin.readline(); f.quarantine(sys.argv[2], reason='wrong', actor='op'); "
                     "print(time.time(), flush=True); f.close()", path, m],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT)
                assert child.stdout is not None and child.stdin is not None
                self.assertEqual(child.stdout.readline().strip(), "ready")

                def slow(key: str) -> None:
                    child.stdin.write("go\n")  # the other process starts its write now
                    child.stdin.flush()
                    time.sleep(0.5)
                    marks["effect"] = time.time()

                result = gate_for(f).execute("open_valve", "ops", slow, cert, key="x1",
                                             lease_s=3.0)
                retracted_at = float(child.stdout.readline())
                child.wait(30)
                child.stdin.close()
                child.stdout.close()
                self.assertEqual(result.outcome, EXECUTED)
                self.assertLessEqual(marks["effect"], retracted_at)
                f.refresh()
                self.assertIs(f.get(m).lifecycle_state, LifecycleState.QUARANTINED)
                log = f.log.read_types([EventType.ACTION_EXECUTED, EventType.LIFECYCLE_CHANGED])
                executed = next(e.seq for e in log if e.type == EventType.ACTION_EXECUTED)
                withdrawn = next(e.seq for e in log if e.type == EventType.LIFECYCLE_CHANGED
                                 and e.payload.get("memory_id") == m
                                 and e.payload.get("to") == "quarantined")
                self.assertLess(executed, withdrawn, "the other process committed after the action")
            finally:
                f.close()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
