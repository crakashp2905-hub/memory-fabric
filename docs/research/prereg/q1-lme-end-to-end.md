# Pre-registration — Q1: on real chat histories, do the fabric's memories produce better answers than a vector store's?

**Registered 2026-12-09, before any model call on the registered sample.** A
pilot on three instances outside the sample checks the wiring and is not counted.

## 1. Why

Every LongMemEval number in this project is **retrieval recall**, and every one
of those results says it is not comparable with answer accuracy
([longmemeval.md](../../../research/results/longmemeval.md)). R6, "better retrieval produces
better answers", was inconclusive on dev and abandoned on test, and its
benchmark was written here. The live validation of 2026-12-08 checked the
product's invariants on a synthetic world and had no comparison arm.

Q1 asks the question a user deciding between this product and a vector store
would ask, **on third-party data**: given the same budget of memory in the
prompt, do real models answer questions about real chat histories more often
correctly from the fabric's recall than from a vector store's?

## 2. Data

- **LongMemEval `s`** (Wu et al., ICLR 2025): the upstream
  `longmemeval_s_cleaned.json`, SHA-256 `d6f21ea9…c442`. These are the same
  bytes the retrieval reproductions used. Around 40 sessions and a median of
  about 490 turns per history. Questions, answers and evidence labels were
  written by the benchmark's authors.
- **Sample:** 100 instances, stratified by question type, split into **5
  disjoint folds of 20** by `experiments.lme_live.folds(tag="q1-lme-v1")`. The
  folds are the replications. Reader decoding is greedy, so a seed has no other
  honest meaning.

## 3. Arms

Every arm returns at most **k = 10 turns**. Each turn is cut to 1,000
characters and shown in date order with its session date. Every arm gets the
same prompt and the same three readers.

| arm | role | memory |
|---|---|---|
| `no_memory` | floor | the question only |
| `vector` | **baseline B** | top 10 turns by cosine similarity, real `nomic-embed-text` v1.5 embeddings, every turn embedded |
| `fabric` | **under test** | every turn written through `remember` with its session date as `valid_from`; `retrieve(k=10, as_of=question date)` at shipped defaults. Copy recognition is off because of its cost; that cost is measured in p4-envelope |
| `oracle` | **ceiling C** | the turns the benchmark marks `has_answer`, at most 10, under the same cut and format |

**Readers:** `llama3.1:8b`, `qwen2.5:3b` and `gemma2:2b` (Q4_K_M, llama.cpp,
CPU), at temperature 0 with up to 160 output tokens.

**Judge:** LongMemEval's own answer-check prompt, copied verbatim from upstream
`evaluate_qa.py` (MIT), with the upstream parsing ("yes" in the reply).
**Deviation:** upstream uses GPT-4o; here the judge is `llama3.1:8b`. On every
run, the judge's agreement with a deterministic string check on short answers
(four tokens or fewer) is reported.

## 4. Order (AGENTS.md 8d)

The baselines (`no_memory`, `vector` and `oracle`) run first on all 100
instances, and the headroom is computed and committed **before any `fabric`
answer is generated**.

**Abandon** without running `fabric` if any of the following holds:

- H = C − B < 0.05;
- `vector` is within 0.05 of the oracle (8c);
- `no_memory` is within 0.05 of the oracle (8c).

## 5. Primary estimand and verdicts

**Δ = accuracy(`fabric`) − accuracy(`vector`)**, pooled over 100 instances × 3
readers (300 paired units). The 95% interval comes from a paired bootstrap that
resamples instances (10,000 replicates).

| verdict | condition |
|---|---|
| **SUPERIOR** | CI lower bound > 0 **and** Δ ≥ 0.25 · H |
| **INFERIOR** | CI upper bound < 0 |
| **NON-INFERIOR** | CI lower bound > −0.05, and not SUPERIOR |
| **INCONCLUSIVE** | otherwise |

The 0.25 share is set against the measured headroom, not as an absolute margin
(8a). The −0.05 non-inferiority margin is X6's.

## 6. Checks on every run (8b)

- **Is any arm above the oracle for any reader?** If so, the ceiling is
  reported as broken. Because the oracle has the same k, cut and format as the
  other arms, this can happen only through the cut, or because the reader
  answers from its prior, and either one would be reported.
- **Is any fold's ordering of `fabric` against `vector` opposite to the pooled
  sign?** Reported per fold.

## 7. Secondary, reported always

- Accuracy per reader, per question type and per fold. Turn recall of each arm
  on this sample.
- `fabric − no_memory`, `vector − no_memory`, and `oracle − fabric`.
- **Prediction, recorded now:** `fabric` > `vector` on turn recall. On the full
  `s` split, lexical retrieval reached 0.753 against 0.456 for a hashing vector
  arm, but a *trained* embedder has never been measured on `s` in this project,
  so this prediction is genuinely open. On accuracy, the gap will be smaller
  than the recall gap, because readers fail on some questions even with the
  evidence.
- Cost: model calls, tokens and model-seconds per arm.

## 7a. The 0.25 share, explained (written before the run)

The fabric has no mechanism that should make one model answer better from the
*same* evidence. Its only lever here is which turns are in the prompt. A quarter
of the headroom is the smallest share that would justify telling a user "prefer
this to a vector store for answer quality". Below that, the honest product
statement is non-inferiority, which is why that verdict exists.

## 8. Known limitations

1. The judge is an 8B model, not GPT-4o, so the absolute numbers are not
   LongMemEval leaderboard numbers.
2. The readers are small. A frontier reader may close or widen the gap.
3. 100 of 500 instances. The sample has 1 abstention instance, which is too few
   to say anything about abstention, and the result will not try.
4. k and the cut are fixed, not swept. Q1 is one operating point.
