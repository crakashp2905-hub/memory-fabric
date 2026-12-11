# Result — X6b: memory is portable across model size as well as family

- **Registration:** [prereg/x6b-capacity-portability.md](../prereg/x6b-capacity-portability.md), committed before any model call. The thresholds are X6's, unchanged.
- **Run:** 2026-12-08. `gemma2:2b` (Google), `qwen2.5:3b` (Alibaba) and `llama3.1:8b` (Meta), all Q4_K_M GGUF on 4 CPUs through `tools/ollama_compat_server.py`. The X6 harness ran unchanged: 5 seeds × 24 episodes = **120 paired units** per cell. 1,710 model calls, 6,349 s wall time. Started at commit `c0f97f86`.
- **Raw:** [x6b-capacity-portability/](../../../research/results/x6b-capacity-portability/). `run.json` holds the analysis and `cache.json` every lesson and cell. The pilot (1 seed, 8 episodes, not counted) is in `pilot/`.
- **Reproduce:** `python -m experiments.x6_cross_model --models gemma2:2b qwen2.5:3b llama3.1:8b --cache <path> --out <path>`.

## Outcome: **PORTABLE**

Task success by reader (row) and writer (column):

| reader \ writer | `gemma2:2b` | `qwen2.5:3b` | `llama3.1:8b` | oracle |
|---|---|---|---|---|
| `gemma2:2b` | **0.567** | 0.425 | 0.625 | 0.683 |
| `qwen2.5:3b` | 0.583 | **0.458** | 0.608 | 0.667 |
| `llama3.1:8b` | 0.608 | 0.508 | **0.650** | 0.675 |

**Diagonal interaction D = −0.0009**, 95% CI **[−0.0176, +0.0157]**. The interval lies entirely within the registered ±0.05 margin, so the verdict is **PORTABLE**. As an own-memory bonus that is −0.0014 [−0.0264, +0.0236]: a model reads its own lessons no better than another model's.

X6 found D = −0.002 [−0.016, +0.012] across three families at matched size, about 3–4B. X6b extends that to a spread of about 4× in parameters. The two are compared only through D, as the registration requires, never cell by cell.

**Checks.** No cell exceeds its reader's oracle in the registered run, so the ceiling holds. The pilot had one such cell: `llama3.1:8b` reading its own lessons scored 0.875 against an oracle of 0.750 on 8 units. X6's amendment says the oracle bounds factual correctness only and the primary verdict excludes it. The power check passed with a half-width of 0.017.

## Secondary

**The prediction held: the 8B model has the largest writer and reader effects.**

| model | reader effect | writer effect | lessons correct at their own site |
|---|---|---|---|
| `gemma2:2b` | −0.020 | +0.027 | 0.861 |
| `qwen2.5:3b` | −0.009 | **−0.095** | 0.844 |
| `llama3.1:8b` | **+0.030** | **+0.069** | 0.844 |

Two observations, both descriptive:

1. **Who writes matters more than who reads.** Writer effects span 0.16. Reader effects span 0.05.
2. **Writer effect is not lesson correctness.** `qwen2.5:3b` and `llama3.1:8b` wrote lessons that were correct equally often (0.844), yet sit at opposite ends of the writer effect. What separates them is how usable a correct lesson is to its reader, not whether it is right. Family and size are confounded here (limitation 2), so this cannot say whether that comes from capacity or from family.

**The capacity-gap cells, against the additive model** (grand mean 0.559 plus the reader effect plus the writer effect, with no interaction):

| cell | observed | additive prediction | difference |
|---|---|---|---|
| 2B reads 8B's lessons | 0.625 | 0.607 | +0.018 |
| 8B reads 2B's lessons | 0.608 | 0.616 | −0.007 |

Both are within about 0.02 of what the main effects predict. The small model gains from the large model's lessons by about as much as the large model's writer effect says it should, and the large model loses nothing special reading the small model's. X6 has no threshold for a single cell, and none is invented here.

## Limitations, from the registration

1. **8B is not frontier.** This narrows the frontier↔small case and does not close it.
2. **Family and size are confounded.** Each family appears at one size.
3. **The runtime differs from X6's** (llama.cpp on CPU at Q4, against Ollama).
