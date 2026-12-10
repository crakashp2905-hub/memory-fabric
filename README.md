# Memory Fabric

### Your agents remember. Memory Fabric makes what they remember accountable.

The governed memory layer for AI agents. Every memory carries where it came
from. A wrong one can be withdrawn everywhere it spread. No agent acts on
evidence that is no longer true.

[![CI](https://github.com/crakashp2905-hub/memory-fabric/actions/workflows/ci.yml/badge.svg)](https://github.com/crakashp2905-hub/memory-fabric/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Dependencies](https://img.shields.io/badge/runtime%20dependencies-0-brightgreen)
![MCP](https://img.shields.io/badge/MCP-stdio%20server-purple)
![License](https://img.shields.io/badge/license-proprietary-lightgrey)

```bash
pip install . && memory-fabric tour      # the whole idea in sixty seconds, nothing leaves your machine
```

---

## The problem

Giving an agent memory is easy. Any vector store will do it. Trouble starts
when that memory is **shared**, kept for **months**, and **acted on**:

- **A wrong fact spreads.** One agent writes it. Five others copy it, summarise
  it and plan on it. When someone notices, nobody can say where all the copies
  went.
- **Retrieved is not the same as true.** A summary of a summary of a scraped
  web page looks exactly like a fact. So does a prompt injection that was
  rewritten twice.
- **Agents act on stale knowledge.** The valve setting changed this morning.
  The agent still has last week's value, and the tool call goes through.

Most memory systems are built to *find* things, not to answer for what they
found.

## What changes

| Without Memory Fabric | With Memory Fabric |
|---|---|
| A memory is a string with an embedding | A memory is a versioned record with its source, author, parents and lifecycle |
| A correction fixes one copy | A correction is withdrawn in every store it reached, and the conclusions built on it are re-checked |
| An injected note becomes "knowledge" after one rewrite | Trust is bound to the origin and survives every summary, copy and hop |
| An agent acts on whatever it recalled | A protected tool runs only on evidence re-verified at the moment of the side effect |
| Conflicting facts: last write wins, silently | Conflicts stay visible as competing versions, with dates, until someone resolves them |
| "Why did the agent do that?" | An append-only, hash-chained log replays every memory, exposure and action |

## See it

```
3. An operations agent asks to act on it
   ALLOWED: set_relief_valve, on evidence checked against current records

4. The vendor says 12 bar was wrong
   shift-lead withdraws the fact, once, in one place
   recall now returns: nothing
   the plan built on it is now: contested

5. The same action, a minute later
   BLOCKED
   Blocked: "Pump P-14 relief valve is set to 12 bar." was withdrawn by shift-lead
   at 2026-10-25 15:08 UTC: vendor re-specified the setting as 10 bar.
   Re-certify with current evidence.
```

One fact, four agents, one correction, and the unsafe action stopped. Then open
the **Memory Control Center** and replay everything that happened:

```bash
memory-fabric sandbox          # opens the dashboard on localhost
```

![The Memory Control Center](docs/images/control-center-home.png)

| the story of one fact | the knowledge map |
|---|---|
| ![The story of one fact](docs/images/control-center.png) | ![The knowledge map](docs/images/knowledge-map.png) |

## What you get

**🧾 Provenance on everything.** Every memory knows its source, its author and
what it was derived from. Ask any conclusion where it came from and get an
answer.

**↩️ Corrections that travel.** Withdraw a memory once. It is withdrawn in
every store it reached, including stores that received it second-hand.
Conclusions built on it are re-checked, and ones with independent support
survive.

**🛡️ Actions gated on current evidence.** A protected tool needs a short-lived
grant for that exact action, and its evidence is re-verified in the same
transaction as the side effect. Withdrawn evidence, expired grants, replays and
changed targets are refused, with a sentence saying why.

**🧪 Poisoning and injection defences.** Injection and secret screens run on
write. Claims that contradict what the store knows are held for review. A
source caught injecting is withheld wherever its memories travelled.

**🕰️ Facts that change, kept straight.** Every version keeps its validity time,
so "what did we believe on Tuesday" and "what is true now" are both one
query.

**🔐 Built for real deployments.** Multi-tenant, with seven separate
permissions or a physical store per tenant. Content encrypted with AES-256-GCM.
Erasure that destroys content and keeps the audit trail. Backup,
restore and a `doctor` that tells you whether to trust an installation.

## Who it is for

- **Teams running several agents on shared knowledge**: operations,
  support, research and coding agents that hand work to each other.
- **Agents that take real actions**: changing configurations, issuing
  refunds, touching infrastructure, where acting on a stale fact has a cost.
- **Regulated or audited environments** that must show what an agent knew,
  where it came from and why it acted.
- **Long-lived assistants** whose memory of a user has to stay correct as
  that user's facts change.

## Works with your stack

Memory Fabric is a governance layer. It sits beside your retriever and your
models; it does not replace them.

- **Any MCP client**: Claude Code, Claude Desktop, Cursor, Windsurf, VS Code,
  Cline, Gemini CLI, Zed, Codex and Continue. One command:
  `memory-fabric connect <tool> --write`.
- **Any model**: Anthropic, OpenAI, Azure, Gemini, Groq, OpenRouter, and local
  models through Ollama, vLLM or any OpenAI-compatible server. Small open models
  on a laptop CPU work: [running live agents locally](docs/LIVE_AGENTS.md).
- **Your framework**: [LangGraph](docs/guides/langgraph.md),
  [OpenAI Agents SDK](docs/guides/openai-agents.md),
  [CrewAI](docs/guides/crewai.md), LangChain, plain Python, or HTTP from any
  language.
- **Your infrastructure**: pure Python with **zero runtime dependencies**.
  SQLite on a laptop, PostgreSQL for many writers, Docker and Helm for
  clusters.

## Quick start

```bash
git clone https://github.com/crakashp2905-hub/memory-fabric.git
cd memory-fabric
pip install .
memory-fabric init ./memory        # a store, keys kept outside it, one agent, MCP config, health check
```

Store, recall, trace, correct, verify:

```python
from memory_fabric import MemoryFabric, correction
from memory_fabric.response import verify_recovery

fabric = MemoryFabric("memory.db", auto_activate=True)

wrong = fabric.remember("field-tech", "Pump P1 purge time is 10 s.", scope="team")
plan = fabric.derive("planner", "Restart P1 with a 10 s purge.", parents=[wrong], scope="team")

print([m.content for m in fabric.retrieve("assistant", "P1 purge time").exposed])
print(fabric.authority(plan).origins)               # ('field-tech',): where the plan came from

correction.apply(fabric, wrong, reason="the manual says 30 s", actor="shift-lead")
fabric.remember("manual", "Pump P1 requires a 30 s purge.", scope="team")

print([m.content for m in fabric.retrieve("assistant", "P1 purge time").exposed])
print(verify_recovery(fabric, wrong)["status"])     # contained: the plan was withdrawn too
fabric.close()
```

To connect an agent over MCP, paste the configuration that `init` printed. The
agent gets four tools: `recall`, `fetch`, `verify` and `remember`. Each
recalled memory comes with a one-line trust summary. Its identity is fixed at
launch, and it cannot read withdrawn memories, widen who sees a memory, or
grade its own work.

Next: the [ten-minute quickstart](docs/QUICKSTART.md), the
[cookbook](docs/COOKBOOK.md), and [any agent, any model](docs/guides/any-agent-any-model.md).

## How it works

```
 agents ─► MCP / HTTP / SDK ─► identity + permissions ─► retrieval ─► action gate
                    │                                        │             │
                    ▼                                        ▼             ▼
          write path: injection and          exposure logged with   grant + evidence
          secret screens, firewall,          its probability        re-verified inside
          provenance, authority                     │               the transaction
                    │                               │                      │
                    └───────────►  append-only, hash-chained event log  ◄──┘
                                                │
              projections: memories, lineage, authority, influence graph
                                                │
           background manager: notices, retractions, retention, audit, checkpoints
                                                │
                       other stores (federation)  ·  CLI  ·  dashboard
```

The event log is the source of truth, and everything else can be rebuilt from
it. Memories have a lifecycle (candidate, active, contested, quarantined,
deprecated, deleted), and only active ones are shown by default. Outcomes are
scored by a third party, never by the agent itself. Ideas in one page:
[concepts](docs/CONCEPTS.md). The full design: [architecture](docs/ARCHITECTURE.md)
and [schema](docs/SPEC.md).

## Built to be trusted

- **Tested in the open.** **4099 tests** (see [the current baseline](docs/VALIDATION.md#current-baseline)),
  a multi-store fault matrix and an adversarial release gate run in CI on
  Linux, macOS and Windows, across Python 3.11 to 3.13.
- **Measured, not promised.** One store sustains **130 memory operations a
  second** (p99 91 ms). A correction reaches every copy across chains of up to
  16 hops, stars of 100 stores and meshes with cycles
  ([scale](docs/SCALE.md)).
- **Validated on real conversations.** Checked on a public benchmark of real
  multi-session chat histories with local open models, its governance
  guarantees held: no withdrawn memory was recalled and no action ran on
  withdrawn evidence.
- **Honest about its edges.** Memory Fabric governs what agents remember; it
  does not make a model answer more accurately than a good vector store.
  [What it does not do](docs/LIMITATIONS.md) is written down, starting with:
  - A plain false claim from a source with a clean record looks true until
    something contradicts it.
  - The injection screens are text screens, so the action gate is the
    backstop.
  - Tenancy inside one store is an authorisation boundary. Use a store per
    tenant when you need physical separation.
  - There has been no independent security review yet
    ([brief](docs/INDEPENDENT_EVALUATION.md)).

## Status

> **Alpha (source version 0.19.0), not yet tagged: [release notes](docs/RELEASE_NOTES_0.19.0.md).** The latest Git tag is v0.11.0; not on PyPI.
> Publication waits on [the release checklist](docs/MEMORY_FABRIC_RELEASE_CHECKLIST.md):
> independent review, a real pilot and name clearance. Which parts are
> stable and which are experimental: [stability](docs/STABILITY.md). Upgrading
> from v0.11.0: [migration](docs/MIGRATING_TO_MEMORY_FABRIC.md).

Interested in a pilot? Start with the [pilot kit](docs/PILOT_KIT.md).

## Run it in production

```bash
docker build -t memory-fabric .
docker run -p 8765:8765 -v mf-data:/data -v mf-keys:/keys \
  -e MEMORY_FABRIC_TOKEN=<token> memory-fabric
```

[Deployment](docs/DEPLOYMENT.md) · [operations](docs/OPERATIONS.md) ·
[runbooks](docs/RUNBOOKS.md) · [troubleshooting](docs/TROUBLESHOOTING.md) ·
[scale](docs/SCALE.md)

## Documentation

| | |
|---|---|
| **Start** | [Quickstart](docs/QUICKSTART.md) · [Concepts](docs/CONCEPTS.md) · [Cookbook](docs/COOKBOOK.md) · [FAQ](docs/FAQ.md) · [Examples](examples/README.md) |
| **Reference** | [Python API](docs/API.md) · [CLI](docs/CLI.md) · [Integrations](docs/INTEGRATIONS.md) · [Federation protocol](docs/PROTOCOL.md) · [Schema](docs/SPEC.md) |
| **Operate** | [Deployment](docs/DEPLOYMENT.md) · [Operations](docs/OPERATIONS.md) · [Runbooks](docs/RUNBOOKS.md) · [Migration](docs/MIGRATION.md) |
| **Trust** | [Security and threat model](SECURITY.md) · [Limitations](docs/LIMITATIONS.md) · [Stability](docs/STABILITY.md) |
| **Project** | [Changelog](CHANGELOG.md) · [Versioning](docs/VERSIONING.md) · [Contributing and repository layout](CONTRIBUTING.md) · [All docs](docs/README.md) |

## License

Copyright © 2026 C R Akash Preetham. All rights reserved. Proprietary; see
[LICENSE](LICENSE).
