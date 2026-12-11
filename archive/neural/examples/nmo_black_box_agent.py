"""checklist 9.2 (NMO-207/NMO-208): a framework-neutral agent example for the Neural Memory
Observatory's optional `memory-fabric-neural` package, and proof that an agent written against
memory-fabric's existing (pre-NMO) black-box API keeps working unchanged once NMO is installed.

    python examples/nmo_black_box_agent.py

Two things run here, in order:

1. An ordinary black-box agent step using only memory-fabric's existing public API (write a
   memory, retrieve it, decide) -- the same shape as `examples/reference_agent.py`, with no
   import of `memory_fabric_neural` at all. This is "preserve existing black-box agent
   compatibility" (NMO-208): nothing about having NMO installed changes this code path, because
   nothing in the core imports or depends on NMO by default (see
   `archive/neural/tests/test_neural_core_independence.py`).
2. The same agent, now asking NMO's SDK for an L1 (black-box) mechanistic comparison of a memory
   it used -- `NeuralSession.black_box_counterfactual()`. This is still black-box in NMO's own
   sense: no hook points are requested, no activation is inspected, the only thing compared is
   the runtime's output with and without that memory's content. No real transformer backend or
   LangChain integration is required to run this -- `ReferenceRuntime` stands in, so this example
   runs with no GPU, no key, and no network.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "neural" / "src"))

from memory_fabric import MemoryFabric  # noqa: E402


def run_black_box_agent_step() -> str:
    """Ordinary pre-NMO agent behavior: no memory_fabric_neural import anywhere in this
    function. If this still works with NMO installed, NMO-208 holds."""
    fabric = MemoryFabric(auto_activate=True)
    fabric.remember("agent-1", "the deployment window closes at 17:00 UTC", tenant_id="ops")
    result = fabric.retrieve("agent-1", "when does the deployment window close", k=1,
                              tenant_id="ops")
    return result.exposed[0].content if result.exposed else ""


def run_nmo_black_box_comparison(memory_content: str) -> float:
    """The same agent, now also asking NMO's SDK for an L1 comparison -- still black-box,
    output-only, no hooks. Returns the output delta between the memory present vs absent."""
    from memory_fabric_neural.runtime.reference_backend import ReferenceRuntime
    from memory_fabric_neural.sdk import NeuralSession

    with NeuralSession.open(ReferenceRuntime(), tenant="ops") as session:
        tokens_with = [ord(c) % 50 for c in memory_content][:8] or [0]
        tokens_without: list[int] = [0]
        cf = session.black_box_counterfactual(
            memory_id="deployment-window",
            tokens_with=tokens_with,
            tokens_without=tokens_without,
        )
        return cf.output_delta


def main() -> None:
    print("DEMO ONLY: simulated agent; deterministic reference backend; no hosted model.")
    memory_content = run_black_box_agent_step()
    print(f"[black-box agent] retrieved: {memory_content!r}")

    delta = run_nmo_black_box_comparison(memory_content)
    print(f"[nmo L1 comparison] output delta with vs without the memory: {delta:.4f}")


if __name__ == "__main__":
    main()
