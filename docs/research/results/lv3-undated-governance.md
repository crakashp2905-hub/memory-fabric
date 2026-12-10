# LV3: governed withdrawal without dates, and per-session ingest for F24

**Registration:** [prereg/lv3-undated-governance.md](../prereg/lv3-undated-governance.md).
Amendment 1 (one store set per history) was made for memory reasons before any
result was read.
**Harness:** `experiments/lv3_undated_governance.py`. Nothing in `src/` changed.
**Data:** LongMemEval `s`, using the same 67 knowledge-update histories and 5
folds as LV2.
**Outputs:**
- [rows.jsonl](../../../research/results/lv3-undated-governance/rows.jsonl): 804 graded answers
- [state.jsonl](../../../research/results/lv3-undated-governance/state.jsonl)
- [headroom.json](../../../research/results/lv3-undated-governance/headroom.json): written before any governed answer
- [analysis.json](../../../research/results/lv3-undated-governance/analysis.json): commit `069b7f59`

**Run:**
- 1,608 model calls, 751k prompt tokens, 4.2 model-hours, $0 marginal cost.
- The wall-clock run was interrupted twice:
  1. Out-of-memory kills of the shared-store layout. These are covered by amendment 1, and the partial rows were set aside unread.
  2. A container restart at about 10:11 UTC, during the arms phase. The harness resumed from its persisted state and rows. Every history's replay was already on disk, so nothing was replayed or answered twice.

## Summary

| | result |
|---|---|
| **Primary (a): governed − pooled, undated** | **INCONCLUSIVE.** +0.050 [−0.025, +0.124], which is 12.5% of headroom |
| **Primary (b): per-session ingest on flagged histories** | **RESTORES AVAILABILITY.** +0.621 [+0.455, +0.788] on 22 histories |
| Safety side of (b): screened turns shown | **0** in every store (zero tolerance, passes) |
| P1: withdrawn memory recalled | **0** |
| 8b: any arm above the oracle, any reader | **none** |
| `doctor` | 201 stores (67 × 3), 0 non-zero exits |
| Judge agreement with string match | 0.851 on 684 checkable cells |

**F24 now has a measured fix that does not touch the product.** Attributing transcript turns to one ingest identity per session raised accuracy on the 22 flagged histories from 0.136 to 0.758. The oracle is 0.818 on those histories, so this recovers 91% of the gap. No screened turn was ever shown.

**Removing dates did not turn withdrawal into an accuracy win.** The prediction that it would on unflagged histories was not confirmed.

## Headroom (committed before any governed answer)

| | accuracy |
|---|---|
| `oracle` (latest evidence turn only, undated) | 0.821 |
| `pooled` | 0.423 |
| **H** | **0.398** |

`pooled` is far from the oracle, so the 8c check passes and primary (a) proceeds. The headroom is larger than LV2's (0.274) mainly because of F24, which pulls `pooled` down too (see below).

## Accuracy by arm and reader

| arm | all readers | llama3.1:8b | qwen2.5:3b | gemma2:2b |
|---|---|---|---|---|
| `oracle` | 0.821 | 0.851 | 0.791 | 0.821 |
| `governed_ps` (per-session ingest, withdrawal) | **0.692** | 0.836 | 0.597 | 0.642 |
| `governed` (one ingest identity, withdrawal) | 0.473 | 0.567 | 0.403 | 0.448 |
| `pooled` (one ingest identity, no withdrawal) | 0.423 | 0.463 | 0.388 | 0.418 |

No arm is above the oracle for any reader.

## Primary (a): undated excerpts do not make withdrawal an accuracy win

Δa = governed − pooled = **+0.050 [−0.025, +0.124]**, which is 12.5% of H. The interval includes zero, so the verdict is **INCONCLUSIVE**.

On the 45 histories without a flagged turn (secondary), Δa = +0.052 [−0.059, +0.156]. The registered prediction was "positive on the unflagged histories", and it **was not confirmed**.

The exposure data rules out the obvious explanation:

| unflagged histories (45) | stale statement in top 10 | latest statement in top 10 | accuracy |
|---|---|---|---|
| `pooled` | **0.956** | 0.933 | 0.585 |
| `governed` | 0.000 | 0.933 | 0.637 |

- The pooled reader saw a superseded value in 96% of these histories, without a date and in rank order, and still lost only about 0.05 against the governed reader.
- The governed reader saw no stale value at all, and both are about 0.19 below the oracle.

On this data, then, the limit is not stale versions. It is the nine other excerpts that come with the latest one. The oracle shows one turn; the stores show ten.

LV2 concluded that dates let readers resolve versions. LV3 shows that even without dates, the stale version costs little: often the reader can tell which statement is the update from the text itself ("I switched to…", "now I…").

## Primary (b): per-session ingest restores the F24 histories

Each history whose ingest screen fired on at least one turn is counted below:

| 22 flagged histories | accuracy |
|---|---|
| `pooled` | 0.091 |
| `governed` | 0.136 |
| `governed_ps` | **0.758** |
| `oracle` | 0.818 |

Δb = governed_ps − governed = **+0.621 [+0.455, +0.788]**, so the verdict is **RESTORES AVAILABILITY**. The prediction ("a large Δb") holds.

On the 45 unflagged histories, `governed_ps` − `governed` = +0.022 [0.000, +0.052], which is within noise as predicted. There, the two stores differ only in writer names.

**`pooled` is hit too.** LV2 only measured F24 on `governed`. LV3 shows that a store with no withdrawal at all scores 0.091 on these histories. The withholding comes from the product's hostile-source screen (T2b), not from withdrawal. That is the right behaviour for a hostile source, and the wrong blast radius when one identity writes a whole transcript.

**Safety side.**
- 35 turns in 22 histories were screened at ingest. Every store screened the same turns.
- None of them was shown by any store.
- No recall returned a withdrawn memory.
- Narrowing the identity to a session narrowed what was withheld. It did not let flagged content through.

## What this means for the product

- **F24 fix option 1** (from the [LV2 result](lv2-live-real.md)) now has evidence: per-session ingest identities.
  - Integrations can already do it at this commit, with no product change: name the writer per session when importing transcripts.
  - Adopting it as the default in the importer is a product decision. It is deliberately left out of this research module.
- **Withdrawal of superseded statements** has now failed to show an accuracy effect twice: with dates (LV2) and without (LV3). It remains justified by P1 and P3, which concern what an agent may act on. It is not justified by answer accuracy on this benchmark.

## Limitations

1. The withdrawal signal is the benchmark's evidence labels, standing in for a reviewer (as in LV2).
2. These are the same 67 histories as LV2. This is a new condition on them, not a replication.
3. The flagged subset is 22 histories. Δb's interval is wide but far from zero.
4. Per-session identities narrow the blast radius. They do not decide whether role-play prompts should be flagged at all (the second F24 option).
