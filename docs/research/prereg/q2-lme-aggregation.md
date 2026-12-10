# Pre-registration — Q2: on multi-session questions, does session-aware retrieval close the gap to the oracle?

**Registered 2026-12-10, before any model call on the registered sample.** A
pilot on three fresh instances outside the sample checks the wiring and is not
counted.

## 1. Why

Q1 ([result](../results/q1-lme-end-to-end.md)) abandoned at its headroom gate:
pooled over question types, a cosine top-10 already captured 93% of what the
gold-turn oracle could give. It named one real gap. On **multi-session**
questions, the vector arm scored 0.392 and the oracle 0.588, because the
evidence is spread over up to six sessions and a top-10 by similarity fills up
from one or two of them.

Q1 also said that choosing that subset after seeing its numbers would be
choosing by result, and that **any follow-up must use fresh instances**. Q2
does exactly that.

## 2. Data

- **LongMemEval `s`**, `longmemeval_s_cleaned.json`, the same bytes as Q1.
- **Sample:** every `multi-session` instance that is in neither Q1's registered
  sample nor Q1's pilot: **115 instances**, 12 of them abstention questions.
  The first 3 (file order) are the pilot. The remaining **112** are split into
  **5 disjoint folds** by `experiments.lme_live.folds(tag="q2-lme-v1")`.
- Evidence spans on average 2.4 gold turns per instance, at most 6.

## 3. Arms

Every arm returns at most **k = 10 turns**, each cut to 1,000 characters and
shown in date order with its session date: Q1's prompt, Q1's readers, Q1's
judge (LongMemEval's own prompt, `llama3.1:8b` as judge).

| arm | role | memory |
|---|---|---|
| `no_memory` | floor | the question only |
| `vector` | **baseline B** | top 10 turns by cosine, `nomic-embed-text` v1.5, every turn embedded (Q1's arm) |
| `oracle` | **ceiling C** | the gold turns, at most 10, same cut and format |
| `session_cover` | **under test (primary)** | the same cosine scores. Sessions are ranked by their best turn, then the best turn of each session is taken in that order, then the second-best of each, until 10 |
| `decompose` | under test (secondary) | `llama3.1:8b` writes up to 3 sub-queries; the ranked lists of the question and of each sub-query are merged round-robin, until 10 |

`session_cover` uses no model call and no information the vector arm lacks; it
changes only how the budget is spent. `decompose` costs one extra model call
per instance, which is counted.

Both are research code in `experiments/q2_lme_aggregation.py`. **Nothing in
`src/` changes.** Whether a winning arm becomes a product retrieval mode is a
separate decision.

## 4. Order (AGENTS.md 8d)

The three baselines run first on all 112 instances. The headroom is computed
and committed **before any answer from an arm under test**.

**Abandon** without running the arms under test if:

- H = C − B < **0.10**. Q1 measured 0.196 on its 17 multi-session
  instances; a bar at half of that keeps a real test if the fresh sample is
  harder or easier.
- `vector` or `no_memory` is within 0.05 of the oracle (8c).

## 5. Primary estimand and verdicts

**Δ = accuracy(`session_cover`) − accuracy(`vector`)**, pooled over 112
instances × 3 readers (336 paired units), 95% interval from a paired bootstrap
over instances (10,000 replicates).

| verdict | condition |
|---|---|
| **SUPERIOR** | CI lower bound > 0 **and** Δ ≥ H / 3 |
| **BETTER, BELOW THE SHARE BAR** | CI lower bound > 0, Δ < H / 3 |
| **INFERIOR** | CI upper bound < 0 |
| **INCONCLUSIVE** | otherwise |

The share bar is a third of the measured headroom (8a). It is higher than
Q1's quarter because this arm targets the gap directly: if it captures less
than a third of it, the gap is not mainly a budget-allocation problem.

`decompose` is reported against the same verdict table as a secondary, and it
does not change the primary verdict.

## 6. Checks on every run (8b)

- **Is any arm above the oracle for any reader?** Reported. The oracle has the
  same k, cut and format, so this can only come from the cut, from the reader's
  prior, or from non-gold turns that help (Q1 saw this for preference
  questions).
- **Session recall** (share of gold sessions with at least one gold turn shown)
  and **turn recall** for every arm. The mechanism predicts `session_cover` >
  `vector` on session recall. If accuracy rises without session recall rising,
  the explanation is not the one registered here.

## 7. Secondary, reported always

- Accuracy per reader and per fold; accuracy without the 12 abstention
  questions.
- `oracle − session_cover` (what is left).
- **Predictions, recorded now:** (1) `session_cover` raises session recall by
  at least 0.10 over `vector`; (2) the accuracy gain is less than the recall
  gain, because readers also fail at counting across sessions even with all the
  evidence (the oracle is far below 1.0 on this type); (3) `decompose` helps
  the 8B reader more than the 2B one, since it is the 8B model that writes the
  sub-queries, but not by enough to matter.
- Cost: calls, tokens and model-seconds per arm.

## 8. Known limitations

1. The judge is an 8B model, not GPT-4o.
2. The readers are small, quantized and CPU-run.
3. Multi-session only. A win here says nothing about the other types; Q1
   showed the vector arm already near the oracle on those.
4. k and the cut are fixed (Q1's operating point).
5. The model server runs at a context of 8,192 tokens (Q1's prompts fit well
   within it; the longest k = 10 prompt is under 4,000 tokens).

## 9. Cost estimate

112 instances × 5 arms × 3 readers × 2 calls (answer and judge) = 3,360 calls,
plus 112 sub-query calls. At Q1's measured rate, about 9–10 model-hours on 4
CPU threads, at $0 marginal cost.
