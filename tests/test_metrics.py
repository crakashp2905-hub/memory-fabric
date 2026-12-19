"""Prometheus metrics from the log, incrementally; no content, no agent ids."""

from __future__ import annotations

import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.actions import ActionGate, ActionPolicy, ToolRule
from memorygovfabric.observability.metrics import StoreMetrics
from memorygovfabric.observability.server import Api


class TestMetrics(unittest.TestCase):
    def test_counts_and_stays_incremental(self):
        f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(f.close)
        mid = f.remember("ag_secretive", "Pump P-14 relief valve is set to 12 bar.", scope="team")
        f.retrieve("ag_reader", "relief valve", k=3)
        gate = ActionGate(f, ActionPolicy(tools={"set_relief": ToolRule("set_relief")},
                                          grants={"ag_ops": frozenset({"set_relief"})}))
        cert = f.certify("x", [mid], "ag_ops")
        gate.authorize("set_relief", "ag_ops", cert)
        m = StoreMetrics()
        text = m.render(f)
        self.assertIn('mf_memories{state="active"} 1', text)
        self.assertIn("mf_retrievals_total 1", text)
        self.assertIn('mf_actions_total{tool="set_relief",allowed="true"} 1', text)
        f.quarantine(mid, reason="wrong", actor="lead", basis="contradicted")
        gate.authorize("set_relief", "ag_ops", cert)
        text = m.render(f)
        self.assertIn('mf_actions_total{tool="set_relief",allowed="false"} 1', text)
        self.assertIn('mf_withdrawals_total{to="quarantined"} 1', text)
        self.assertNotIn("Pump", text)
        self.assertNotIn("ag_secretive", text)
        self.assertNotIn(mid, text)

    def test_sparse_tenant_activity_does_not_create_tenant_labels_or_content(self):
        f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(f.close)
        rare_id = f.remember(
            "rare_tenant_agent", "UNIQUE-CANARY-9917 sparse activity marker",
            tenant_id="tenant_rare", scope="team")
        f.remember("common_tenant_agent", "ordinary shared activity",
                   tenant_id="tenant_common", scope="team")
        f.retrieve("rare_tenant_agent", "sparse activity", k=3)
        metrics = StoreMetrics().render(f)
        dashboard = Api(f)
        overview = dashboard.handle("/api/overview", {})
        visible = metrics + repr(overview)
        for marker in ("tenant_rare", "rare_tenant_agent", "UNIQUE-CANARY-9917", rare_id):
            self.assertNotIn(marker, visible)
        self.assertIn("mf_writes_total 2", metrics)
        self.assertIn("mf_retrievals_total 1", metrics)

    def test_three_tenant_permutation_does_not_disclose_who_had_sparse_activity(self):
        """A k=3 identity permutation should leave every store metric unchanged."""
        def scrape(active_tenant: str) -> str:
            f = MemoryFabric(":memory:", auto_activate=True)
            try:
                ids = {}
                for tenant, agent in (("tenant_a", "agent_a"),
                                      ("tenant_b", "agent_b"),
                                      ("tenant_c", "agent_c")):
                    ids[tenant] = f.remember(
                        agent, f"Private canary for {tenant}: account segment 8841",
                        tenant_id=tenant, scope="team")
                f.retrieve(f"agent_{active_tenant[-1]}", "private canary", k=2,
                           tenant_id=active_tenant)
                return StoreMetrics().render(f)
            finally:
                f.close()

        activity_a = scrape("tenant_a")
        activity_c = scrape("tenant_c")
        self.assertEqual(activity_a, activity_c)
        for tenant in ("tenant_a", "tenant_b", "tenant_c"):
            self.assertNotIn(tenant, activity_a)
        for agent in ("agent_a", "agent_b", "agent_c"):
            self.assertNotIn(agent, activity_a)
        self.assertIn("mf_retrievals_total 1", activity_a)

    def test_served_through_the_dashboard_api(self):
        f = MemoryFabric(":memory:", auto_activate=True)
        self.addCleanup(f.close)
        self.assertIn("mf_events_total", Api(f).metrics_text())


if __name__ == "__main__":
    unittest.main()


class GovernanceOperations(unittest.TestCase):
    def test_corrections_and_incidents_are_counted_without_content(self) -> None:
        from memorygovfabric import MemoryFabric
        from memorygovfabric.observability.metrics import StoreMetrics
        from memorygovfabric.sdk import agent

        fabric = MemoryFabric(":memory:")
        self.addCleanup(fabric.close)
        mid = agent(fabric, "ag_a").remember("SECRETWORD valve 7 is downstream")
        fabric.revise(mid, "SECRETWORD valve 7 is upstream", "alice", "corrected")
        text = StoreMetrics().render(fabric)
        self.assertIn('mf_operations_total{kind="memory_versioned"} 1', text)
        self.assertNotIn("SECRETWORD", text)
        self.assertNotIn(mid, text)
