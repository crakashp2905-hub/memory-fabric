# Supported integrations

Each row is tested in CI by the test named, with no network access and no
API key. An integration that is not listed here is not supported.

| surface | how | install | tested by | stability |
|---|---|---|---|---|
| Python library | `MemoryGovFabric`, `sdk.operator` / `sdk.agent` | `pip install .` | the whole suite; `tests/test_sdk.py` | stable |
| CLI | `memorygovfabric …` | `pip install .` | `tests/test_first_run.py`, `tests/test_doctor.py`, `tests/test_backup.py` | stable |
| MCP server (stdio) | `memorygovfabric mcp --agent <id>` for Claude Code, Claude Desktop and IDE assistants | `pip install .` | `tests/test_mcp.py`, `tests/test_lifecycle_through_mcp.py` | stable |
| Agent HTTP API | `memorygovfabric agent-api`, bearer tokens per agent, rate limits | `pip install .` | `tests/test_agent_api.py`, `experiments/e2e_validation.py` | stable |
| Federation (store to store) | `memorygovfabric federate --peers …` on each store; `memorygovfabric offer <id> --to <store>`; signed offers, retractions and notices over HTTP | `pip install .` | `tests/test_remote_offer.py`, `tests/test_multihop_http.py`, `tests/test_key_rotation_drill.py`, `experiments/multihost.py` (CI) | stable |
| Claude as the model for evaluations | `adapters.claude_chat.ClaudeChat`, `make_client("claude-…")` | `pip install ".[claude]"` | `tests/test_claude_chat.py` | beta |
| Claude API adapter | `adapters.claude.ClaudeMemoryAgent` | `pip install ".[claude]"` | `tests/test_claude_contract.py` | beta |
| Ollama adapter (local models) | `adapters.ollama` | none (HTTP over urllib) | `tests/test_ollama_adapter.py` | beta |
| Function-calling tools (OpenAI or Anthropic style) | `integrations.tools.FabricTools` | `pip install .` | `tests/test_integrations.py` | beta |
| LangChain retriever | `integrations.langchain` | `pip install ".[langchain]"` | `tests/test_integrations.py` (skipped without `langchain-core`) | beta |
| PostgreSQL backend | `--db postgresql://…` | `pip install ".[postgres]"` | `tests/test_postgres.py` (CI job `postgres`) | beta |

Ollama calls are disabled by default. Pass `allow_loopback=True` to
`OllamaClient`, `OllamaEmbedder`, `OllamaMemoryAgent`, or `make_client` to use
an HTTP loopback server. Remote hosts, proxy routing, and redirects off the
local machine are rejected.

Stability tiers are defined in [STABILITY.md](STABILITY.md).
Supported versions of Python, PostgreSQL and the optional packages are in
[VERSIONING.md](VERSIONING.md#supported-versions).
