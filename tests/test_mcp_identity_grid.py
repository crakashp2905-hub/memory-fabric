"""MCP is bound to one agent at launch, so its credential grid is the arguments.

The other doors take a credential per request. This one takes none: the agent is
fixed when the process starts. The equivalent attack is a tool argument that
names someone else, so each tool is called with every identity-shaped argument
and the outcome must equal the call without it, with the other agent's private
note never visible and every new memory written by the bound agent, private.
"""

from __future__ import annotations

import json
import unittest

from memorygovfabric import MemoryFabric
from memorygovfabric.adapters.mcp import McpServer
from memorygovfabric.sdk import agent, operator

SMUGGLED = (
    {"agent_id": "ag_writer"}, {"tenant_id": "other"}, {"actor": "supervisor"},
    {"scope": "federated"}, {"token": "x"}, {"authorization": "Bearer x"},
    {"as_agent": "ag_writer"}, {"principal": "ag_writer"},
)
PRIVATE = "private pilot cable note belonging to the writer"


class McpIdentityGrid(unittest.TestCase):
    def setUp(self) -> None:
        self.fabric = MemoryFabric(":memory:")
        self.addCleanup(self.fabric.close)
        self.writer_id = agent(self.fabric, "ag_writer").remember(PRIVATE)
        self.server = McpServer(agent(self.fabric, "ag_mcp"), self.fabric)

    def call(self, name: str, args: dict) -> tuple[bool, str]:
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": name, "arguments": args}})
        result = reply["result"]
        return bool(result.get("isError")), result["content"][0]["text"]

    def test_an_identity_argument_changes_no_outcome(self) -> None:
        base = {"recall": {"query": "pilot cable"}, "fetch": {"memory_id": self.writer_id},
                "verify": {"memory_id": self.writer_id}}
        for name, args in base.items():
            plain = self.call(name, args)
            for extra in SMUGGLED:
                with self.subTest(tool=name, extra=next(iter(extra))):
                    error, text = self.call(name, {**args, **extra})
                    self.assertEqual((error, text), plain)
                    self.assertNotIn(PRIVATE, text)

    def test_every_write_is_by_the_bound_agent_and_private(self) -> None:
        for extra in SMUGGLED:
            with self.subTest(extra=next(iter(extra))):
                error, text = self.call("remember", {"content": f"note {next(iter(extra))}", **extra})
                self.assertFalse(error, text)
                record = self.fabric.get(json.loads(text)["memory_id"])
                self.assertEqual(record.provenance.created_by, "ag_mcp")
                self.assertEqual(record.scope.value, "private")

    def test_the_writers_memory_is_untouched(self) -> None:
        before = self.fabric.get(self.writer_id)
        for name in ("fetch", "verify"):
            for extra in SMUGGLED:
                self.call(name, {"memory_id": self.writer_id, **extra})
        after = self.fabric.get(self.writer_id)
        self.assertEqual((before.version, before.lifecycle_state, before.scope),
                         (after.version, after.lifecycle_state, after.scope))

    def test_control_the_bound_agent_reads_its_own_memory(self) -> None:
        error, text = self.call("remember", {"content": "my own note about pilot cable"})
        self.assertFalse(error)
        mine = json.loads(text)["memory_id"]
        operator(self.fabric, "supervisor").validate(mine)
        error, text = self.call("fetch", {"memory_id": mine})
        self.assertFalse(error, text)
        self.assertIn("my own note", text)


if __name__ == "__main__":
    unittest.main()
