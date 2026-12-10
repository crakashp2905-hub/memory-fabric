# Q1 — end-to-end QA on LongMemEval `s`: abandoned at the headroom gate

**Registration:** [prereg/q1-lme-end-to-end.md](../prereg/q1-lme-end-to-end.md)
**Harness:** `experiments/q1_lme_qa.py`, `experiments/lme_live.py`
**Data:** LongMemEval `longmemeval_s_cleaned.json`, SHA-256 `d6f21ea9…a3442`;
100 instances stratified by type into 5 disjoint folds (tag `q1-lme-v1`).
**Readers:** llama3.1:8b, qwen2.5:3b, gemma2:2b (local, Q4_K_M GGUF).
**Judge:** LongMemEval's own judge prompt, run by llama3.1:8b.
**Rows:** [q1-lme-end-to-end/rows.jsonl](../../../research/results/q1-lme-end-to-end/rows.jsonl) (900 rows).
**Analysis:** [headroom.json](../../../research/results/q1-lme-end-to-end/headroom.json) and
[analysis.json](../../../research/results/q1-lme-end-to-end/analysis.json), both produced at commit `d199f3e1`.

## Verdict

**ABANDONED. Degenerate headroom (8a and 8c).** The `fabric` arm was not run.

The registration runs the baselines first and abandons if `vector` is within
0.05 of the oracle. It is: the oracle shows only the gold evidence turns,
under the same k, cut and format as the vector arm. The vector store (nomic
embeddings, top-10 turns by cosine) reaches 0.583 accuracy. The oracle
reaches 0.623.

**H = 0.040.** A memory system that beats the vector store by a quarter of
that (+0.010) on 300 graded answers is not distinguishable from noise. A
system that matches the oracle still could not pass the margin with a CI above
zero. The paired bootstrap on oracle − vector is +0.040 [−0.023, +0.107], so
the ceiling itself is not distinguishable from the baseline.

So on this benchmark, with these readers, **the answer-accuracy question
cannot be asked**. Better retrieval has almost nothing left to give. The
bottleneck is the reader: given *only* the right evidence, the 8B model
answers 66% correctly and the 2B model 58%.

| Arm | Pooled | llama3.1:8b | qwen2.5:3b | gemma2:2b | Gold-turn recall |
|---|---|---|---|---|---|
| `no_memory` | 0.050 | 0.06 | 0.07 | 0.02 | 0.00 |
| `vector` | 0.583 | 0.61 | 0.56 | 0.58 | 0.87 |
| `oracle` | 0.623 | 0.66 | 0.63 | 0.58 | 1.00 |

`vector − no_memory` = +0.533 [+0.457, +0.610]. Memory matters, but a plain
vector store already captures **93%** of what the oracle can give
(0.533 / 0.573). That is the same share that H2's naive baseline captured
(AGENTS.md 8a).

### By question type (pooled over readers, n = 51 graded answers per type except single-session-user = 36)

| Type | no_memory | vector | oracle |
|---|---|---|---|
| knowledge-update | 0.000 | 0.843 | 0.843 |
| multi-session | 0.137 | 0.392 | **0.588** |
| single-session-assistant | 0.137 | 0.863 | 0.863 |
| single-session-preference | 0.020 | 0.078 | 0.039 |
| single-session-user | 0.000 | 0.833 | 0.917 |
| temporal-reasoning | 0.000 | 0.500 | 0.500 |

The only real gap is **multi-session** (+0.196). There, the evidence is
spread over up to six sessions, and a cosine top-10 misses some of it.
The pilot had already shown the fabric missing the same kind of question.
A registration aimed at multi-session aggregation alone would have headroom.
This one, pooled over types, does not. Writing that registration now, after
seeing these numbers, would be choosing the subset by its result. Any
follow-up must use fresh instances.

## Checks (8b)

- **Is any arm above the oracle?** Pooled per reader, no: gemma2:2b ties at
  0.58. In two sub-cells the vector arm is above it: single-session-preference
  (0.078 vs 0.039, which is 4 vs 2 answers of 51) and fold 0 (0.717 vs 0.633).
  In 29 of 300 (question, reader) pairs the vector arm was right and the oracle
  wrong.
  - The registration (§6) names the two ways this can happen: the reader
    answering from extra non-gold context, or the 1,000-character cut.
  - Preference questions are graded against a rubric of what the user would
    like, and surrounding turns carry that taste. So "gold turns only" is not
    a perfect ceiling for that type.
  - This is reported, not repaired. Repairing it would raise C and so H, and
    it is the kind of post-hoc change 8d forbids.
- **8c, degenerate baselines:** `vector` maxes the metric to within 0.05 →
  **true**. `no_memory` → false.
- **Judge agreement with exact string match** (answers of ≤ 4 tokens, 567
  checkable): **0.892**. In 47 cases the judge said yes where the string did
  not match; in 14 the judge said no where it did. The judge is an 8B model,
  not GPT-4o, so the absolute numbers are not leaderboard numbers. The
  comparison between arms is unaffected, since every arm used the same judge.

## Cost

900 answers + 900 judgements = 1,800 local model calls, 783k prompt tokens,
29.7k completion tokens, about 5.0 model-hours on 4 CPU threads, at $0
marginal cost. The embedding cache holds the nomic vectors of every turn in
the 100 haystacks.

## Incidents

- **Container restart, about 25 minutes into the baselines.** The model server
  and the run both stopped.
  - Rows are appended as each answer is graded. The 33 rows already written,
    and the embedding cache, were checked and were intact.
  - The server was restarted and the run resumed with the same command. The
    harness skips any (qid, arm, reader) it already holds, so no answer was
    generated twice and none was lost.
  - The restart is visible in the row timestamps.

## What this means for the product claim

The product does **not** claim better QA accuracy than a vector store. The
evidence here is that, on LongMemEval `s` with small readers, *no* memory
system could demonstrate that. The ceiling is 4 points above a plain vector
store, and the CI on that gap crosses zero. The fabric's measured advantages
stay where they were measured:

- governance (P1–P5);
- contradiction handling;
- tenant isolation;
- the F23 finding below.

Answer accuracy is not one of them.

The F23 cross-tenant withholding bug was found while preparing the LV2 arm on
these same histories (see [docs/SECURITY_REVIEW.md](../../SECURITY_REVIEW.md) §6).
It would have made the fabric arm here recall nothing for any user whose
history contained a screened prompt injection.
