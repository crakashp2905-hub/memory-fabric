# X8: a dated claim list does not keep the facts a free-text note drops

**Registration:** [prereg/x8-lme-claim-notes.md](../prereg/x8-lme-claim-notes.md).
Amendment 1 (a question-aware ceiling note) was committed before the first
registered row, after the pilot put `free` notes above the raw-evidence oracle.
**Harness:** `experiments/x8_lme_claim_notes.py`. Nothing in `src/` changed.
**Data:** LongMemEval `s`, 60 non-abstention instances outside X7's sample and
pilot, 5 folds (tag `x8-lme-v1`). The 3 pilot instances are not counted.
**Outputs:**
- [notes.jsonl](../../../research/results/x8-lme-claim-notes/notes.jsonl): 540 notes (60 × 3 writers × `free`, `claims`, `oracle_note`)
- [rows.jsonl](../../../research/results/x8-lme-claim-notes/rows.jsonl): 1,800 graded answers
- [headroom.json](../../../research/results/x8-lme-claim-notes/headroom.json): written before any `claims` note
- [analysis.json](../../../research/results/x8-lme-claim-notes/analysis.json): commit `62ce612c`

**Run:** 4,140 model calls, 839k prompt tokens, 92k completion tokens,
10.4 model-hours on 4 CPU threads, $0 marginal cost.

## Summary

| | result |
|---|---|
| **Primary: `claims` − `free`** | **INCONCLUSIVE, and close to zero.** +0.004 [−0.063, +0.069], 1.4% of headroom |
| Headroom H = C − B | 0.267 [0.204, 0.333], so proceed (gate 0.05) |
| 8c: does `free` max the metric? | no (0.461 against a ceiling of 0.728) |
| 8b: any arm above its reader's ceiling | **none** |
| Note cells correct where their own ceiling cell is not | `free` 15, `claims` 23 (of 540 each) |
| Portability of `free` | **PORTABLE**, D = +0.006 [−0.033, +0.046] (replicates X7) |
| Portability of `claims` | INCONCLUSIVE, D = +0.030 [−0.015, +0.074] |
| Judge agreement with string match | 0.826 on 1,050 checkable cells |

**The format is not what loses the fact.** Asking the writer for one dated line
per fact, with every value copied verbatim, produced longer notes (333 against
243 characters) that carry the asked-about answer no more often and answer no
better. All three registered predictions failed.

## Headroom (committed before any `claims` note)

| what the reader sees | accuracy |
|---|---|
| `free` note (baseline B) | 0.461 |
| `oracle_note` (same writer, told the question) | 0.539 |
| raw evidence turns | 0.611 |
| **ceiling C** (correct from either of the two above) | **0.728** |

## Accuracy

By reader (each cell averages the three writers):

| reader | `free` | `claims` | `oracle_note` | raw evidence | ceiling |
|---|---|---|---|---|---|
| llama3.1:8b | 0.472 | 0.500 | 0.456 | 0.700 | 0.761 |
| qwen2.5:3b | 0.472 | 0.433 | 0.622 | 0.533 | 0.717 |
| gemma2:2b | 0.439 | 0.461 | 0.539 | 0.600 | 0.706 |
| **all** | **0.461** | **0.465** | 0.539 | 0.611 | 0.728 |

By writer (each cell averages the three readers):

| writer | `free` | `claims` | change |
|---|---|---|---|
| llama3.1:8b | 0.511 | 0.550 | +0.039 |
| qwen2.5:3b | 0.378 | 0.411 | +0.033 |
| gemma2:2b | 0.494 | 0.433 | −0.061 |

## Registered predictions

1. **`claims` notes carry the short answer at least 0.15 more often. Failed.**
   On the 35 instances whose gold answer is short enough to check verbatim, the
   `claims` notes carry it 0.40–0.49 of the time against 0.43–0.54 for `free`.
   The list is no more faithful, so the registered mechanism is absent too.
2. **The 2B writer gains the most. Failed.** It is the only writer that lost
   (−0.061). The 8B writer gained most (+0.039), within noise.
3. **`claims` is PORTABLE. Not shown.** D = +0.030 [−0.015, +0.074] crosses the
   ±0.05 margin. The diagonal is strongest for llama3.1:8b reading its own
   list (0.633 against 0.417–0.450 from the other writers).

## Reading

- X7's loss is selection, not phrasing. Given a 160-token cap and no question,
  a small writer keeps about half of the facts that are later asked about,
  whether it writes prose or a list. A longer list fills the same cap with
  more lines but not with the right ones.
- The question-aware note closes only part of the gap (0.539, against 0.611 for
  the raw turns), and for the 8B reader it is worse than the free note. A
  condensed note is a lossy channel even when the writer knows what to keep.
- **Free-text notes stay portable on a fresh sample.** X7's margin result
  replicates with a narrower interval: D = +0.006 [−0.033, +0.046].

## What this means for the product

Nothing changes. The product stores excerpts with provenance, not
model-written notes, and this result is a further reason to keep it that way:
the raw turns beat every note format here by 0.07–0.15. A note format is not a
lever worth building on this evidence.

## Limitations

1. Notes are written from the gold evidence, so this measures whether a note
   keeps a fact it was given, not whether a writer finds it.
2. The judge is an 8B model (0.826 agreement with string match) and the
   readers are small.
3. The 160-token cap is shared with X7 so the two compare. A larger cap might
   favour the list format; that was not registered.
4. The fidelity check covers 35 of 60 instances (those with short answers).
