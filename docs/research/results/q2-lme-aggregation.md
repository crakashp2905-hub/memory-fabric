# Q2: spreading the retrieval budget across sessions does not close the multi-session gap

**Registration:** [prereg/q2-lme-aggregation.md](../prereg/q2-lme-aggregation.md).
No amendments.
**Harness:** `experiments/q2_lme_aggregation.py`. Nothing in `src/` changed.
**Data:** LongMemEval `s`, every `multi-session` instance outside Q1's sample
and pilot: 112 registered instances in 5 folds (tag `q2-lme-v1`), 12 of them
abstention questions. The 3 pilot instances are not counted. No unused
multi-session instance remains in `s` after this run.
**Outputs:**
- [rows.jsonl](../../../research/results/q2-lme-aggregation/rows.jsonl): 1,680 graded answers (112 × 5 arms × 3 readers)
- [headroom.json](../../../research/results/q2-lme-aggregation/headroom.json): committed in `287bb320`, before any arm under test was analysed
- [analysis.json](../../../research/results/q2-lme-aggregation/analysis.json): computed at commit `287bb320`

**Run:** 3,360 answer and judge calls, 112 sub-query calls (`decompose`) and
2,324 embedding calls; 2.1M prompt tokens to the readers and judge (12.4M with
the embeddings), 60k completion tokens, 14.5 model-hours on 4 CPU threads,
$0 marginal cost.

## Summary

| | result |
|---|---|
| **Primary: `session_cover` − `vector`** | **INCONCLUSIVE, leaning worse.** −0.036 [−0.092, +0.024], −22% of headroom |
| Secondary: `decompose` − `vector` | INCONCLUSIVE. +0.027 [−0.024, +0.080], 17% of headroom |
| Headroom H = C − B | 0.161 [0.092, 0.229], so proceed (gate 0.10) |
| 8c: does a baseline max the metric? | no (`vector` 0.402, `no_memory` 0.071, oracle 0.563) |
| 8b: any arm above the oracle, any reader | **none** |
| Session recall, `vector` → `session_cover` | **0.829 → 0.563** (registered prediction: +0.10) |
| Judge agreement with string match | 0.815 on 1,350 checkable cells |

**The mechanism went the wrong way.** `session_cover` was meant to raise how
many gold sessions the reader sees. It lowered it by 0.27, and accuracy fell
with it. The gap to the oracle is real (Q1's 0.196 replicates as 0.161 on fresh
instances), but taking one turn from each of ten sessions is not how to close
it.

## Headroom (committed before any arm under test)

| arm | accuracy | without abstention |
|---|---|---|
| `no_memory` (floor) | 0.071 | 0.067 |
| `vector` (baseline B) | 0.402 | 0.420 |
| `oracle` (ceiling C) | 0.563 | 0.617 |

## Accuracy

| reader | `no_memory` | `vector` | `session_cover` | `decompose` | `oracle` |
|---|---|---|---|---|---|
| llama3.1:8b | 0.027 | 0.455 | 0.393 | 0.518 | 0.652 |
| qwen2.5:3b | 0.134 | 0.339 | 0.330 | 0.330 | 0.500 |
| gemma2:2b | 0.054 | 0.411 | 0.375 | 0.438 | 0.536 |
| **all** | 0.071 | **0.402** | **0.366** | **0.429** | 0.563 |
| without abstention | 0.067 | 0.420 | 0.380 | 0.443 | 0.617 |

Differences from `vector`, per reader, with 95% intervals:

| reader | `session_cover` | `decompose` |
|---|---|---|
| llama3.1:8b | −0.063 [−0.161, +0.036] | +0.063 [−0.018, +0.143] |
| qwen2.5:3b | −0.009 [−0.098, +0.080] | −0.009 [−0.098, +0.080] |
| gemma2:2b | −0.036 [−0.143, +0.063] | +0.027 [−0.071, +0.125] |

By fold, `session_cover` is below `vector` in four of five folds; `decompose`
is above it in three. What is left between each arm and the oracle:
`session_cover` 0.196 [0.119, 0.274], `decompose` 0.134 [0.063, 0.205].

## Recall (registered check, section 6)

| arm | turn recall | session recall |
|---|---|---|
| `vector` | 0.815 | 0.829 |
| `session_cover` | 0.551 | 0.563 |
| `decompose` | 0.743 | 0.754 |
| `oracle` | 1.000 | 1.000 |

Recall is averaged per instance. Accuracy moves with session recall in every
arm, so the registered explanation (the reader needs the gold sessions in
view) is not contradicted; only the arm built on it failed to deliver them.

## Why `session_cover` lost recall

This diagnosis was made after the run. It uses the cached embeddings only, no
model call, and it was not registered.

| over the 253 gold sessions of the 112 instances | `vector` | `session_cover` |
|---|---|---|
| distinct sessions in the top 10 (mean per instance) | 3.7 | 10.0 |
| most turns taken from one session (mean) | 5.1 | 1.0 |
| gold sessions in which **any** turn is shown | — | 0.984 |
| gold sessions in which a **gold** turn is shown | 0.787 | 0.534 |

The registered premise holds: the vector top 10 does concentrate, taking about
five of its ten turns from one session. And spreading the budget does reach the
right sessions, 98% of them. But a session averages 10.4 turns, and the
single best-scoring turn of a gold session is the gold turn only 53% of the
time; often it is the assistant's reply next to it. One turn per session
lands in the right conversation and shows the wrong line of it.

## Registered predictions

1. **`session_cover` raises session recall by at least 0.10. Failed.** It
   fell by 0.27.
2. **The accuracy gain is smaller than the recall gain. Not testable as
   written**, since neither rose. Accuracy fell by 0.036 while session recall
   fell by 0.27, which is consistent with the reasoning behind the
   prediction: readers miss much of what the evidence would give them (the
   oracle is at 0.563).
3. **`decompose` helps the 8B reader more than the 2B one, but not by enough
   to matter. Held.** llama3.1:8b +0.063, gemma2:2b +0.027, qwen2.5:3b −0.009,
   and the pooled result is INCONCLUSIVE.

## Reading

- **The multi-session gap is real and replicates.** On fresh instances the
  oracle is 0.161 above the cosine top 10, against Q1's 0.196. It is the
  largest gap Q1 found, and it is still open.
- **It is a within-session selection problem as much as a budget problem.**
  The vector arm already reaches 83% of gold sessions; a selector that
  guarantees a session but then picks its turn by the same cosine score gives
  away more than it gains.
- `decompose` is the only arm pointing the right way (+0.027, 17% of H) and the
  8B reader gains most from it, but its interval includes zero and its recall
  is below `vector`'s. On this evidence it is not worth an extra model call per
  question.

## What this means for the product

Nothing changes. The product's retrieval stays as it is: neither arm beat the
baseline it would replace, and `session_cover` was worse on every reader. A
follow-up would have to choose turns within a session differently (for
example, a user turn together with its reply, or two turns per session), and it
needs a fresh sample. LongMemEval `s` has no unused multi-session instances
left, so that test would have to use `m` or another dataset.

## Limitations

1. The judge is an 8B model (0.815 agreement with string match on checkable
   cells), not GPT-4o.
2. The readers are small, quantized and CPU-run; the oracle tops out at 0.563.
3. Multi-session questions only.
4. k = 10 and the 1,000-character cut are fixed (Q1's operating point). The
   oracle shows 2.4 turns on average, fewer than the arms.
5. The diagnosis of `session_cover` above is exploratory and was not
   registered.
