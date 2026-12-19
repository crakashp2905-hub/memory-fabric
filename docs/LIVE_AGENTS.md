# Running live agents for days

How to put real language-model agents on a MemoryGovFabric store and keep them
working for days, on your own hardware, with open-weight models. It covers the
model server, the store, the agents, the operator loop that keeps the memory
correct, and what to check while it runs.

What "live" buys you: real models write and read the memory, make mistakes,
and act on what they recall, while knowledge goes stale and gets corrected.
What it does not buy you on its own: evidence that memory improves outcomes.
That needs a comparison run with and without memory. See
[PILOT_ACCEPTANCE.md](PILOT_ACCEPTANCE.md) for what a run like this can and
cannot establish.

## 1. A model server

Agents talk to models through the Ollama HTTP API (`/api/chat`, `/api/embed`,
`/api/tags`). Any server speaking it works. Set `OLLAMA_HOST` to point agents at
it (default `127.0.0.1:11434`):

```bash
export OLLAMA_HOST=gpu-box.internal:11434
```

**Option A: Ollama** (recommended where you can install it):

```bash
ollama pull llama3.1:8b      # Meta, 8B
ollama pull qwen2.5:3b       # Alibaba, 3B
ollama pull gemma2:2b        # Google, 2B
ollama pull nomic-embed-text # embeddings
ollama serve
```

**Option B: llama.cpp, no Ollama.** Where Ollama cannot be installed (locked-down
hosts, no access to its registry), `tools/ollama_compat_server.py` in a source
checkout serves GGUF files from Hugging Face behind the same API:

```bash
pip install llama-cpp-python
mkdir -p ~/models && cd ~/models
# Q4_K_M quantisations; any GGUF chat model works
curl -LO https://huggingface.co/bartowski/Meta-Llama-3.1-8B-Instruct-GGUF/resolve/main/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf
curl -LO https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf
curl -LO https://huggingface.co/bartowski/gemma-2-2b-it-GGUF/resolve/main/gemma-2-2b-it-Q4_K_M.gguf
curl -LO https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q8_0.gguf

python tools/ollama_compat_server.py --port 11434 --ctx 4096 \
  --model llama3.1:8b=$HOME/models/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf \
  --model qwen2.5:3b=$HOME/models/qwen2.5-3b-instruct-q4_k_m.gguf \
  --model gemma2:2b=$HOME/models/gemma-2-2b-it-Q4_K_M.gguf \
  --embed nomic-embed-text=$HOME/models/nomic-embed-text-v1.5.Q8_0.gguf
```

Tool calls are prompted and parsed back into Ollama's `tool_calls` shape, so
models whose Ollama template has no tool support (Gemma 2) can still call
tools. JSON-schema output (`format`) is enforced by llama.cpp's grammar
sampler. The server binds to loopback by default and has no authentication.
Keep it there, or put it behind something that authenticates.

**Sizing, measured** on a 4-CPU cloud machine with no GPU, Q4_K_M, 4 threads:

| model | generation | RAM resident |
|---|---|---|
| `gemma2:2b` | ~10.5 tokens/s | ~1.6 GB + context |
| `qwen2.5:3b` | ~11.6 tokens/s | ~2.0 GB + context |
| `llama3.1:8b` | ~5.3 tokens/s | ~4.6 GB + context |

All three plus the embedder with an 8,192-token context each used about 13 GB
of RAM. Use `--ctx 4096` on a 16 GB machine. A short agent decision (a JSON
choice from a few hundred tokens of context) takes a few seconds on the small
models and several on the 8B. A GPU makes all of this one to two orders of
magnitude faster, and is what to use for many agents or long contexts.

## 2. The store

Run the agent API on a persistent volume, as [DEPLOYMENT.md](DEPLOYMENT.md)
describes. Both the data volume and the key volume are required. One agent
per line in the agents file (`agent_id:tenant:secret`); issue each agent a
short-lived credential:

```bash
memorygovfabric --db /srv/mf/live.db agent-api --agents-file /srv/mf/agents --port 8766
memorygovfabric --db /srv/mf/live.db agent-api-issue --agents-file /srv/mf/agents \
  --agent api_llama31 --ttl 86400
```

Agents then call `POST /v1/recall`, `/v1/remember`, `/v1/fetch` and `/v1/verify`
with `Authorization: Bearer <credential>`. A new memory is a **private
candidate**. Nobody else sees it until it is reviewed (§4).

For agents in the same process as the store, the SDK and
`memorygovfabric.adapters.ollama.OllamaMemoryAgent` do the same over a function
call, and `ActionGate` adds the action-time evidence check
([COOKBOOK.md](COOKBOOK.md)).

## 3. The bundled live run

A source checkout includes a complete live run: one HTTP agent and one gated
SDK agent per model, a world whose answers change on a schedule, and an
operator that reviews writes and withdraws what a change made wrong:

```bash
python -m experiments.live_validation --hours 72 --db /srv/mf/live.db \
  --models llama3.1:8b qwen2.5:3b gemma2:2b --bulletin-minutes 45
```

It starts its own `agent-api` on the store, runs for the given time, then
checks the pass criteria of [PILOT_ACCEPTANCE.md](PILOT_ACCEPTANCE.md) and
writes `live-validation.md` and `.json`. It also checks the most important
criterion, *no recall ever returns a memory withdrawn before the request
started*, directly from every response, independently of the store's own
report. A short run (`--hours 0.25 --no-write`) is a smoke test of the whole
stack.

In a 6-hour run with the three models above, one gated agent's write waited
past the 5 s busy timeout ([TROUBLESHOOTING.md](TROUBLESHOOTING.md#the-database-is-locked--writes-time-out)).
For long runs with many writers, serve agents through one `agent-api` rather
than giving each its own store handle.

To run your own agents instead, keep the same three roles: agents that recall
and write, an environment that verifies outcomes (never the agent itself), and
an operator that reviews.

## 4. The operator loop

A store fed by agents receives incomplete, malformed and wrong writes as a
matter of course. Plan for a reviewer from the start:

| when | do |
|---|---|
| continuously | `memorygovfabric --db live.db review`: validate what is right (`validate ID --actor you`), then `share ID --scope team` |
| a fact changes | `quarantine ID --basis contradicted --reason "..."` for every memory it made wrong. Descendants are contested automatically |
| daily | `memorygovfabric --db live.db pilot-report --check`, and keep the JSON |
| daily | `memorygovfabric --db live.db backup /srv/mf/backups/` |
| weekly, or by RSS | restart `agent-api` (see "Growth under sustained load" in DEPLOYMENT.md) |

Withdraw on evidence about the memory itself. Never withdraw a memory because
it was in context when something failed: that rule withdraws mostly correct
memories, because actions are shared between situations.

## 5. Running unattended for days

- Run the model server, `agent-api` and your agent processes under a
  supervisor that restarts them (`systemd` with `Restart=always`, or Docker
  `restart: unless-stopped`). A restarted agent-api picks the store up where it
  was. The event log is the source of truth.
- Keep the store and keys on persistent disks, never on a container's
  writable layer or a scratch directory. A cloud development container that is
  reclaimed when idle is fine for a smoke test and wrong for a multi-day run.
- Watch `memorygovfabric serve` (the read-only dashboard) for attention items,
  and the agent-api process RSS. Read-heavy agents grow the log by design,
  because every exposure decision is logged with its propensity.
- Expect model errors (timeouts, malformed JSON, a model that refuses the
  format). Count them, back off, and carry on. A run that stops on the first
  bad completion will not last a day.

## 6. What to check at the end

From the final `pilot-report`, against [PILOT_ACCEPTANCE.md](PILOT_ACCEPTANCE.md):

- `exposures_after_withdrawal` is **0**.
- The report contains no memory text.
- If any agent retried withdrawn evidence through the action gate,
  `blocked_on_evidence` is at least 1.
- The store reopens (`memorygovfabric --db live.db doctor`) and nothing was lost.

Success rates over time from a single run are descriptive. Without a
comparison run on the same tasks, they say how the agents did, not what the
memory contributed.
