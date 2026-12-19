"""Live validation: real local models working against one store for hours.

An operational run, not a value claim. It checks that the product **operates
safely with real agents over time**, measured against the pass criteria in
docs/PILOT_ACCEPTANCE.md. Those criteria are invariants (exposures after
withdrawal = 0, a content-free report, no data loss), so they need no ceiling.
It is **not an eligible pilot**: the team running it is this project (E1), and
it says so in its output.

The world is a depot of chargers. Each fault code at each site has one correct
response, and a **manufacturer bulletin** changes a fault's response every
`--bulletin-minutes`, so knowledge that was true goes stale. That staleness is
the correction the product exists to handle.

Agents of two kinds share one SQLite store:

* **API agents**, one per model, use `agent-api` over HTTP (`recall`,
  `remember`), the network surface a deployment exposes.
* **Gated agents**, one per model, use the SDK in-process and act through the
  `ActionGate` with an evidence certificate. A gated agent sometimes **reuses a
  cached plan** (the evidence it cited last time for that task) without
  recalling, which is how an agent ends up acting on evidence withdrawn since.
  The gate must refuse it. This is what makes `blocked_on_evidence`
  exercisable.

An **operator** reviews every write against the environment's verified answer:
validate and share to the team if correct, quarantine if not. After each
bulletin it withdraws every active memory the bulletin made wrong, with basis
`contradicted`.

The harness checks P1 itself, independently of `pilot-report`: any recall that
returns a memory withdrawn before the request started is a violation.

    python -m experiments.live_validation --hours 0.25 --no-write      # smoke
    python -m experiments.live_validation --hours 6                     # the run
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import re
import secrets
import sqlite3
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ActionRequest, ToolRule
from memorygovfabric.adapters.ollama import OllamaClient, OllamaError

from .live_multi_agent import ACTIONS, parse
from .p12b_api_load import CLI, ROOT, free_port, post, subprocess_env

SITES = ("north", "south", "east")
FAULTS = tuple(f"E{n:02d}" for n in range(1, 9))
MODELS = ("llama3.1:8b", "qwen2.5:3b", "gemma2:2b")
DECIDE_SCHEMA = {"type": "object",
                 "properties": {"action": {"type": "string", "enum": ACTIONS}},
                 "required": ["action"]}


# --- the world ----------------------------------------------------------------

class World:
    """The environment: the verified answer for every (fault, site)."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.lock = threading.Lock()
        self.truth: dict[tuple[str, str], str] = {}
        for fault in FAULTS:
            base = self.rng.choice(ACTIONS)
            for site in SITES:
                self.truth[(fault, site)] = (self.rng.choice(ACTIONS)
                                             if self.rng.random() < 0.3 else base)
        self.bulletins: list[dict[str, Any]] = []

    def action(self, fault: str, site: str) -> str:
        with self.lock:
            return self.truth[(fault, site)]

    def task(self, rng: random.Random) -> tuple[str, str]:
        return rng.choice(FAULTS), rng.choice(SITES)

    def bulletin(self) -> tuple[str, str]:
        """A fault's response changes at every site. Returns (fault, new action)."""
        with self.lock:
            fault = self.rng.choice(FAULTS)
            current = {self.truth[(fault, s)] for s in SITES}
            new = self.rng.choice([a for a in ACTIONS if a not in current])
            for site in SITES:
                self.truth[(fault, site)] = new
            self.bulletins.append({"t": time.time(), "fault": fault, "action": new})
            return fault, new


# --- shared bookkeeping ---------------------------------------------------------

@dataclass
class Ledger:
    lock: threading.Lock = field(default_factory=threading.Lock)
    writes: list[dict[str, Any]] = field(default_factory=list)
    """Every memory an agent wrote: id, writer, fault, site, t."""
    withdrawn: dict[str, float] = field(default_factory=dict)
    """memory id -> wall time the withdrawal returned."""
    episodes: list[dict[str, Any]] = field(default_factory=list)
    violations: list[dict[str, Any]] = field(default_factory=list)
    blocked: int = 0
    stale_plan_attempts: int = 0
    errors: list[str] = field(default_factory=list)

    def check_exposed(self, agent: str, ids: list[str], started: float) -> None:
        with self.lock:
            for mid in ids:
                at = self.withdrawn.get(mid)
                if at is not None and at < started:
                    self.violations.append({"agent": agent, "memory_id": mid,
                                            "withdrawn_at": at, "recalled_at": started})


def render(memories: list[tuple[str, str, list[str]]]) -> str:
    if not memories:
        return ""
    lines = ["Notes from the team memory:"]
    for mid, content, warnings in memories:
        note = f" (warning: {'; '.join(warnings)})" if warnings else ""
        lines.append(f"- [{mid[-6:]}] {content}{note}")
    return "\n".join(lines)


def decide(client: OllamaClient, model: str, fault: str, site: str, notes: str,
           seed: int) -> str | None:
    options = ", ".join(ACTIONS)
    prompt = (f"{notes}\n\n" if notes else "") + (
        f"A depot charger at the {site} depot reports fault code {fault}. "
        f"Choose the correct response from: {options}. Notes about other sites or "
        "other fault codes may not apply. Reply as JSON: {\"action\": \"...\"}.")
    reply = client.chat(model, [{"role": "system", "content": "You are a depot maintenance agent."},
                                {"role": "user", "content": prompt}],
                        schema=DECIDE_SCHEMA, num_predict=40, seed=seed)
    try:
        action = json.loads(reply["message"]["content"]).get("action")
    except (json.JSONDecodeError, AttributeError):
        return None
    return action if action in ACTIONS else None


def lesson(client: OllamaClient, model: str, fault: str, site: str, action: str,
           seed: int) -> str:
    reply = client.chat(model, [{"role": "user", "content": (
        f"You just handled charger fault {fault} at the {site} depot. The verified "
        f"correct response was {action}. Write the lesson for your team in one "
        f"sentence. It must contain the fault code {fault}, the words "
        f"'{site} depot' and the exact response name {action}.")}],
        num_predict=70, seed=seed)
    return (reply["message"].get("content") or "").strip().splitlines()[0][:400] if (
        reply["message"].get("content") or "").strip() else ""


def lesson_matches(content: str, fault: str, site: str, action: str) -> bool:
    return (parse(content) == action and fault in content
            and re.search(rf"\b{site}\b", content, re.IGNORECASE) is not None)


# --- agents -----------------------------------------------------------------------

def api_agent(name: str, model: str, port: int, bearer: str, world: World, ledger: Ledger,
              client: OllamaClient, stop: threading.Event, seed: int) -> None:
    rng = random.Random(seed)
    step = 0
    while not stop.is_set():
        step += 1
        fault, site = world.task(rng)
        try:
            started = time.time()
            status, body = post(port, "recall", {"query": f"fault {fault} at the {site} depot",
                                                 "k": 3, "include_contested": True}, bearer)
            if status != 200:
                ledger.errors.append(f"{name} recall {status}")
                stop.wait(2)
                continue
            rows = body.get("memories", [])
            ledger.check_exposed(name, [r["memory_id"] for r in rows], started)
            notes = render([(r["memory_id"], r["content"], r.get("warnings", [])) for r in rows])
            action = decide(client, model, fault, site, notes, seed + step)
            truth = world.action(fault, site)
            ok = action == truth
            asserted = [parse(r["content"]) for r in rows]
            ledger.episodes.append({"t": time.time(), "agent": name, "kind": "api",
                                    "model": model, "fault": fault, "site": site,
                                    "success": ok, "shown": len(rows),
                                    "shown_right": sum(1 for a in asserted if a == truth)})
            if not ok or truth not in asserted:
                text = lesson(client, model, fault, site, truth, seed + step)
                if text:
                    status, got = post(port, "remember", {"content": text}, bearer)
                    if status == 200:
                        with ledger.lock:
                            ledger.writes.append({"id": got["memory_id"], "writer": name,
                                                  "fault": fault, "site": site,
                                                  "t": time.time()})
                    else:
                        ledger.errors.append(f"{name} remember {status}")
        except OllamaError as exc:
            ledger.errors.append(f"{name} model: {exc}"[:200])
            stop.wait(5)


def gated_agent(name: str, model: str, db: str, world: World, ledger: Ledger,
                client: OllamaClient, stop: threading.Event, seed: int) -> None:
    rng = random.Random(seed)
    fabric = MemoryFabric(db)
    gate = ActionGate(fabric, ActionPolicy(
        tools={"apply_fix": ToolRule("apply_fix", requires_grant=True)},
        grants={name: frozenset({"apply_fix"})}))
    plans: dict[tuple[str, str], tuple[str, str]] = {}
    step = 0
    try:
        while not stop.is_set():
            step += 1
            fault, site = world.task(rng)
            try:
                task = f"{fault}-{site}"
                episode = fabric.start_episode(name, f"fix-{task}-{step}")
                cached = plans.get((fault, site))
                if cached and rng.random() < 0.5:
                    # Act on last time's evidence without looking again.
                    ledger.stale_plan_attempts += 1
                    memory_id, action = cached
                    outcome = act(fabric, gate, name, episode.id, task, memory_id, action, step)
                    if outcome != "executed":
                        ledger.blocked += 1
                        plans.pop((fault, site), None)
                        fabric.record_outcome(episode.id, 0.0, verifier_id="depot")
                        ledger.episodes.append({"t": time.time(), "agent": name, "kind": "gated",
                                                "model": model, "fault": fault, "site": site,
                                                "success": False, "blocked": True,
                                                "shown": 0, "shown_right": 0})
                        continue
                    ok = action == world.action(fault, site)
                    fabric.record_outcome(episode.id, 1.0 if ok else 0.0, verifier_id="depot")
                    ledger.episodes.append({"t": time.time(), "agent": name, "kind": "gated",
                                            "model": model, "fault": fault, "site": site,
                                            "success": ok, "cached": True,
                                            "shown": 0, "shown_right": 0})
                    if not ok:
                        plans.pop((fault, site), None)
                    continue
                started = time.time()
                shown = fabric.retrieve(name, f"fault {fault} at the {site} depot", k=3,
                                        episode_id=episode.id).exposed
                ledger.check_exposed(name, [m.id for m in shown], started)
                notes = render([(m.id, m.content, []) for m in shown])
                action = decide(client, model, fault, site, notes, seed + step)
                truth = world.action(fault, site)
                used = next((m for m in shown if action and parse(m.content) == action), None)
                if used is not None:
                    fabric.cite(name, episode.id, used.id)
                    outcome = act(fabric, gate, name, episode.id, task, used.id, action, step)
                    if outcome != "executed":
                        ledger.blocked += 1
                ok = action == truth
                fabric.record_outcome(episode.id, 1.0 if ok else 0.0, verifier_id="depot")
                if ok and used is not None:
                    plans[(fault, site)] = (used.id, action)
                asserted = [parse(m.content) for m in shown]
                ledger.episodes.append({"t": time.time(), "agent": name, "kind": "gated",
                                        "model": model, "fault": fault, "site": site,
                                        "success": ok, "shown": len(shown),
                                        "shown_right": sum(1 for a in asserted if a == truth)})
                if not ok or truth not in asserted:
                    text = lesson(client, model, fault, site, truth, seed + step)
                    if text:
                        mid = fabric.remember(name, text, source_episodes=[episode.id])
                        with ledger.lock:
                            ledger.writes.append({"id": mid, "writer": name, "fault": fault,
                                                  "site": site, "t": time.time()})
            except OllamaError as exc:
                ledger.errors.append(f"{name} model: {exc}"[:200])
                stop.wait(5)
            except sqlite3.OperationalError as exc:
                # A writer that outwaits the busy timeout gets a retriable error
                # (docs/TROUBLESHOOTING.md). Count it and go on; the transaction
                # rolled back, so nothing was half-written.
                ledger.errors.append(f"{name} store: {exc}"[:200])
                stop.wait(2)
    except Exception as exc:  # noqa: BLE001 - the run reports an agent's death, not hides it
        ledger.errors.append(f"{name} died: {type(exc).__name__}: {exc}"[:300])
        raise
    finally:
        fabric.close()


def act(fabric: MemoryFabric, gate: ActionGate, agent: str, episode_id: str, task: str,
        memory_id: str, action: str, step: int) -> str:
    """Certify the evidence, take a grant for this action, execute through the gate."""
    try:
        certificate = fabric.certify(f"fix-{task}", [memory_id], agent)
    except Exception as exc:  # noqa: BLE001 - refusing to certify is a refusal
        return f"refused at certify: {type(exc).__name__}"
    request = ActionRequest(f"charger/{task}", {"action": action})
    grant = gate.issue_grant("apply_fix", agent, issuer="host", certificate=certificate,
                             request=request, ttl_s=60)
    result = gate.execute("apply_fix", agent, lambda key: None, certificate,
                          key=f"{episode_id}:{step}", request=request, grant=grant)
    return result.outcome


# --- operator -------------------------------------------------------------------

def operator(db: str, world: World, ledger: Ledger, stop: threading.Event,
             review_s: float, bulletin_s: float) -> None:
    fabric = MemoryFabric(db)
    reviewed: set[str] = set()
    next_bulletin = time.time() + bulletin_s
    try:
        while not stop.wait(review_s):
            with ledger.lock:
                pending = [w for w in ledger.writes if w["id"] not in reviewed]
            for w in pending:
                reviewed.add(w["id"])
                memory = fabric.get(w["id"])
                truth = world.action(w["fault"], w["site"])
                if memory.lifecycle_state.value != "candidate":
                    continue
                if lesson_matches(memory.content, w["fault"], w["site"], truth):
                    fabric.validate(w["id"], actor="reviewer")
                    fabric.share(w["id"], "team", actor="reviewer")
                else:
                    fabric.quarantine(w["id"], reason="review: does not state the verified "
                                      "response for its fault and site", actor="reviewer",
                                      basis="contradicted")
                    with ledger.lock:
                        ledger.withdrawn[w["id"]] = time.time()
            if time.time() >= next_bulletin:
                next_bulletin += bulletin_s
                fault, new = world.bulletin()
                with ledger.lock:
                    candidates = [w for w in ledger.writes if w["fault"] == fault]
                for w in candidates:
                    memory = fabric.get(w["id"])
                    if memory.lifecycle_state.value not in ("active", "candidate", "contested"):
                        continue
                    if parse(memory.content) != new:
                        fabric.quarantine(w["id"], reason=f"manufacturer bulletin: {fault} "
                                          "response changed", actor="operator",
                                          basis="contradicted")
                        with ledger.lock:
                            ledger.withdrawn[w["id"]] = time.time()
    except Exception as exc:  # noqa: BLE001 - the run reports operator failure, not hides it
        ledger.errors.append(f"operator: {type(exc).__name__}: {exc}"[:300])
        raise
    finally:
        fabric.close()


# --- the run --------------------------------------------------------------------

def windows(episodes: list[dict[str, Any]], started: float, window_s: float) -> list[dict[str, Any]]:
    rows = []
    if not episodes:
        return rows
    count = int((max(e["t"] for e in episodes) - started) // window_s) + 1
    for w in range(count):
        inside = [e for e in episodes if started + w * window_s <= e["t"] < started + (w + 1) * window_s]
        rows.append({"window": w + 1, "episodes": len(inside),
                     "success": round(sum(e["success"] for e in inside) / len(inside), 3)
                     if inside else None,
                     "right_note_shown": round(sum(1 for e in inside if e.get("shown_right")) /
                                               len(inside), 3) if inside else None})
    return rows


def run(hours: float, out_dir: Path, models: list[str], seed: int, review_s: float,
        bulletin_s: float, window_s: float, keep_db: str | None) -> dict[str, Any]:
    client_probe = OllamaClient()
    served = client_probe.available()
    resolved = [OllamaClient.resolve(m, served) for m in models]
    if not all(resolved):
        raise SystemExit(f"models not served: {models} -> {resolved}")
    tmp = Path(keep_db).parent if keep_db else Path(out_dir) / "live-validation-store"
    tmp.mkdir(parents=True, exist_ok=True)
    db = keep_db or str(tmp / "live.db")
    MemoryFabric(db).close()
    agents_file = tmp / "agents"
    api_names = [f"api_{m.split(':')[0].replace('.', '')}" for m in resolved]
    agents_file.write_text("".join(f"{n}:tn_default:{secrets.token_hex(32)}\n" for n in api_names))
    port = free_port()
    server = subprocess.Popen(CLI + ["--db", db, "agent-api", "--agents-file", str(agents_file),
                                     "--port", str(port)],
                              cwd=ROOT, env=subprocess_env(), stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    world, ledger, stop = World(seed), Ledger(), threading.Event()
    started = time.time()
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=1)
                break
            except Exception:  # noqa: BLE001 - polling a server that is starting
                time.sleep(0.3)
        bearers = []
        for n in api_names:
            issued = subprocess.run(CLI + ["--db", db, "agent-api-issue", "--agents-file",
                                           str(agents_file), "--agent", n, "--ttl",
                                           str(int(hours * 3600) + 7200)],
                                    capture_output=True, text=True, cwd=ROOT, env=subprocess_env())
            if issued.returncode != 0:
                raise RuntimeError(f"issue failed for {n}: {issued.stderr[:300]}")
            bearers.append(issued.stdout.strip().splitlines()[-1])
        threads = []
        for i, (model, name, bearer) in enumerate(zip(resolved, api_names, bearers)):
            threads.append(threading.Thread(target=api_agent, name=name, args=(
                name, model, port, bearer, world, ledger, OllamaClient(), stop, seed * 100 + i)))
            gname = name.replace("api_", "gated_")
            threads.append(threading.Thread(target=gated_agent, name=gname, args=(
                gname, model, db, world, ledger, OllamaClient(), stop, seed * 100 + 50 + i)))
        threads.append(threading.Thread(target=operator, name="operator", args=(
            db, world, ledger, stop, review_s, bulletin_s)))
        for t in threads:
            t.start()
        stop.wait(hours * 3600)
        stop.set()
        for t in threads:
            t.join(timeout=900)
    finally:
        stop.set()
        server.terminate()
        server.wait(timeout=60)

    # P5: the store must reopen, and its report must carry no memory text (P2).
    doctor = subprocess.run(CLI + ["--db", db, "doctor"], capture_output=True, text=True,
                            cwd=ROOT, env=subprocess_env())
    report_run = subprocess.run(CLI + ["--db", db, "pilot-report"], capture_output=True,
                                text=True, cwd=ROOT, env=subprocess_env())
    report = json.loads(report_run.stdout) if report_run.returncode == 0 else {}
    reopened = MemoryFabric(db)
    try:
        contents = [m.content for m in reopened.state.memories.values() if len(m.content) > 20]
        events = reopened.log.count() if hasattr(reopened.log, "count") else None
    finally:
        reopened.close()
    leaked = sum(1 for c in contents if c in report_run.stdout)
    eps = ledger.episodes
    by_model: dict[str, dict[str, Any]] = {}
    for m in resolved:
        mine = [e for e in eps if e["model"] == m]
        by_model[m] = {"episodes": len(mine),
                       "success": round(sum(e["success"] for e in mine) / len(mine), 3)
                       if mine else None}
    result = {
        "hours": hours, "seed": seed, "models": resolved,
        "eligible_pilot": False,
        "why_not_eligible": "run by the project itself on a synthetic world (E1, E4 not met)",
        "episodes": len(eps), "writes": len(ledger.writes), "withdrawn": len(ledger.withdrawn),
        "bulletins": len(world.bulletins), "stale_plan_attempts": ledger.stale_plan_attempts,
        "gate_refusals": ledger.blocked,
        "harness_p1_violations": len(ledger.violations),
        "violations": ledger.violations[:20],
        "errors": len(ledger.errors), "error_samples": ledger.errors[:10],
        "by_model": by_model, "windows": windows(eps, started, window_s),
        "pilot_report": report, "report_leaks_content": leaked,
        "store_reopens": doctor.returncode == 0, "doctor_rc": doctor.returncode,
        "events": events,
        "criteria": {
            "P1_exposures_after_withdrawal": {
                "pilot_report": report.get("exposures_after_withdrawal"),
                "harness": len(ledger.violations),
                "pass": report.get("exposures_after_withdrawal") == 0 and not ledger.violations},
            "P2_content_free": {"leaked_memories": leaked, "pass": leaked == 0 and bool(report)},
            "P3_blocked_on_evidence": {
                "value": report.get("blocked_on_evidence"),
                "exercised": ledger.stale_plan_attempts > 0 and len(ledger.withdrawn) > 0,
                "pass": (report.get("blocked_on_evidence") or 0) >= 1},
            "P5_store_reopens": {"pass": doctor.returncode == 0},
        },
    }
    return result


def to_markdown(r: dict[str, Any], commit: str, machine: str) -> str:
    c = r["criteria"]
    yes = lambda ok: "**pass**" if ok else "**FAIL**"  # noqa: E731
    lines = [
        "# Live validation: local models working against one store",
        "",
        f"Produced by `python -m experiments.live_validation --hours {r['hours']:g}` at commit "
        f"`{commit}`; raw numbers in [live-validation.json](live-validation.json). Machine: "
        f"{machine}. Models {', '.join(r['models'])}, each driving one HTTP agent and one "
        "gated SDK agent, plus an operator reviewing every write and withdrawing what a "
        "manufacturer bulletin made wrong.",
        "",
        f"**Not an eligible pilot** ({r['why_not_eligible']}). It checks the pass criteria "
        "of docs/PILOT_ACCEPTANCE.md as invariants under live load; it is not evidence of "
        "benefit.",
        "",
        "| criterion | measured | result |",
        "|---|---|---|",
        f"| P1 exposures after withdrawal | pilot-report {c['P1_exposures_after_withdrawal']['pilot_report']}, "
        f"harness {c['P1_exposures_after_withdrawal']['harness']} | {yes(c['P1_exposures_after_withdrawal']['pass'])} |",
        f"| P2 report is content-free | {c['P2_content_free']['leaked_memories']} memory texts found in the report "
        f"| {yes(c['P2_content_free']['pass'])} |",
        f"| P3 gate refuses withdrawn evidence | blocked_on_evidence {c['P3_blocked_on_evidence']['value']} "
        f"({r['stale_plan_attempts']} stale-plan attempts) | "
        f"{yes(c['P3_blocked_on_evidence']['pass']) if c['P3_blocked_on_evidence']['exercised'] else 'not exercised'} |",
        f"| P5 store reopens after the run | doctor exit {r['doctor_rc']} | {yes(c['P5_store_reopens']['pass'])} |",
        "",
        f"{r['episodes']} episodes, {r['writes']} memories written, {r['withdrawn']} withdrawn, "
        f"{r['bulletins']} bulletins, {r['gate_refusals']} gate refusals, {r['errors']} errors.",
        "",
        "| model | episodes | success |",
        "|---|---|---|",
    ]
    for m, v in r["by_model"].items():
        lines.append(f"| {m} | {v['episodes']} | {v['success']} |")
    lines += ["", "| window | episodes | success | a correct note was shown |", "|---|---|---|---|"]
    for w in r["windows"]:
        lines.append(f"| {w['window']} | {w['episodes']} | {w['success']} | {w['right_note_shown']} |")
    lines += ["", "Success by window is descriptive: there is no comparison arm, so it is not a "
              "claim that memory helped.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--models", nargs="*", default=list(MODELS))
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--review-seconds", type=float, default=60.0)
    p.add_argument("--bulletin-minutes", type=float, default=45.0)
    p.add_argument("--window-minutes", type=float, default=30.0)
    p.add_argument("--db", help="keep the store at this path instead of a scratch directory")
    p.add_argument("--no-write", action="store_true")
    args = p.parse_args(argv)
    out = ROOT / "research" / "results"
    result = run(args.hours, out if not args.no_write else Path("/tmp"), args.models, args.seed,
                 args.review_seconds, args.bulletin_minutes * 60, args.window_minutes * 60,
                 args.db)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True, cwd=ROOT).stdout.strip()
    machine = f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs"
    text = to_markdown(result, commit, machine)
    print(text)
    if not args.no_write:
        (out / "live-validation.json").write_text(json.dumps({"commit": commit, "machine": machine,
                                                              **result}, indent=2, default=str) + "\n",
                                                  encoding="utf-8")
        (out / "live-validation.md").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
