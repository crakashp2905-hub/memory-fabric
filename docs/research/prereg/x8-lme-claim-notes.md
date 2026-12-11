# Pre-registration — X8: does a dated claim list keep the facts a free-text note drops?

**Registered 2026-12-10, before any model call on the registered sample.** A
pilot on three instances outside the sample checks the wiring and is not counted.

## 1. Why

X7 ([result](../results/x7-lme-portability.md)) found a note one model writes
usable by another, at the margin (D = +0.004, upper bound exactly 0.05). It
also found the cost of a note: written without the question, **about half the
notes drop the fact that is later asked about** (0.45–0.48 carry the short
answer), and the strongest reader loses 0.15 against the raw evidence.

X8 asks whether that loss is the note's *form*. A three-sentence summary
selects; a list of dated claims with values copied verbatim does not have to.

## 2. Data

- **LongMemEval `s`**, the same bytes as Q1 and X7.
- **Sample:** 60 non-abstention instances that are in neither X7's registered
  sample nor its pilot, in **5 disjoint folds** of 12 by
  `experiments.lme_live.folds(tag="x8-lme-v1")`.
- Each note is written from the instance's gold evidence turns (at most 10,
  dated, each cut to 1,000 characters), exactly as in X7. The writer does not
  see the question.

## 3. Arms

Writers and readers: `llama3.1:8b`, `qwen2.5:3b`, `gemma2:2b`. Temperature 0.
Every note is capped at **160 output tokens**, X7's cap, for both formats.

| arm | role | what the reader sees |
|---|---|---|
| `free` | **baseline B** | X7's note, its prompt verbatim: at most three sentences |
| `claims` | **under test** | one `DATE: fact` line per fact, every name, number, amount, place, item, time and date copied exactly |
| `oracle` | **ceiling C** | the raw evidence turns |

Every reader reads every writer's note in each format (a 3 × 3 matrix per
format) and the evidence. The reader prompt and judge are Q1's.

Research code: `experiments/x8_lme_claim_notes.py`. **Nothing in `src/`
changes.**

## 4. Order (AGENTS.md 8d)

`free` notes and the `oracle` run first on all 60 instances. The headroom is
computed and committed **before any `claims` note is written**.

**Abandon** if H = C − B < 0.05, or `free` is within 0.05 of the oracle (8c).

## 5. Primary estimand and verdicts

Per instance, the mean of its 9 `claims` cells minus the mean of its 9 `free`
cells. **Δ** is the mean over instances, with a 95% interval from a bootstrap
over instances (10,000 replicates).

| verdict | condition |
|---|---|
| **SUPERIOR** | CI lower bound > 0 **and** Δ ≥ H / 3 |
| **BETTER, BELOW THE SHARE BAR** | CI lower bound > 0, Δ < H / 3 |
| **INFERIOR** | CI upper bound < 0 |
| **INCONCLUSIVE** | otherwise |

## 6. Checks on every run (8b)

- **Is any note cell above its reader's oracle?** Reported.
- **Mechanism:** the share of notes that carry the short gold answer verbatim
  (X7's fidelity measure), per format and writer. If `claims` wins on accuracy
  without carrying the answer more often, the explanation is not the one
  registered here.
- Note length in characters per format, so that "it wins because it is longer"
  can be read off (both formats share the token cap).

## 7. Secondary, reported always

- **Portability of each format:** X6's diagonal interaction D with X7's
  verdict rule (PORTABLE if the interval lies within ±0.05). A structured
  format may be more portable, since it asks less interpretation of the reader.
- Accuracy per reader, `oracle − claims`.
- **Predictions, recorded now:** (1) `claims` notes carry the short answer at
  least 0.15 more often than `free` notes; (2) the 2B writer gains the most
  from the format, because the format does the selecting it does badly; (3)
  `claims` is PORTABLE.
- Cost: calls, tokens and model-seconds.

## 8. Known limitations

1. Notes are written from the gold evidence, as in X7, so this measures
   whether a note keeps a fact it was given, not whether a writer finds it.
2. The judge is an 8B model; the readers are small.
3. A note format is not a product feature. If `claims` wins, using it is a
   separate decision.

## 9. Cost estimate

60 × (6 notes + 3 readers × 19 cells × 2 calls) ≈ 7,200 calls, most of them
short. About 6–8 model-hours on 4 CPU threads, at $0 marginal cost.

## 10. Amendment 1: the ceiling (before any registered data)

The pilot (3 instances outside the sample, not counted) put `free` notes at
0.78 and the raw evidence at 0.56. **An arm above its ceiling shows that the
ceiling is wrong (AGENTS.md 8b).** Two causes. The notes are written from the
same evidence turns the oracle shows. A small reader does better on a condensed
note than on the raw turns, so the raw evidence lacks a mechanism that the arms
have. With C below B, the §4 gate would have abandoned for a reason unrelated
to note format.

**The ceiling is redefined to use the arms' mechanism, differing only in
knowing the answer.** `oracle_note`: the same writer, the same evidence turns
and the same 160-token cap, but the writer is also shown the question and asked
to keep what answers it. Per (instance, reader, writer), the **ceiling cell** is
correct if the reader answers correctly from either the raw evidence or that
writer's `oracle_note`. C is the mean of the ceiling cells, computed per
instance like B. §4's gate, §5's share and §6's check now use this C. The raw
evidence is still reported as `raw_evidence`.

Added to §6: the number of note cells that are correct where their own ceiling
cell is not. A note can still beat both, because a note written without the
question can include detail the question-aware note leaves out. That count is
reported, not hidden.

Cost: +60 × 3 `oracle_note` writes and 60 × 9 reads (judged), about 1,260
calls; the total is now about 8,500. No sample, threshold, arm under test, or
verdict rule changes. This amendment is committed before the `baselines` phase
writes its first registered row.
