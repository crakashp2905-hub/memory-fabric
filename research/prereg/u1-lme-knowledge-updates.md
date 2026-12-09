# Pre-registration — U1: H4c on real data. When a user's fact changed, does keeping both versions help?

**Registered 2026-12-09, before any model call on the registered sample.** A
pilot on three instances is excluded from the sample and not counted.

## 1. Why

[H4c](../results/h4c-live-retest.md) was supported on a **planted** world. A
reader that could test was right 0.650 of the time when the dissenting memory
was preserved, against 0.072 when it was collapsed. The disagreement, the
action set and the free truthful test were all constructed for that
experiment. U1 asks the same question where nothing is planted. In
LongMemEval's knowledge-update questions, a user stated a fact on one date and
a different value later, and the benchmark's authors marked both turns as
evidence. The new value is right, and the old one is what a store that keeps
the first write would still hold.

## 2. Data

LongMemEval `s`, SHA-256 `d6f21ea9…c442`. All **70** knowledge-update instances
with at least two evidence turns, all of them on different dates. The first
three are the pilot. The other **67** are split into **5 folds** by
`lme_live.folds(tag="u1-lme-v1")`.

## 3. Arms

| arm | the reader sees | role |
|---|---|---|
| `no_memory` | the question only | floor |
| `collapse` | the earliest version only | **baseline B**: a store that keeps the incumbent, H4c's `collapse` |
| `undated` | every version, shuffled per instance by a seeded RNG, without dates | H4c's `keep_unmarked`: kept, but with no validity time |
| `preserve` | every version in date order with session dates | **under test**: the fabric's `valid_from` |
| `latest` | the latest version only | **ceiling C**: last-write-wins, correct on this data by construction |

Every turn is cut to 1,000 characters. The readers are `llama3.1:8b`,
`qwen2.5:3b` and `gemma2:2b` at temperature 0. The judge is LongMemEval's own
knowledge-update prompt, verbatim, run on `llama3.1:8b` (the same deviation and
agreement check as Q1).

## 4. Primary: H4c's thresholds, unchanged

H = C − B. **SUPPORTED** if all of the following hold:

- `preserve − collapse` ≥ **0.50 · H**, pooled;
- the paired 95% bootstrap interval (resampling instances) lies above zero;
- `preserve > collapse` for **at least 2 of 3** readers.

**ABANDONED** if H ≤ 0.05. **NOT SUPPORTED** if the interval's upper bound is
below 0.50 · H. **INCONCLUSIVE** otherwise.

## 5. The ceiling, stated honestly (8a, 8b, 8c)

`latest` is the ceiling on this data **because the later value is always the
right one**. That is also why last-write-wins is a strong baseline here, and
why U1 cannot show that preserving beats it. A world where the later write is
wrong, such as poisoning or a mistaken correction, would favour preserving, and
this data contains none. So, reported always:

- **`preserve − latest`**, with a non-inferiority reading at −0.05. Does keeping
  the history cost anything against simply keeping the newest value?
- **Is any arm above `latest` for any reader** (8b)?
- **Is `undated` or `no_memory` within 0.05 of the ceiling** (8c)? If so, the
  primary is reported as uninformative about dates.

## 6. Secondary

- **`preserve − undated`**, pooled and per reader: whether the validity time
  does the work. This is the analogue of H4c's "the contested mark adds
  nothing", and it is reported either way.
- `collapse − no_memory` and `preserve − no_memory`.
- **Prediction, recorded now:** `collapse` is below `no_memory`, as in H4c (a
  stale memory is worse than none), and `preserve − undated` is positive
  because, unlike H4c's mark, dates carry the information needed to pick the
  right version.

## 7. Limitations

1. The evidence is given, not retrieved. Retrieval of these turns from a full
   history is Q1's question.
2. Two versions per fact, almost always. H4c's limitation about many dissenters
   still applies.
3. The judge is an 8B model.
