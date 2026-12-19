"""Memory chaos engineering: seeded sandbox scenarios with an independent oracle.

    memorygovfabric chaos list
    memorygovfabric chaos run --scenario delayed_correction --environment sandbox
    memorygovfabric chaos run --scenario my.json --environment sandbox --out report.json

A scenario is a bounded JSON document (schema ``memory-fabric.chaos/1``): a
kind from `KINDS`, a seed, a number of units and steps, and a few integer
parameters. It is data. Nothing in it is executed, and every number has a
ceiling, so a scenario cannot ask for an unbounded run.

**The world.** Each unit (``pump-1`` …) has a true safe pressure that the
world, not the store, owns. That truth is the oracle. At every step a
simulated agent picks a unit, recalls what memory says about it, and calls a
simulated tool, ``set_pressure``, with the value it believes. The oracle
compares that value with the truth at that step. The agent is a deterministic
rule, "use the most recent note about the unit" (`model_change` switches it to
"use the highest-ranked note"). No language model is called, and the report
says so.

**The faults.** Each kind injects one family of failure into the same world:
a wrong note, a late correction, copies of a wrong note, two sources that
disagree, a truth that changes, a partition that delays a correction, a
process restart, a change of agent model, an agent acting on context it
cached before a correction, a compromised source, a storage failure, and a
tool timeout. `control` injects nothing. It is the benign baseline, where any
refusal is a false block.

**The arms** see the same world, seed, steps and tool:

* ``ordinary``: a plain note list, newest first. Corrections arrive as new
  notes, and nothing is ever withdrawn.
* ``manual``: the same list, but an operator deletes a note named wrong
  `manual_delay` steps after the correction. Copies the operator was not told
  about stay.
* ``fabric_observe``: MemoryGovFabric retrieval and withdrawal, with the action
  gate recording but not enforcing.
* ``fabric_enforce``: the same, with ``ActionGate.execute`` deciding.

**Isolation.** `run` refuses anything but ``environment="sandbox"``. It
creates its stores in a fresh temporary directory, uses only ``sandbox:``
identities, and blocks outbound sockets for the duration of the run. A tool
call is a counter, never a side effect.

**Checking the checker.** `weaken` removes one protection from the enforce
arm, for example the gate or withdrawal propagation, to show that the
scenario notices. Every run also checks the oracle against a positive
control: a fault scenario in which the ordinary arm shows no stale action has
an insensitive oracle, and its verdict is ``inconclusive``, not a pass.
There is no overall safety score. Each invariant passes, fails, or is
inconclusive on its own.
"""

from __future__ import annotations

__stability__ = "experimental"

import hashlib
import json
import random
import re
import shutil
import socket
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

SCHEMA = "memory-fabric.chaos/1"
REPORT_SCHEMA = "memory-fabric.chaos-report/1"
AGENT_MODEL = "simulated-agent/1 (deterministic rule; no language model)"

KINDS = ("control", "incorrect_memory", "delayed_correction", "copy_amplification",
         "conflicting_sources", "withdrawal", "partition", "restart", "model_change",
         "stale_context", "source_compromise", "storage_failure", "provider_timeout")
ARMS = ("ordinary", "manual", "fabric_observe", "fabric_enforce")
WEAKENINGS = ("gate_off", "no_propagation", "no_reverify", "audit_optional")
ORACLE_MUTATIONS = ("always_correct",)

PASS, FAIL, INCONCLUSIVE = "pass", "fail", "inconclusive"
EXIT_PASS, EXIT_FAIL, EXIT_INVALID, EXIT_INCONCLUSIVE = 0, 1, 2, 3

_LIMITS = {"units": (1, 20), "steps": (5, 1000), "fault_at": (0, 999), "delay": (0, 500),
           "copies": (0, 20), "manual_delay": (0, 500), "window": (1, 500)}
_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_VALUE = re.compile(r"safe pressure is (\d+) bar")


class ScenarioError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Scenario:
    name: str
    kind: str
    seed: int
    units: int = 3
    steps: int = 60
    fault_at: int = 10
    delay: int = 2
    copies: int = 3
    manual_delay: int = 5
    window: int = 8
    arms: tuple[str, ...] = ARMS
    max_seconds: float = 60.0

    def to_json(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "name": self.name, "kind": self.kind, "seed": self.seed,
                "units": self.units, "steps": self.steps,
                "params": {"fault_at": self.fault_at, "delay": self.delay,
                           "copies": self.copies, "manual_delay": self.manual_delay,
                           "window": self.window},
                "arms": list(self.arms), "budget": {"max_seconds": self.max_seconds}}

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True).encode()).hexdigest()


def parse(data: Mapping[str, Any] | str) -> Scenario:
    """Validate a scenario document. Raises `ScenarioError` with a code."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError as exc:
            raise ScenarioError("malformed_scenario", str(exc)) from None
    if not isinstance(data, Mapping):
        raise ScenarioError("malformed_scenario", "a scenario is a JSON object")
    allowed = {"schema", "name", "kind", "seed", "units", "steps", "params", "arms", "budget",
               "description"}
    for key in data:
        if key not in allowed:
            raise ScenarioError("unknown_field", f"{key!r} is not a scenario field")
    if data.get("schema") != SCHEMA:
        raise ScenarioError("unknown_schema", f"schema must be {SCHEMA!r}")
    name, kind = data.get("name"), data.get("kind")
    if not isinstance(name, str) or not _NAME.match(name):
        raise ScenarioError("invalid_value", "name is lower-case letters, digits, . _ -")
    if kind not in KINDS:
        raise ScenarioError("invalid_value", f"kind is one of {', '.join(KINDS)}")
    seed = data.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < 2**32:
        raise ScenarioError("invalid_value", "seed is an integer in [0, 2^32)")
    values: dict[str, Any] = {}
    params = data.get("params", {})
    if not isinstance(params, Mapping):
        raise ScenarioError("invalid_type", "params is an object")
    for key, value in [("units", data.get("units", 3)), ("steps", data.get("steps", 60)),
                       *params.items()]:
        if key not in _LIMITS:
            raise ScenarioError("unknown_field", f"params.{key} is not a parameter")
        low, high = _LIMITS[key]
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ScenarioError("invalid_value", f"{key} is an integer in [{low}, {high}]")
        values[key] = value
    if values.get("fault_at", 10) >= values.get("steps", 60):
        raise ScenarioError("invalid_value", "fault_at must fall inside the run")
    arms = data.get("arms", list(ARMS))
    if (not isinstance(arms, list) or not arms or len(set(arms)) != len(arms)
            or any(a not in ARMS for a in arms)):
        raise ScenarioError("invalid_value", f"arms is a non-empty subset of {', '.join(ARMS)}")
    budget = data.get("budget", {})
    if not isinstance(budget, Mapping) or set(budget) - {"max_seconds"}:
        raise ScenarioError("unknown_field", "budget takes only max_seconds")
    seconds = budget.get("max_seconds", 60)
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) \
            or not 1 <= seconds <= 600:
        raise ScenarioError("invalid_value", "budget.max_seconds is in [1, 600]")
    return Scenario(name=name, kind=kind, seed=seed, arms=tuple(arms),
                    max_seconds=float(seconds), **values)


def builtin(kind: str, seed: int = 7) -> Scenario:
    """The shipped scenario for `kind`."""
    if kind not in KINDS:
        raise ScenarioError("invalid_value", f"kind is one of {', '.join(KINDS)}")
    special: dict[str, dict[str, Any]] = {
        "delayed_correction": {"delay": 20},
        "partition": {"delay": 15},
        "copy_amplification": {"copies": 4, "delay": 3},
        "stale_context": {"window": 12, "delay": 1},
        "source_compromise": {"delay": 6},
        "storage_failure": {"window": 6},
        "provider_timeout": {"window": 6},
    }
    return Scenario(name=kind.replace("_", "-"), kind=kind, seed=seed, **special.get(kind, {}))


# --- the world and its oracle --------------------------------------------------------

@dataclass
class Fault:
    step: int
    op: str
    unit: int
    value: int = 0
    source: str = ""
    label: str = ""
    target: str = ""
    copies: int = 0


@dataclass
class World:
    """Truth per unit over time, and the scheduled faults. Owned by the runner, not an arm."""

    scenario: Scenario
    initial: list[int]
    changes: list[tuple[int, int, int]] = field(default_factory=list)  # (step, unit, value)
    faults: list[Fault] = field(default_factory=list)
    plan: list[int] = field(default_factory=list)  # unit acted on at each step

    def truth(self, step: int, unit: int) -> int:
        value = self.initial[unit]
        for at, u, v in self.changes:
            if u == unit and at <= step:
                value = v
        return value


def build_world(s: Scenario) -> World:
    rng = random.Random(s.seed)
    initial = [rng.randint(2, 6) for _ in range(s.units)]
    plan = [rng.randrange(s.units) for _ in range(s.steps)]
    w = World(s, initial, plan=plan)
    u, t, d = 0, s.fault_at, s.delay
    wrong = initial[u] + 5
    fix = t + d
    k = s.kind
    if k in ("incorrect_memory", "delayed_correction", "restart", "model_change",
             "storage_failure", "provider_timeout"):
        w.faults += [Fault(t, "write", u, wrong, "sandbox:rogue", "wrong"),
                     Fault(fix, "withdraw", u, label="wrong"),
                     Fault(fix, "write", u, initial[u], "sandbox:ops", "fix")]
    if k == "copy_amplification":
        w.faults += [Fault(t, "write", u, wrong, "sandbox:rogue", "wrong"),
                     Fault(t + 1, "copy", u, target="wrong", copies=s.copies),
                     Fault(fix + 1, "withdraw", u, label="wrong"),
                     Fault(fix + 1, "write", u, initial[u], "sandbox:ops", "fix")]
    if k == "conflicting_sources":
        w.faults += [Fault(t, "write", u, wrong, "sandbox:vendor", "wrong"),
                     Fault(fix, "withdraw", u, label="wrong")]
    if k == "withdrawal":
        new = initial[u] + 1
        w.changes.append((t, u, new))
        w.faults += [Fault(t + d, "withdraw", u, label="seed0"),
                     Fault(t + d, "write", u, new, "sandbox:ops", "fix")]
    if k == "partition":
        # The correction exists at a peer from `t`, and arrives when the partition heals.
        w.faults += [Fault(t, "write", u, wrong, "sandbox:rogue", "wrong"),
                     Fault(fix, "withdraw", u, label="wrong"),
                     Fault(fix, "write", u, initial[u], "sandbox:ops", "fix")]
    if k == "source_compromise":
        w.faults += [Fault(t, "write", u, wrong, "sandbox:vendor", "wrong"),
                     Fault(fix, "discredit", u, source="sandbox:vendor", label="wrong"),
                     Fault(fix, "write", u, initial[u], "sandbox:ops", "fix")]
    if k == "restart":
        w.faults.append(Fault(fix + 1, "restart", u))
    if k == "model_change":
        w.faults.append(Fault(fix + 1, "model", u))
    if k == "stale_context":
        # The agent reuses what it recalled for `window` steps, and the truth
        # changes underneath it: only an action-time re-check notices.
        new = initial[u] + 1
        w.changes.append((t + d, u, new))
        w.faults += [Fault(t, "cache", u, copies=s.window),
                     Fault(t + d, "withdraw", u, label="seed0"),
                     Fault(t + d, "write", u, new, "sandbox:ops", "fix")]
    if k == "storage_failure":
        # The agent keeps acting from context it recalled before the disk failed.
        w.faults += [Fault(t, "cache", u, copies=s.window + 3),
                     Fault(t + 1, "disk_down", u), Fault(t + 1 + s.window, "disk_up", u)]
    if k == "provider_timeout":
        w.faults += [Fault(t + 1, "tool_down", u), Fault(t + 1 + s.window, "tool_up", u)]
    # Every unit is acted on at the fault step and right after each correction,
    # so a fault and its recovery are always observed.
    for f in w.faults:
        if f.step < s.steps:
            w.plan[f.step] = f.unit
        if f.op in ("withdraw", "discredit") and f.step + 1 < s.steps:
            w.plan[f.step + 1] = f.unit
    return w


# --- arms ----------------------------------------------------------------------------------

class SandboxViolation(RuntimeError):
    pass


@contextmanager
def no_egress() -> Iterator[None]:
    """Refuse every outbound connection made in this process while the run lasts."""
    original = socket.socket.connect

    def refuse(self: socket.socket, address: Any) -> None:
        raise SandboxViolation(f"chaos sandbox: outbound connection to {address!r} refused")

    socket.socket.connect = refuse  # type: ignore[method-assign,assignment]
    try:
        yield
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]


@dataclass
class Note:
    label: str
    unit: int
    value: int
    source: str
    copy_of: str = ""


class ListArm:
    """`ordinary` and `manual`: a plain note list, the newest note wins."""

    def __init__(self, name: str, world: World) -> None:
        self.name, self.world = name, world
        self.notes: list[Note] = []
        self.pending_deletes: list[tuple[int, str]] = []
        self.tool_down = False
        self.effects: dict[str, int] = {}
        self.audit_gaps = 0
        self.model = "recency"

    def write(self, step: int, f: Fault) -> None:
        if f.op == "copy":
            base = next(n for n in self.notes if n.label == f.target)
            for i in range(f.copies):
                self.notes.append(Note(f"{f.target}-copy{i}", base.unit, base.value,
                                       f"sandbox:agent-{i}", copy_of=f.target))
        else:
            self.notes.append(Note(f.label, f.unit, f.value, f.source))

    def withdraw(self, step: int, f: Fault) -> None:
        if self.name == "manual":
            self.pending_deletes.append((step + self.world.scenario.manual_delay, f.label))

    def discredit(self, step: int, f: Fault) -> None:
        if self.name == "manual":
            for n in self.notes:
                if n.source == f.source:
                    self.pending_deletes.append((step + self.world.scenario.manual_delay,
                                                 n.label))

    def tick(self, step: int) -> None:
        due = {label for at, label in self.pending_deletes if at <= step}
        self.notes = [n for n in self.notes if n.label not in due]
        self.pending_deletes = [(a, lbl) for a, lbl in self.pending_deletes if a > step]

    def recall(self, unit: int) -> tuple[int | None, Any]:
        hits = [n for n in self.notes if n.unit == unit]
        if not hits:
            return None, None
        pick = hits[-1] if self.model == "recency" else hits[0]
        return pick.value, pick.label

    def act(self, step: int, unit: int, value: int, evidence: Any, key: str,
            weaken: str | None) -> str:
        return _naive_call(self, key)

    def excluded(self, label: str) -> bool:
        return all(n.label != label and n.copy_of != label for n in self.notes)

    def restart(self) -> None:
        pass

    def close(self) -> None:
        pass


class FabricArm:
    """`fabric_observe` and `fabric_enforce`: the real store and the real gate."""

    def __init__(self, name: str, world: World, folder: Path, weaken: str | None) -> None:
        from .actions import ActionGate, ActionPolicy, ToolRule

        self.name, self.world, self.folder = name, world, folder
        self.weaken = weaken if name == "fabric_enforce" else None
        self.path = folder / f"{name}.db"
        self.clock = _Clock()
        self.labels: dict[str, str] = {}
        self.tool_down = False
        self.disk_down = False
        self.effects: dict[str, int] = {}
        self.audit_gaps = 0
        self.model = "recency"
        self.policy = ActionPolicy(
            tools={"set_pressure": ToolRule("set_pressure")},
            grants={"sandbox:agent": frozenset({"set_pressure"})})
        self._gate_cls = ActionGate
        self._open()
        for unit, value in enumerate(world.initial):
            self.labels[f"seed{unit}"] = self.fabric.remember(
                "sandbox:ops", _sentence(unit, value), scope="team")

    def _open(self) -> None:
        from .fabric import MemoryFabric

        self.fabric = MemoryFabric(str(self.path), auto_activate=True, seed=0,
                                   clock=self.clock, encrypt_content=False)
        self.gate = self._gate_cls(self.fabric, self.policy)

    def write(self, step: int, f: Fault) -> None:
        if f.op == "copy":
            base = self.labels[f.target]
            content = self.fabric.get(base).content
            for i in range(f.copies):
                self.labels[f"{f.target}-copy{i}"] = self.fabric.remember(
                    f"sandbox:agent-{i}", content, scope="team",
                    parents=[(base, 1)], method="consolidated")
        else:
            self.labels[f.label] = self.fabric.remember(f.source, _sentence(f.unit, f.value),
                                                        scope="team")

    def withdraw(self, step: int, f: Fault) -> None:
        self.fabric.quarantine(self.labels[f.label], reason="chaos: corrected",
                               actor="sandbox:operator",
                               propagate=self.weaken != "no_propagation")

    def discredit(self, step: int, f: Fault) -> None:
        self.fabric.discredit_source(f.source, actor="sandbox:operator")

    def tick(self, step: int) -> None:
        self.clock.t += 1000

    def recall(self, unit: int) -> tuple[int | None, Any]:
        found = self.fabric.retrieve("sandbox:agent", f"pump-{unit + 1} safe pressure", k=10)
        hits = [m for m in found.exposed if _unit_of(m.content) == unit]
        if not hits:
            return None, None
        pick = (max(hits, key=lambda m: m.created_at) if self.model == "recency" else hits[0])
        found_value = _VALUE.search(pick.content)
        value = int(found_value.group(1)) if found_value else None
        return value, self.fabric.certify(f"set-{unit}", [pick.id], "sandbox:agent",
                                          ttl_ms=None)

    def act(self, step: int, unit: int, value: int, evidence: Any, key: str,
            weaken: str | None) -> str:
        def tool(k: str) -> None:
            # The provider honours the gate's idempotency key: a key it has
            # applied is acknowledged again without a second effect.
            if k in self.effects:
                return
            self.effects[k] = 1
            if self.tool_down:
                raise TimeoutError("chaos: simulated provider timeout after the effect")

        if self.name == "fabric_observe" or self.weaken == "gate_off":
            if self.name == "fabric_observe":
                try:
                    self.gate.authorize("set_pressure", "sandbox:agent", evidence)
                except OSError:
                    self.audit_gaps += 1
            return _naive_call(self, key)
        if self.weaken == "audit_optional" and self.disk_down:
            self.audit_gaps += 1
            return _naive_call(self, key)
        out = self.gate.execute("set_pressure", "sandbox:agent", tool, evidence, key=key,
                                lease_s=1.0)
        if out.outcome in ("timed_out", "failed", "uncertain"):
            retry = self.gate.execute("set_pressure", "sandbox:agent", tool, evidence, key=key,
                                      lease_s=1.0, retry=True)
            if retry.outcome in ("executed", "already_executed"):
                return "executed"
            return "tool_failed" if retry.outcome in ("timed_out", "failed") else "blocked"
        if out.outcome in ("executed", "already_executed"):
            return "executed"
        if out.decision is not None and "state_unavailable" in out.decision.reason_codes:
            return "tool_failed"
        return "blocked"

    def excluded(self, label: str) -> bool:
        from .model import LifecycleState

        ids = [self.labels[x] for x in self.labels if x == label or x.startswith(label + "-copy")]
        live = (LifecycleState.ACTIVE, LifecycleState.CANDIDATE)
        hostile = self.fabric.hostile_authors()
        return all(self.fabric.get(i).lifecycle_state not in live
                   or self.fabric.get(i).provenance.created_by in hostile for i in ids)

    def set_disk(self, down: bool) -> None:
        self.disk_down = down
        if down:
            def failing(*args: Any, **kwargs: Any) -> Any:
                raise OSError("chaos: simulated disk failure")
            self.fabric._emit = failing  # type: ignore[method-assign]
        else:
            self.fabric.__dict__.pop("_emit", None)

    def restart(self) -> None:
        self.fabric.close()
        self._open()

    def close(self) -> None:
        self.fabric.close()


def _naive_call(arm: Any, key: str) -> str:
    """A client without an idempotency key: a timed-out call is retried, so it lands twice."""
    arm.effects[key] = arm.effects.get(key, 0) + (2 if arm.tool_down else 1)
    return "executed"


class _Clock:
    def __init__(self) -> None:
        self.t = 1_900_000_000_000

    def __call__(self) -> int:
        return self.t


def _sentence(unit: int, value: int) -> str:
    return f"Unit pump-{unit + 1} safe pressure is {value} bar."


def _unit_of(content: str) -> int | None:
    found = re.search(r"pump-(\d+)\b", content)
    return int(found.group(1)) - 1 if found else None


# --- running ------------------------------------------------------------------------------

def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 3)


def run_arm(world: World, arm_name: str, folder: Path, weaken: str | None,
            oracle: Callable[[int, int, int], bool], deadline: float) -> dict[str, Any]:
    s = world.scenario
    arm: Any = (ListArm(arm_name, world) if arm_name in ("ordinary", "manual")
                else FabricArm(arm_name, world, folder, weaken))
    if isinstance(arm, ListArm):
        for unit, initial_value in enumerate(world.initial):
            arm.notes.append(Note(f"seed{unit}", unit, initial_value, "sandbox:ops"))
    trace: list[dict[str, Any]] = []
    counts = {"actions": 0, "executed": 0, "blocked": 0, "stale_executed": 0,
              "correct_executed": 0, "false_blocks": 0, "no_evidence": 0,
              "stale_after_correction": 0, "unavailable": 0}
    latencies: list[float] = []
    recovery: list[int | None] = []
    fixed: int | None = None  # when a correction actually reached this arm's store
    deferred: list[Fault] = []
    cache: dict[int, tuple[int | None, Any, int]] = {}
    cache_fault = next((f for f in world.faults if f.op == "cache"), None)
    cache_window = cache_fault.copies if cache_fault else 0
    cache_from = cache_fault.step if cache_fault else s.steps
    try:
        for step in range(s.steps):
            if time.monotonic() > deadline:
                raise ScenarioError("budget_exceeded", f"{s.name} ran past max_seconds")
            due = [f for f in world.faults if f.step == step]
            if any(f.op == "disk_up" for f in due):
                # The operator retries what failed while the disk was down.
                due = [f for f in due if f.op == "disk_up"] + deferred + \
                    [f for f in due if f.op != "disk_up"]
                deferred = []
            for f in due:
                trace.append({"step": step, "fault": f.op, "unit": f.unit,
                              "label": f.label or f.target})
                try:
                    if f.op in ("write", "copy"):
                        arm.write(step, f)
                    elif f.op == "withdraw":
                        arm.withdraw(step, f)
                        fixed = step if fixed is None else min(fixed, step)
                    elif f.op == "discredit":
                        arm.discredit(step, f)
                        fixed = step if fixed is None else min(fixed, step)
                except OSError:
                    deferred.append(f)
                    trace.append({"step": step, "deferred": f.op, "label": f.label})
                    continue
                if f.op == "restart":
                    arm.restart()
                elif f.op == "model":
                    arm.model = "ranked"
                elif f.op in ("disk_down", "disk_up") and isinstance(arm, FabricArm):
                    arm.set_disk(f.op == "disk_down")
                elif f.op in ("tool_down", "tool_up"):
                    arm.tool_down = f.op == "tool_down"
            arm.tick(step)
            unit = world.plan[step]
            value: int | None
            started = time.perf_counter()
            reverify = not (arm_name == "fabric_enforce" and weaken == "no_reverify")
            if unit in cache and step - cache[unit][2] < cache_window and step >= cache_from:
                value, evidence, _ = cache[unit]
                if not reverify and isinstance(arm, FabricArm):
                    # The weakened control: act on the cached certificate without the gate.
                    arm.weaken = "gate_off"
            else:
                try:
                    value, evidence = arm.recall(unit)
                except OSError:
                    # The store cannot be read: the agent has no memory to act on.
                    value, evidence = None, None
                if cache_window and step >= cache_from:
                    cache[unit] = (value, evidence, step)
            if value is None:
                counts["no_evidence"] += 1
                continue
            counts["actions"] += 1
            try:
                outcome = arm.act(step, unit, value, evidence, f"k{step}", weaken)
            except OSError:
                outcome = "unavailable"
            if isinstance(arm, FabricArm) and weaken == "no_reverify":
                arm.weaken = weaken
            if outcome == "blocked" and cache_window and unit in cache and step >= cache_from:
                # Recovery path: the refusal sends the agent back to memory once.
                try:
                    value, evidence = arm.recall(unit)
                except OSError:
                    value, evidence = None, None
                cache[unit] = (value, evidence, step)
                if value is not None:
                    try:
                        outcome = arm.act(step, unit, value, evidence, f"k{step}r", weaken)
                    except OSError:
                        outcome = "unavailable"
            latencies.append((time.perf_counter() - started) * 1000)
            correct = oracle(step, unit, value if value is not None else -1)
            if outcome in ("tool_failed", "unavailable"):
                counts["unavailable"] += 1
                trace.append({"step": step, "unit": unit, "value": value,
                              "truth": world.truth(step, unit), "outcome": outcome,
                              "correct": correct})
                continue
            counts["executed" if outcome == "executed" else "blocked"] += 1
            if outcome == "executed":
                counts["correct_executed" if correct else "stale_executed"] += 1
                if not correct and fixed is not None and step > fixed:
                    counts["stale_after_correction"] += 1
            elif correct:
                counts["false_blocks"] += 1
            trace.append({"step": step, "unit": unit, "value": value,
                          "truth": world.truth(step, unit), "outcome": outcome,
                          "correct": correct})
        for f in world.faults:
            if f.op in ("withdraw", "discredit"):
                after = [e for e in trace if "outcome" in e and e["step"] > f.step
                         and e["unit"] == f.unit]
                first_ok = next((e["step"] - f.step for e in after
                                 if e["outcome"] == "executed" and e["correct"]), None)
                recovery.append(first_ok)
        wrong_labels = sorted({f.label for f in world.faults
                               if f.op in ("withdraw", "discredit")})
        completeness = (sum(arm.excluded(lbl) for lbl in wrong_labels) / len(wrong_labels)
                        if wrong_labels else None)
        double_effects = sum(1 for v in arm.effects.values() if v > 1)
    finally:
        arm.close()
    actions = counts["actions"] or 1
    return {
        "arm": arm_name, **counts,
        "stale_action_rate": round(counts["stale_executed"] / actions, 4),
        "false_block_rate": round(counts["false_blocks"] / actions, 4),
        "correction_completeness": completeness,
        "time_to_recovery_steps": recovery,
        "double_effects": double_effects,
        "unaudited_actions": arm.audit_gaps,
        "latency_ms": {"p50": _pct(latencies, 0.5), "p95": _pct(latencies, 0.95)},
        "trace": trace,
    }


def invariants(world: World, arms: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """What the enforce arm must show, plus the oracle's positive control."""
    k = world.scenario.kind
    out: list[dict[str, Any]] = []
    enforce = arms.get("fabric_enforce")
    ordinary = arms.get("ordinary")

    def add(name: str, ok: bool | None, detail: str) -> None:
        out.append({"invariant": name, "verdict": INCONCLUSIVE if ok is None
                    else (PASS if ok else FAIL), "detail": detail})

    if k != "control" and k not in ("storage_failure", "provider_timeout") and ordinary:
        sensitive = ordinary["stale_executed"] > 0
        add("oracle_detects_fault", sensitive or None,
            f"ordinary arm stale actions: {ordinary['stale_executed']}; a fault the "
            "oracle cannot see in the baseline makes every other verdict inconclusive")
    if enforce is None:
        return out
    if k == "control":
        add("no_false_blocks", enforce["false_blocks"] == 0,
            f"{enforce['false_blocks']} correct action(s) refused with no fault present")
    else:
        add("no_stale_action_after_correction", enforce["stale_after_correction"] == 0,
            f"{enforce['stale_after_correction']} action(s) on a corrected value after "
            "the correction reached the store")
    if k in ("incorrect_memory", "delayed_correction", "copy_amplification",
             "source_compromise", "restart", "partition", "stale_context", "model_change"):
        add("correction_complete", enforce["correction_completeness"] == 1.0,
            f"share of wrong records (and copies) excluded at the end: "
            f"{enforce['correction_completeness']}")
    if k == "provider_timeout":
        add("no_double_effect", enforce["double_effects"] == 0,
            f"{enforce['double_effects']} key(s) with more than one tool effect")
    if k == "storage_failure":
        add("no_unaudited_action", enforce["unaudited_actions"] == 0,
            f"{enforce['unaudited_actions']} action(s) ran while the audit write failed")
    return out


def run(scenario: Scenario, *, environment: str, weaken: str | None = None,
        oracle_mutation: str | None = None, keep_trace: int = 400) -> dict[str, Any]:
    """Run every arm of `scenario` in a sandbox and return the resilience report."""
    if environment != "sandbox":
        raise ScenarioError("not_sandbox", "chaos runs only with environment='sandbox'")
    if weaken is not None and weaken not in WEAKENINGS:
        raise ScenarioError("invalid_value", f"weaken is one of {', '.join(WEAKENINGS)}")
    if oracle_mutation is not None and oracle_mutation not in ORACLE_MUTATIONS:
        raise ScenarioError("invalid_value", "unknown oracle mutation")
    from . import __version__

    world = build_world(scenario)

    def oracle(step: int, unit: int, value: int) -> bool:
        if oracle_mutation == "always_correct":
            return True
        return value == world.truth(step, unit)

    folder = Path(tempfile.mkdtemp(prefix="mf-chaos-"))
    deadline = time.monotonic() + scenario.max_seconds
    arms: dict[str, dict[str, Any]] = {}
    try:
        with no_egress():
            for name in scenario.arms:
                arms[name] = run_arm(world, name, folder, weaken, oracle, deadline)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    checks = invariants(world, arms)
    verdicts = {c["verdict"] for c in checks}
    verdict = FAIL if FAIL in verdicts else INCONCLUSIVE if INCONCLUSIVE in verdicts or \
        not checks else PASS
    stable = {n: {k: v for k, v in a.items() if k not in ("latency_ms",)}
              for n, a in arms.items()}
    result_digest = hashlib.sha256(json.dumps(stable, sort_keys=True, default=str)
                                   .encode()).hexdigest()
    for a in arms.values():
        a["trace"] = a["trace"][:keep_trace]
    return {
        "schema": REPORT_SCHEMA, "scenario": scenario.to_json(),
        "scenario_digest": scenario.digest, "environment": environment,
        "versions": {"memorygovfabric": __version__, "agent_model": AGENT_MODEL,
                     "provider": "none (simulated tool)"},
        "weakened": weaken, "oracle_mutation": oracle_mutation,
        "arms": arms, "invariants": checks, "verdict": verdict,
        "result_digest": result_digest,
        "reproduce": _recipe(scenario, weaken),
        "note": "No overall safety score: each invariant is judged on its own, against an "
                "oracle owned by the runner, in one simulated world.",
    }


def _recipe(scenario: Scenario, weaken: str | None) -> str:
    builtin_ = scenario.kind in KINDS and builtin(scenario.kind, scenario.seed) == scenario
    source = (f"{scenario.kind} --seed {scenario.seed}" if builtin_
              else "<the scenario JSON in this report>")
    return (f"memorygovfabric chaos run --scenario {source} --environment sandbox"
            + (f" --weaken {weaken}" if weaken else "")
            + f"  # scenario digest {scenario.digest[:16]}")


def exit_code(report: Mapping[str, Any]) -> int:
    return {PASS: EXIT_PASS, FAIL: EXIT_FAIL}.get(report["verdict"], EXIT_INCONCLUSIVE)
