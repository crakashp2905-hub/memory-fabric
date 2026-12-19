"""Memory policy as code (CP07): validation, deny-overrides, lifecycle and the gate.

Acceptance (checklist §7): identical input and revision yield identical
results; an invalid policy cannot become active; no policy can bypass the
authority, tenant or action invariants the gate holds without one.
"""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from memorygovfabric import MemoryFabric, policy_code, presets
from memorygovfabric.actions import (ALLOWED, GRANT_MISMATCH, TOOL_NOT_GRANTED, ActionGate,
                                   ActionPolicy, ActionRequest, ToolRule)
from memorygovfabric.policy_code import (AMBIGUOUS_PRECEDENCE, EXPIRED, INVALID_DURATION,
                                       INVALID_TYPE, INVALID_VALUE, LOOSENING_NOT_ACKNOWLEDGED,
                                       MALFORMED, NO_ACTIVE_POLICY, NOT_APPROVED,
                                       SELF_APPROVAL, SIGNATURE_INVALID, UNDEFINED_TOOL,
                                       UNKNOWN_FIELD, UNKNOWN_SCHEMA, WEAKENS_INVARIANT,
                                       PolicyError, PolicyRegistry, merge, parse)

KEY = b"k" * 32


def bundle(name: str = "base", **over: object) -> dict[str, object]:
    out: dict[str, object] = {
        "schema": policy_code.SCHEMA, "name": name,
        "tools": {"issue_refund": {"evidence": {"min_independent_sources": 1}}},
        "agents": {"bot": ["issue_refund"]},
        "approvers": ["lead"],
    }
    out.update(over)
    return out


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000_000

    def __call__(self) -> int:
        return self.t


class Validation(unittest.TestCase):
    def refused(self, data: object) -> str:
        with self.assertRaises(PolicyError) as ctx:
            parse(data)  # type: ignore[arg-type]
        return ctx.exception.code

    def test_a_valid_bundle_parses(self) -> None:
        parsed = parse(bundle())
        self.assertEqual(parsed.tools["issue_refund"].min_independent_sources, 1)
        self.assertIsNone(parsed.tenants)

    def test_malformed_and_unknown_input_is_refused_with_a_code(self) -> None:
        cases = {
            "not json": MALFORMED,
            "[]": MALFORMED,
            json.dumps({**bundle(), "schema": "memory-fabric.policy/9"}): UNKNOWN_SCHEMA,
            json.dumps({**bundle(), "priority": 1}): UNKNOWN_FIELD,
            json.dumps(bundle(tools={"issue_refund": {"evidence": {"min_sources": 2}}})):
                UNKNOWN_FIELD,
            json.dumps(bundle(tools={"issue_refund": {"evidence": {
                "min_independent_sources": True}}})): INVALID_TYPE,
            json.dumps(bundle(tools={"issue_refund": {"evidence": {
                "min_independent_sources": "2"}}})): INVALID_TYPE,
            json.dumps(bundle(retention={"deprecated_grace": "30 days"})): INVALID_DURATION,
            json.dumps(bundle(retention={"deprecated_grace": 30})): INVALID_DURATION,
            json.dumps(bundle(expires_at="2027-01-01")): INVALID_VALUE,
            json.dumps(bundle(tools={"refund*": {}}, agents={})): INVALID_VALUE,
            json.dumps(bundle(agents={"bot": ["issue_refund", "issue_refund"]})):
                AMBIGUOUS_PRECEDENCE,
            json.dumps(bundle(agents={"bot": ["wire_money"]})): UNDEFINED_TOOL,
            '{"schema": "memory-fabric.policy/1", "name": "a", "name": "b"}':
                AMBIGUOUS_PRECEDENCE,
            '{"schema": "memory-fabric.policy/1", "name": "a", "x": NaN}': INVALID_VALUE,
        }
        for text, code in cases.items():
            with self.subTest(text=text[:70]):
                self.assertEqual(self.refused(text), code)

    def test_nothing_can_weaken_a_hard_invariant(self) -> None:
        weakening = [
            bundle(tools={"issue_refund": {"protected": False}}),
            bundle(tools={"issue_refund": {"evidence": {"min_authority": "untrusted"}}}),
            bundle(tools={"issue_refund": {"evidence": {"min_independent_sources": 0}}}),
            bundle(tools={"issue_refund": {"evidence": {"refuse_suspicious": False}}}),
            bundle(store={"withhold_hostile_sources": False}),
            bundle(retention={"protected_tags": ["rare"]}),
            bundle(retention={"quarantine_grace": "12h"}),
        ]
        for data in weakening:
            with self.subTest(data=json.dumps(data)[-90:]):
                self.assertEqual(self.refused(data), WEAKENS_INVARIANT)

    def test_an_approver_is_never_an_acting_agent(self) -> None:
        self.assertEqual(self.refused(bundle(approvers=["bot"])), SELF_APPROVAL)
        global_, scoped = parse(bundle()), parse(bundle(
            "acme", scope={"tenants": ["acme"]}, agents={"lead": ["issue_refund"]},
            approvers=["boss"]))
        with self.assertRaises(PolicyError) as ctx:
            merge([(global_, 1), (scoped, 1)], "acme")
        self.assertEqual(ctx.exception.code, SELF_APPROVAL)

    def test_the_loader_runs_no_code(self) -> None:
        tree = ast.parse(inspect.getsource(policy_code))
        imported = {alias.name.split(".")[0] for node in ast.walk(tree)
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                    for alias in node.names} | {
            (node.module or "").split(".")[0] for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)}
        called = {node.func.id for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(imported & {"pickle", "yaml", "marshal", "importlib", "shelve"})
        self.assertFalse(called & {"eval", "exec", "compile", "__import__"})
        # A string that looks like code is a string: refused as a bad value.
        self.assertEqual(self.refused(bundle(tools={"__import__('os')": {}}, agents={})),
                         INVALID_VALUE)


class DenyOverrides(unittest.TestCase):
    def setUp(self) -> None:
        self.base = parse(bundle(tools={"issue_refund": {
            "evidence": {"min_independent_sources": 1}}, "close_ticket": {}},
            agents={"bot": ["issue_refund", "close_ticket"], "helper": ["close_ticket"]},
            approvers=["lead", "boss"]))
        self.acme = parse(bundle("acme", scope={"tenants": ["acme"]}, tools={
            "issue_refund": {"evidence": {"min_independent_sources": 2, "require_fresh": True},
                             "approval": {"required": True}}},
            agents={"bot": ["issue_refund"]}, approvers=["boss"]))

    def test_the_strictest_value_wins_and_grants_intersect(self) -> None:
        eff = merge([(self.base, 1), (self.acme, 4)], "acme")
        refund = eff.tools["issue_refund"]
        self.assertEqual(refund.min_independent_sources, 2)
        self.assertTrue(refund.require_fresh and refund.requires_human_approval)
        self.assertEqual(eff.agents["bot"], ("issue_refund",))
        self.assertEqual(eff.agents["helper"], ("close_ticket",))
        self.assertEqual(eff.approvers, ("boss",))

    def test_a_tenant_bundle_cannot_loosen_a_global_one(self) -> None:
        strict = parse(bundle(tools={"issue_refund": {"evidence": {
            "min_independent_sources": 3, "min_authority": "elevated"}}}))
        loose = parse(bundle("acme", scope={"tenants": ["acme"]}))
        refund = merge([(strict, 1), (loose, 1)], "acme").tools["issue_refund"]
        self.assertEqual((refund.min_independent_sources, refund.min_authority), (3, "elevated"))

    def test_a_scoped_bundle_applies_only_to_its_tenants(self) -> None:
        self.assertEqual(merge([(self.base, 1), (self.acme, 4)], "other")
                         .tools["issue_refund"].min_independent_sources, 1)
        self.assertEqual(merge([(self.base, 1), (self.acme, 4)], None)
                         .tools["issue_refund"].min_independent_sources, 1)

    def test_identical_input_gives_identical_output_in_any_order(self) -> None:
        a = merge([(self.base, 1), (self.acme, 4)], "acme")
        b = merge([(self.acme, 4), (self.base, 1)], "acme")
        self.assertEqual(a.to_json(), b.to_json())
        self.assertEqual(a.policy_id, b.policy_id)
        self.assertEqual(policy_code.compile_action_policy(a),
                         policy_code.compile_action_policy(b))
        self.assertNotEqual(a.policy_id, merge([(self.base, 1), (self.acme, 5)], "acme").policy_id)

    def test_explain_names_the_deciding_bundle(self) -> None:
        rows = {r["setting"]: r for r in policy_code.explain(
            merge([(self.base, 1), (self.acme, 4)], "acme"), "issue_refund")}
        self.assertEqual(rows["tools.issue_refund.evidence.min_independent_sources"]
                         ["decided_by"], ["acme"])
        self.assertEqual(rows["tools.issue_refund.evidence.min_authority"]["decided_by"],
                         ["acme", "base"])
        self.assertEqual(rows["tools.issue_refund.approval.required"]["value"], True)

    def test_diff_says_which_way_each_change_goes(self) -> None:
        old = merge([(self.base, 1)], "acme")
        new = merge([(self.base, 1), (self.acme, 4)], "acme")
        rows = {r["setting"]: r["direction"] for r in policy_code.diff(old, new)}
        self.assertEqual(rows["tools.issue_refund.evidence.min_independent_sources"], "tightens")
        self.assertEqual(rows["agents.bot"], "tightens")
        self.assertEqual(rows["approvers"], "tightens")
        self.assertFalse(policy_code.loosens(policy_code.diff(old, new)))
        self.assertTrue(policy_code.loosens(policy_code.diff(new, old)))


class Equivalence(unittest.TestCase):
    """The templates compile to exactly what the hard-coded presets build."""

    def test_each_preset_template_compiles_to_the_preset(self) -> None:
        for mode in presets.MODES:
            with self.subTest(mode=mode):
                eff = merge([(parse(policy_code.template(mode, agents={"bot": ["issue_refund"]})),
                              1)])
                compiled = policy_code.compile_action_policy(eff).tools["issue_refund"]
                self.assertEqual(compiled, presets.tool_rule(mode, "issue_refund"))
                settings = policy_code.compile_store_settings(eff)
                expected = {k: v for k, v in presets.store_settings(mode).items()
                            if k != "claim_checker"}
                for key, value in expected.items():
                    self.assertEqual(settings[key], value, key)

    def test_a_hand_built_policy_migrates_without_change(self) -> None:
        original = ActionPolicy(
            tools={"spin": ToolRule("spin", min_independent_sources=2, requires_grant=True,
                                    required_checks=("authorized_for_caller", "policy_current",
                                                     "evidence_current",
                                                     "dependencies_current")),
                   "stop": ToolRule("stop", requires_human_approval=True,
                                    min_authority="elevated")},
            grants={"ops": frozenset({"spin", "stop"})}, approvers=frozenset({"lead"}))
        migrated = policy_code.compile_action_policy(merge(
            [(parse(policy_code.from_action_policy(original, "migrated")), 1)]))
        self.assertEqual(dict(migrated.tools), dict(original.tools))
        self.assertEqual(dict(migrated.grants), dict(original.grants))
        self.assertEqual(migrated.approvers, original.approvers)

    def test_a_policy_a_bundle_may_not_express_does_not_migrate(self) -> None:
        loose = ActionPolicy(tools={"t": ToolRule("t", min_authority="untrusted")},
                             grants={"a": frozenset({"t"})})
        with self.assertRaises(PolicyError) as ctx:
            policy_code.from_action_policy(loose, "x")
        self.assertEqual(ctx.exception.code, WEAKENS_INVARIANT)


class Lifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "policies.db"
        self.clock = Clock()
        self.reg = PolicyRegistry(self.path, signing_key=KEY, approvers={"lead", "boss"},
                                  clock=self.clock)
        self.addCleanup(self.reg.close)

    def code(self, fn, *args, **kwargs) -> str:  # type: ignore[no-untyped-def]
        with self.assertRaises(PolicyError) as ctx:
            fn(*args, **kwargs)
        return ctx.exception.code

    def test_a_proposal_is_not_active_until_someone_else_approves_it(self) -> None:
        rev = self.reg.propose(bundle(approvers=["boss"]), proposer="lead")
        self.assertEqual(self.code(self.reg.effective), NO_ACTIVE_POLICY)
        self.assertEqual(self.code(self.reg.approve, "base", rev.revision, "lead"), SELF_APPROVAL)
        self.assertEqual(self.code(self.reg.approve, "base", rev.revision, "mallory"),
                         NOT_APPROVED)
        active = self.reg.approve("base", rev.revision, "boss", acknowledge_loosening=True)
        self.assertEqual(active.status, "active")
        self.assertIn("base@1", self.reg.action_policy().policy_id)

    def test_an_invalid_policy_can_never_be_stored(self) -> None:
        self.assertEqual(self.code(self.reg.propose, bundle(approvers=["bot"]), "lead"),
                         SELF_APPROVAL)
        self.assertEqual(self.reg.history(), [])

    def test_a_loosening_needs_an_explicit_acknowledgement(self) -> None:
        strict = bundle(tools={"issue_refund": {"evidence": {"min_independent_sources": 2}}})
        self.reg.approve("base", self.reg.propose(strict, "lead").revision, "boss",
                         acknowledge_loosening=True)
        loose = self.reg.propose(bundle(), "lead")
        self.assertEqual(self.code(self.reg.approve, "base", loose.revision, "boss"),
                         LOOSENING_NOT_ACKNOWLEDGED)
        tighter = self.reg.propose(bundle(tools={"issue_refund": {"evidence": {
            "min_independent_sources": 3}}}), "lead")
        self.reg.approve("base", tighter.revision, "boss")  # tightening needs no flag
        self.assertEqual([r.status for r in self.reg.history("base")],
                         ["superseded", "proposed", "active"])

    def test_rollback_is_a_new_approved_revision(self) -> None:
        one = self.reg.propose(bundle(), "lead")
        self.reg.approve("base", one.revision, "boss", acknowledge_loosening=True)
        two = self.reg.propose(bundle(tools={"issue_refund": {"evidence": {
            "min_independent_sources": 2}}}), "lead")
        self.reg.approve("base", two.revision, "boss")
        back = self.reg.rollback("base", 1, proposer="lead")
        self.assertEqual((back.revision, back.status, back.digest), (3, "proposed", one.digest))
        self.assertIn("base@2", self.reg.action_policy().policy_id)
        self.reg.approve("base", 3, "boss", acknowledge_loosening=True)
        policy = self.reg.action_policy()
        self.assertIn("base@3", policy.policy_id)
        self.assertEqual(policy.tools["issue_refund"].min_independent_sources, 1)

    def test_an_expired_policy_fails_closed(self) -> None:
        rev = self.reg.propose(bundle(expires_at="2027-01-16T00:00:00Z"), "lead")
        self.reg.approve("base", rev.revision, "boss", acknowledge_loosening=True)
        self.reg.action_policy()
        self.clock.t = 1_900_000_000_000
        self.assertEqual(self.code(self.reg.action_policy), EXPIRED)

    def test_a_tampered_or_foreign_revision_fails_closed(self) -> None:
        rev = self.reg.propose(bundle(), "lead")
        self.reg.approve("base", rev.revision, "boss", acknowledge_loosening=True)
        with PolicyRegistry(self.path, signing_key=b"x" * 32, approvers={"boss"}) as other:
            self.assertEqual(self.code(other.action_policy), SIGNATURE_INVALID)
        doctored = json.dumps(bundle(tools={"issue_refund": {"evidence": {}}},
                                     agents={"bot": ["issue_refund"], "eve": ["issue_refund"]}),
                              sort_keys=True, separators=(",", ":"))
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE revisions SET bundle = ?", (doctored,))
        self.assertEqual(self.code(self.reg.action_policy), SIGNATURE_INVALID)

    def test_the_same_revision_compiles_identically_after_reopening(self) -> None:
        rev = self.reg.propose(bundle(), "lead")
        self.reg.approve("base", rev.revision, "boss", acknowledge_loosening=True)
        first = self.reg.action_policy()
        with PolicyRegistry(self.path, signing_key=KEY, approvers={"boss"}) as again:
            self.assertEqual(again.action_policy(), first)


class WithTheGate(unittest.TestCase):
    def setUp(self) -> None:
        self.f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(self.f.close)
        self.m = self.f.remember("ana", "Refunds up to 50 EUR need no review.", scope="team")
        self.cert = self.f.certify("refund-50", [self.m], "bot")
        self.v1 = policy_code.compile_action_policy(merge([(parse(bundle(tools={
            "issue_refund": {"grant": {"required": True}}})), 1)]))
        self.req = ActionRequest("order-9", {"eur": 40})

    def test_decisions_carry_the_policy_id(self) -> None:
        gate = ActionGate(self.f, self.v1)
        self.assertEqual(gate.authorize("issue_refund", "bot", self.cert, request=self.req,
                                        grant=gate.issue_grant(
                                            "issue_refund", "bot", "host",
                                            certificate=self.cert, request=self.req)
                                        ).reason_code, ALLOWED)
        gated = list(self.f.log.read_types(["ActionGated"]))  # type: ignore[list-item]
        self.assertEqual(gated[-1].payload["policy_id"], self.v1.policy_id)

    def test_a_policy_change_voids_pending_grants(self) -> None:
        gate = ActionGate(self.f, self.v1)
        grant = gate.issue_grant("issue_refund", "bot", "host", certificate=self.cert,
                                 request=self.req)
        v2 = policy_code.compile_action_policy(merge([(parse(bundle(tools={"issue_refund": {
            "grant": {"required": True}, "evidence": {"require_fresh": False,
                                                      "refuse_provisional": True}}})), 2)]))
        new = merge([(parse(bundle(tools={"issue_refund": {
            "grant": {"required": True}, "evidence": {"refuse_provisional": True}}})), 2)])
        preview = policy_code.preview(None, new, self.f)
        self.assertEqual([g["grant_id"] for g in preview["pending_grants_voided"]],
                         [grant.grant_id])
        decision = ActionGate(self.f, v2).authorize("issue_refund", "bot", self.cert,
                                                    request=self.req, grant=grant)
        self.assertEqual(decision.reason_code, GRANT_MISMATCH)
        # The same grant under the policy it was issued for still works once.
        self.assertEqual(gate.authorize("issue_refund", "bot", self.cert, request=self.req,
                                        grant=grant).reason_code, ALLOWED)
        self.assertEqual(policy_code.pending_grants(self.f), [])

    def test_simulation_replays_recorded_decisions_under_a_new_policy(self) -> None:
        open_ = policy_code.compile_action_policy(merge([(parse(bundle()), 1)]))
        gate = ActionGate(self.f, open_)
        self.assertTrue(gate.authorize("issue_refund", "bot", self.cert).allowed)
        stricter = merge([(parse(bundle(tools={"issue_refund": {"evidence": {
            "min_independent_sources": 2}}})), 2)])
        out = policy_code.simulate(self.f, stricter)
        self.assertEqual((out["decisions"], out["would_refuse"]), (1, 1))
        self.assertEqual(out["changed"][0]["reasons"], ["insufficient_independent_support"])
        revoked = merge([(parse(bundle(agents={})), 2)])
        self.assertEqual(policy_code.simulate(self.f, revoked)["changed"][0]["reasons"],
                         ["tool_not_granted"])
        before = list(self.f.log.read_types(["ActionGated"]))  # type: ignore[list-item]
        policy_code.simulate(self.f, stricter)
        self.assertEqual(len(list(self.f.log.read_types(["ActionGated"]))),  # type: ignore[list-item]
                         len(before), "a simulation writes nothing")

    def test_the_gate_refuses_what_the_compiled_policy_does_not_grant(self) -> None:
        policy = policy_code.compile_action_policy(merge([(parse(bundle(
            agents={"bot": []})), 1)]))
        self.assertEqual(ActionGate(self.f, policy).authorize(
            "issue_refund", "bot", self.cert).reason_code, TOOL_NOT_GRANTED)


if __name__ == "__main__":
    unittest.main()


class CommandLine(unittest.TestCase):
    """`memorygovfabric policy ...` drives the same registry, and refuses with codes."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "key").write_bytes(b"0123456789abcdef0123456789abcdef")
        self.env = {"MEMORY_FABRIC_POLICY_KEY_FILE": str(self.dir / "key"),
                    "MEMORY_FABRIC_POLICY_APPROVERS": "lead"}
        self._old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def run_cli(self, *argv: str) -> tuple[int, object]:
        from memorygovfabric.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(list(argv))
        text = out.getvalue()
        return code, (json.loads(text) if text.strip().startswith(("{", "[")) else text)

    def test_template_validate_propose_approve_show(self) -> None:
        reg = str(self.dir / "pol.db")
        code, tpl = self.run_cli("policy", "template", "regulated", "--tool", "wire",
                                 "--grant", "bot:wire")
        self.assertEqual(code, 0)
        (self.dir / "p.json").write_text(json.dumps(tpl))
        code, out = self.run_cli("policy", "validate", str(self.dir / "p.json"))
        self.assertEqual((code, out["valid"]), (0, True))  # type: ignore[index]
        code, out = self.run_cli("policy", "propose", str(self.dir / "p.json"),
                                 "--registry", reg, "--actor", "ana")
        self.assertEqual((code, out["status"]), (0, "proposed"))  # type: ignore[index]
        code, out = self.run_cli("policy", "approve", "regulated-preset", "1",
                                 "--registry", reg, "--actor", "ana")
        self.assertEqual((code, out["refused"]["code"]), (2, NOT_APPROVED))  # type: ignore[index]
        code, out = self.run_cli("policy", "approve", "regulated-preset", "1", "--registry",
                                 reg, "--actor", "lead", "--acknowledge-loosening")
        self.assertEqual((code, out["status"]), (0, "active"))  # type: ignore[index]
        code, out = self.run_cli("policy", "show", "--registry", reg)
        self.assertEqual(out["tools"]["wire"]["evidence"]["min_independent_sources"], 2)  # type: ignore[index]
        code, out = self.run_cli("policy", "explain", "--registry", reg, "--tool", "wire")
        self.assertEqual(code, 0)
        self.assertTrue(any(r["setting"] == "tools.wire.evidence.require_fresh"
                            for r in out))  # type: ignore[union-attr]

    def test_an_invalid_bundle_exits_2_with_a_code(self) -> None:
        (self.dir / "bad.json").write_text(json.dumps(bundle(
            tools={"issue_refund": {"evidence": {"min_authority": "untrusted"}}})))
        code, out = self.run_cli("policy", "validate", str(self.dir / "bad.json"))
        self.assertEqual(code, 2)
        self.assertEqual(out["refused"]["code"], WEAKENS_INVARIANT)  # type: ignore[index]
        self.assertEqual(out["refused"]["path"],  # type: ignore[index]
                         "tools.issue_refund.evidence.min_authority")


class DashboardView(unittest.TestCase):
    """The Policies tab reads the registry read-only and shows refusals as such."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "key").write_bytes(KEY)
        self.reg_path = self.dir / "pol.db"
        self.saved = {k: os.environ.pop(k, None) for k in ("MEMORY_FABRIC_POLICY_REGISTRY",
                                                           "MEMORY_FABRIC_POLICY_KEY_FILE")}
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        for key, value in self.saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value

    def test_the_route_and_the_tab(self) -> None:
        from memorygovfabric.observability.server import Api

        fabric = MemoryFabric(str(self.dir / "store.db"))
        self.addCleanup(fabric.close)
        api = Api(fabric)
        self.assertFalse(api.handle("/api/policies", {})["configured"])
        os.environ["MEMORY_FABRIC_POLICY_REGISTRY"] = str(self.reg_path)
        os.environ["MEMORY_FABRIC_POLICY_KEY_FILE"] = str(self.dir / "key")
        with PolicyRegistry(self.reg_path, signing_key=KEY, approvers={"boss"}) as reg:
            view = api.handle("/api/policies", {})
            self.assertTrue(view["configured"])
            self.assertEqual(view["refused"]["code"], NO_ACTIVE_POLICY)
            reg.approve("base", reg.propose(bundle(), "lead").revision, "boss",
                        acknowledge_loosening=True)
            reg.propose(bundle(tools={"issue_refund": {"evidence": {
                "min_independent_sources": 2}}}), "lead")
            before = self.reg_path.read_bytes()
            view = api.handle("/api/policies", {})
            self.assertEqual(self.reg_path.read_bytes(), before, "the view writes nothing")
        self.assertIn("base@1", view["effective"]["policy_id"])
        self.assertEqual(len(view["proposals"]), 1)
        self.assertFalse(view["proposals"][0]["loosens"])
        self.assertEqual(view["pending_grants"], [])
        html = (Path(__file__).resolve().parents[1] / "src" / "memorygovfabric" / "observability"
                / "static" / "dashboard.html").read_text(encoding="utf-8")
        for needle in ('id="tab-policies"', 'data-capability="policy.code"',
                       "policies: loadPolicies", '"/api/policies"'):
            self.assertIn(needle, html)


class Examples(unittest.TestCase):
    def test_the_shipped_examples_validate(self) -> None:
        root = Path(__file__).resolve().parents[1] / "examples" / "policies"
        names = sorted(p.name for p in root.glob("*.json"))
        self.assertEqual(names, ["personal.json", "regulated.json", "team.json"])
        for path in root.glob("*.json"):
            with self.subTest(path=path.name):
                parse(path.read_text(encoding="utf-8"))
