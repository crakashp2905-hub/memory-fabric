# Pre-registration — X7: X6b on real data. Is a memory note written by one model usable by another?

**Registered 2026-12-09, before any model call on the registered sample.** A
three-instance pilot outside the sample is not counted.

## 1. Why

[X6](../results/x6-cross-model-portability.md) (families) and
[X6b](../results/x6b-capacity-portability.md) (sizes) both found memory
**portable**, with D inside ±0.05. Both ran on DepotWorld, where a lesson is a
short statement about a planted fault, so neither says whether a model's note
about a **real conversation** reads as well to another model as to itself.

## 2. Design

- **Data:** LongMemEval `s`, SHA-256 `d6f21ea9…c442`. 60 non-abstention
  instances, stratified by type, in **5 folds of 12**
  (`lme_live.folds(tag="x7-lme-v1")`). Each fold is one seed.
- **Writing:** each of `gemma2:2b`, `qwen2.5:3b` and `llama3.1:8b` reads the
  instance's evidence turns (at most 10, each cut to 1,000 characters, in date
  order with dates) and writes a memory note of at most three sentences.
  **The writer never sees the question.** The prompt is fixed in
  `x7_lme_portability.WRITE`.
- **Reading:** each model answers the question from each writer's note, and
  from the raw evidence turns (the oracle column). That gives a 3 × 3 matrix
  plus an oracle column, 12 cells per instance.
- **Grading:** LongMemEval's own judge prompt, verbatim, on `llama3.1:8b`.

## 3. Estimand and verdicts: X6's, unchanged

The estimand is the diagonal interaction **D**, computed by
`x6_cross_model.diagonal_interaction` over the model-written columns only. The
95% interval comes from a bootstrap over instances (2,000 draws, RNG 7, as X6).

| verdict | condition |
|---|---|
| **NOT PORTABLE** | the 95% CI on D excludes zero **and** D ≥ 0.05 |
| **PORTABLE** | the 95% CI on D lies within **[−0.05, +0.05]** |
| **INCONCLUSIVE** | neither |

## 4. Checks (8b)

- **Is any cell above its reader's oracle?** The oracle is the evidence itself,
  under the same cut, so a note scoring above it means the note's compression
  helped the reader. As in X6, the oracle bounds factual availability, not
  usability. The primary verdict excludes the oracle column, and any such cell
  is reported.
- Judge agreement with the deterministic string check, as in Q1.

## 5. Secondary

- Reader and writer main effects. **Prediction, recorded now:** as in X6b,
  `llama3.1:8b` has the largest writer effect.
- **Note fidelity:** the share of each writer's notes that contain a short gold
  answer verbatim. This is the real-data analogue of X6's lesson correctness.
- **Note loss:** the oracle column minus the mean of the note columns, per
  reader. This is the cost of writing a memory down rather than keeping the
  evidence.

## 6. Limitations

1. The note is written from evidence the benchmark marked, so this measures how
   portable a note is, not whether the writer can find what to note.
2. Family and size are confounded, as in X6b.
3. The judge is an 8B model.
