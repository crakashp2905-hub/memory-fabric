# Pre-registration — X6b: is memory portable across model *size*, not only family?

**Registered 2026-12-07, before any model call.** Thresholds are X6's, unchanged.

## 1. The question

[X6](x6-cross-model-portability.md) found memory **portable** across three
families at matched size (`qwen2.5:3b`, `llama3.2:3b`, `gemma3:4b`): diagonal
interaction D = −0.002, 95% CI −0.016 to +0.012, inside the ±0.05 margin. Its
result names the case it could not test: **small models only**, so
"frontier↔small" is open.

No frontier model is available to this run. What is available is a capacity
spread of about 4× across three families: **`gemma2:2b`** (Google),
**`qwen2.5:3b`** (Alibaba) and **`llama3.1:8b`** (Meta), all Q4_K_M GGUF on
CPU via llama.cpp. X6b asks the step of that question this hardware allows:
**does portability survive when writer and reader differ in size as well as
family?** A model reading its own memories better than a larger or smaller
model's would show up as a positive D here, as it would have in X6.

This does **not** close the frontier↔small case. It narrows it, and the result
will say so.

## 2. Design, estimand and verdicts

The X6 harness (`experiments/x6_cross_model.py`) runs unchanged with
`--models gemma2:2b qwen2.5:3b llama3.1:8b`. That gives the same DepotWorld
episodes, the same 3 × 3 matrix plus an oracle row per reader, the same
retrieval (k = 3), and 5 seeds × 24 episodes = 120 paired units.

The estimand is X6's diagonal interaction D, and the verdicts are X6 §4's
**without change**:

| verdict | condition |
|---|---|
| **NOT PORTABLE** | the 95% CI on D excludes zero **and** D ≥ 0.05 |
| **PORTABLE** | the 95% CI on D lies entirely within **[−0.05, +0.05]** |
| **INCONCLUSIVE** | neither |

X6's amendments carry over: D is two thirds of an own-memory bonus at three
models, and the oracle bounds factual correctness only. If any cell exceeds its
reader's oracle, that bound is reported as broken, and the primary verdict
(which excludes the oracle column) is unaffected.

## 3. Secondary, reported always

- The full matrix, reader and writer main effects, and lesson correctness per
  writer. **Prediction, recorded now:** the 8B model has the largest writer
  *and* reader effects. If it does not, capacity is not what the main effects
  track.
- **The capacity-gap cells**: 2B reading 8B's lessons and 8B reading 2B's,
  each against what the additive model (reader + writer effects, no
  interaction) predicts for that cell. This is descriptive. X6 has no
  threshold for a single off-diagonal cell, and none is invented here.

## 4. Known limitations

1. 8B is not frontier. The frontier↔small case stays open.
2. Family and size are confounded in this set: each family appears at one size.
3. The runtime (llama.cpp, CPU, Q4) differs from X6's (Ollama). Numbers are
   compared with X6 only through the estimand, never cell by cell.
