from __future__ import annotations

import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.agent_api import AgentApi, _ApiError, encode_credential
from memorygovfabric.adapters.mcp import McpServer
from memorygovfabric.fabric import NotFound
from memorygovfabric.observability.control import eligibility
from memorygovfabric.sdk import NotUsable, agent
from memorygovfabric.service import MemoryService
from memorygovfabric.typed_query import select


class CrossTenantSurfaceMatrix(unittest.TestCase):
    def test_foreign_ids_are_opaque_and_writes_stay_in_the_bound_tenant(self) -> None:
        fabric = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(fabric.close)
        self.assertTrue(fabric.conceal_cross_tenant)
        foreign_text = "TENANT-A-SECRET-CANARY-8421 controls pump P-77"
        foreign = fabric.remember(
            "agent_a", foreign_text, tenant_id="tn_a", scope="team",
            structured={"project_code": "A-ONLY-991"})
        fabric.validate(foreign, actor="reviewer")
        fabric.share(foreign, "team", actor="reviewer")
        local = fabric.remember(
            "agent_b", "Tenant B local record", tenant_id="tn_b", scope="team",
            structured={"project_code": "B-ONLY-112"})
        fabric.validate(local, actor="reviewer")
        missing = "01NOTAREALMEMORYID00000000"

        # SDK: recall, fetch and writes remain tenant-bound; delete is not an
        # agent capability. A foreign id and a missing id have the same denial.
        sdk = agent(fabric, "agent_b", "tn_b")
        self.assertNotIn(foreign, [row.memory_id for row in sdk.recall("pump P-77")])
        with self.assertRaises(NotUsable) as foreign_read:
            sdk.fetch(foreign)
        with self.assertRaises(NotUsable) as missing_read:
            sdk.fetch(missing)
        self.assertEqual(foreign_read.exception.decision.reason_code,
                         missing_read.exception.decision.reason_code)
        with self.assertRaises(TypeError):
            sdk.remember("attempt scope override", tenant_id="tn_a")
        self.assertFalse(hasattr(sdk, "delete"))
        self.assertFalse(hasattr(sdk, "retract"))

        # Inference through the tenant view cannot use a foreign premise.
        view = fabric.for_tenant("tn_b", "agent_b")
        with self.assertRaises(NotFound):
            view.derive("agent B inference", parents=[foreign])

        # HTTP request handling is exercised without opening a local socket.
        service = MemoryService(fabric=fabric)
        service.register_agent("agent_b", key=b"tenant-b-key", tenant_id="tn_b")
        bearer = encode_credential(service.issue("agent_b"))
        api = AgentApi(service)
        responses = []
        for memory_id in (foreign, missing):
            try:
                api.handle("fetch", bearer, {"memory_id": memory_id})
            except _ApiError as exc:
                responses.append((exc.status, exc.message.replace(memory_id, "<id>")))
        self.assertEqual(responses[0], responses[1])
        recalled = api.handle("recall", bearer, {"query": "TENANT-A-SECRET-CANARY-8421"})
        self.assertNotIn(foreign_text, str(recalled))
        http_write = api.handle("remember", bearer, {"content": "Tenant B HTTP write"})
        self.assertEqual(fabric.tenant_of(http_write["memory_id"]), "tn_b")
        for operation in ("delete", "infer"):
            with self.assertRaises(_ApiError) as denied:
                api.handle(operation, bearer, {})
            self.assertEqual(denied.exception.status.value, 404)

        # MCP: identity is fixed when the server is constructed. Unknown
        # tenant/scope fields cannot move a write to tenant A.
        mcp = McpServer(sdk, fabric)
        tool_names = {tool["name"] for tool in mcp.tools()}
        self.assertFalse({"delete", "retract", "infer"} & tool_names)
        foreign_tool, foreign_error = mcp.call("fetch", {"memory_id": foreign})
        missing_tool, missing_error = mcp.call("fetch", {"memory_id": missing})
        self.assertTrue(foreign_error and missing_error)
        self.assertEqual(foreign_tool["error"].replace(foreign, "<id>"),
                         missing_tool["error"].replace(missing, "<id>"))
        mcp_write, write_error = mcp.call("remember", {
            "content": "Tenant B MCP write", "tenant_id": "tn_a", "scope": "team"})
        self.assertFalse(write_error)
        self.assertEqual(fabric.tenant_of(mcp_write["memory_id"]), "tn_b")

        # Typed query counts only the caller's tenant. Dashboard eligibility
        # hides a foreign id with the same shape as a missing id.
        query = select(fabric, "agent_b", {"project_code": "A-ONLY-991"}, tenant_id="tn_b")
        self.assertEqual(query.ids, [])
        self.assertEqual(query.considered, sum(
            memory.tenant_id == "tn_b" for memory in fabric.state.memories.values()))
        foreign_dashboard = eligibility(fabric, foreign, "agent_b", "tn_b")
        missing_dashboard = eligibility(fabric, missing, "agent_b", "tn_b")
        self.assertEqual(
            {**foreign_dashboard, "memory_id": "<requested-id>"},
            {**missing_dashboard, "memory_id": "<requested-id>"},
        )
        self.assertNotIn("tn_a", str(foreign_dashboard))


    def test_code_mode_utcp_and_retrieval_cannot_use_another_tenants_evidence(self) -> None:
        # Freeze plan F02-01: the tool-execution surfaces and retrieval.
        from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
        from memorygovfabric.tool_protocol import CodeModePlan, GovernedToolRuntime
        fabric = MemoryFabric(":memory:", auto_activate=True)
        service = MemoryService(fabric=fabric)
        self.addCleanup(service.close)
        service.register_agent("operator_b", key=b"tenant-b-code-mode-key", tenant_id="tn_b")
        session_b = service.session(service.issue("operator_b"))
        foreign = fabric.remember("reviewer", "TENANT-A-CANARY-5521 dispatch evidence is valid.",
                                  tenant_id="tn_a", scope="team")
        fabric.validate(foreign, actor="reviewer")
        cert_a = fabric.certify("dispatch-approved", [foreign], "operator_a", tenant_id="tn_a")
        gate = ActionGate(fabric, ActionPolicy(tools={"dispatch": ToolRule("dispatch")},
                                               grants={"operator_b": frozenset({"dispatch"})}))
        effects: list[dict] = []
        runtime = GovernedToolRuntime(gate, {"dispatch": lambda **kw: effects.append(kw)})
        plan = CodeModePlan.parse('dispatch(target="pump-7", setpoint=40)')
        for claimed in ("tn_b", "tn_a"):
            result = plan.execute(runtime, agent_id="operator_b", session=session_b, certificate=cert_a,
                                  tenant_id=claimed)[0]
            self.assertFalse(result.ran, claimed)
        self.assertEqual(effects, [])
        found = fabric.retrieve("operator_b", "TENANT-A-CANARY-5521 dispatch", tenant_id="tn_b", k=8)
        self.assertNotIn(foreign, {m.id for m in found.exposed})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
