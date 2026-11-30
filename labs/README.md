# Memory Fabric Labs

Research components built on the [Memory Fabric](../README.md) core, shipped as a separate
distribution so the core stays small and stable.

| package | what it is | status |
|---|---|---|
| `memory_fabric_labs.causal_replay` | causal decision replay (CDM): which decisions to re-ask after a correction | advisory only; automatic replay needs canary and on-call gates |
| `memory_fabric_labs.causal_replay.semantic` + `adapters.vega_u` | the Vega semantic reader | efficacy qualified (v4 ladder); influence needs a signed switch (F05-08) |
| `memory_fabric_labs.outcome_typed` | typed agent-outcome episodes and the three-role team | supervised only |
| `memory_fabric_labs.outcome_protocol`, `agent_outcomes` | earlier versions of the above | deprecated, sunset 2027-03-31 |
| `memory_fabric_labs.adapters.systemone` | System One model client | experimental |

Install from a checkout, after the core:

```bash
pip install -e .        # the core
pip install -e labs     # these components
```

The old import paths (`memory_fabric.causal_replay` and the rest) keep working with a
DeprecationWarning until 2027-03-31 when labs is installed, and fail with an install hint when
it is not.
