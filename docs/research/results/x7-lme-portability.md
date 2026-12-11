# X7: X6b on real data, cross-model note portability on LongMemEval. Portable, at the margin.

**Registration:** [prereg/x7-lme-portability.md](../prereg/x7-lme-portability.md)
**Harness:** `experiments/x7_lme_portability.py`, with D computed by
`x6_cross_model.diagonal_interaction`
**Data:** LongMemEval `s` (SHA-256 `d6f21ea9…a3442`), 60 non-abstention
instances split into 5 folds (tag `x7-lme-v1`). The 3 pilot instances are not
counted.
**Outputs:** [notes.jsonl](../../../research/results/x7-lme-portability/notes.jsonl) (180 notes),
[rows.jsonl](../../../research/results/x7-lme-portability/rows.jsonl) (720 graded answers),
[analysis.json](../../../research/results/x7-lme-portability/analysis.json)

## Verdict

**PORTABLE, exactly on the boundary of the margin.**

D, the diagonal interaction (does a reader do better with its *own* notes than
the matrix's main effects predict), is **+0.004 (1/270)**. Its 95% bootstrap
interval is **[−0.041, +0.050]**.

The registered rule is "the CI lies within [−0.05, +0.05]". The upper bound,
computed exactly in rational arithmetic, is **1/20 = 0.05**, which is inside
the closed interval. One more unfavourable bootstrap draw would have made it
INCONCLUSIVE.

The first analysis run reported INCONCLUSIVE. It compared
`0.050000000000000024 <= 0.05` in floating point, so rounding error, not the
data, decided the verdict. The harness now rounds the bounds to 9 decimal
places before comparing. The CI and the bootstrap draws are unchanged. This is
stated here because it changed the verdict, and a reader should know how thin
the margin is.

Own-memory bonus: +0.006. On real chat histories, **a note written by one of
these models serves another model as well as it serves its writer.** That
matches X6b on DepotWorld.

### Matrix (accuracy; rows are the reader, columns the writer; n = 60 per cell)

| reader ↓ / writer → | llama3.1:8b | qwen2.5:3b | gemma2:2b | evidence (oracle) |
|---|---|---|---|---|
| llama3.1:8b | **0.500** | 0.350 | 0.550 | 0.617 |
| qwen2.5:3b | 0.517 | **0.417** | 0.483 | 0.517 |
| gemma2:2b | 0.467 | 0.400 | **0.483** | 0.550 |

Writer main effects:

- gemma2:2b +0.043
- llama3.1:8b +0.032
- qwen2.5:3b −0.074

Reader main effects lie within ±0.013.

## Secondary

- **The registered prediction failed.** It said llama3.1:8b would have the
  largest writer effect. The 2B model's notes are as useful as the 8B's and
  slightly more so, though the difference is within noise. The 3B model's
  notes are the worst for every reader, including itself.
- **Note fidelity.** These are the 33 instances whose gold answer is short
  enough to check verbatim. The share of notes that contain the answer:
  - llama3.1:8b 0.48
  - qwen2.5:3b 0.48
  - gemma2:2b 0.45

  Because the note is written without seeing the question, about half of
  them drop the fact that is later asked about.
- **Note loss.** This is the oracle column minus the mean of the note columns,
  which measures the cost of keeping a 3-sentence note instead of the
  evidence:
  - llama3.1:8b 0.150
  - qwen2.5:3b 0.044
  - gemma2:2b 0.100

  Summaries lose facts, and the strongest reader loses the most by being
  given one. This supports keeping the source turns as provenance (AGENTS.md
  principle 2), not replacing them with notes.

## Checks

- **8b. Is any note cell above its reader's oracle?** No. The highest is
  qwen2.5:3b reading llama's notes, at 0.517, which ties its oracle.
- **Judge agreement with exact string match** (396 checkable answers):
  **0.813**. That is lower than in Q1 (0.892) and U1 (0.887). Notes paraphrase,
  so the judge accepts paraphrases that the string check rejects. Every cell
  uses the same judge.
- **Cost:** 1,620 local calls and about 2.9 model-hours.

## Limitations

1. The notes are written from evidence the benchmark marked as relevant, so this
   measures portability, not whether a model can find what is worth noting.
2. Model family and size are confounded, as in X6b.
3. The verdict sits on its margin. It is a weak PORTABLE: the evidence
   rules out a large own-memory bonus (above +0.05), but not a small one.
