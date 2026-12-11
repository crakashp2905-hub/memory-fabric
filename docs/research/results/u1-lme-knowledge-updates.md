# U1: H4c on real data (LongMemEval knowledge updates). Supported.

**Registration:** [prereg/u1-lme-knowledge-updates.md](../prereg/u1-lme-knowledge-updates.md)
**Harness:** `experiments/u1_lme_updates.py`, `experiments/lme_live.py`
**Data:** LongMemEval `s` (SHA-256 `d6f21ea9…a3442`). The sample is the 67
knowledge-update instances with at least two dated evidence turns, split into
5 folds (tag `u1-lme-v1`). The 3 pilot instances are not counted.
**Readers:** llama3.1:8b, qwen2.5:3b and gemma2:2b. **Judge:** LongMemEval's
knowledge-update prompt, run by llama3.1:8b.
**Outputs:** [rows.jsonl](../../../research/results/u1-lme-knowledge-updates/rows.jsonl) (1,005 rows) and
[analysis.json](../../../research/results/u1-lme-knowledge-updates/analysis.json) (commit `1fe83504`).

## Verdict

**SUPPORTED.** Every registered condition holds.

| condition | required | measured |
|---|---|---|
| `preserve − collapse`, pooled | ≥ 0.50 · H = 0.333 | **+0.607** [+0.508, +0.707] |
| share of headroom | ≥ 0.50 | **0.91** |
| paired 95% CI above zero | yes | yes |
| readers with `preserve > collapse` | ≥ 2 of 3 | **3 of 3** |

H = `latest` − `collapse` = 0.826 − 0.159 = **0.667**.

| arm | pooled | llama3.1:8b | qwen2.5:3b | gemma2:2b |
|---|---|---|---|---|
| `no_memory` | 0.015 | 0.015 | 0.030 | 0.000 |
| `collapse` (earliest version only) | 0.159 | 0.164 | 0.149 | 0.164 |
| `undated` (all versions, shuffled, no dates) | 0.582 | 0.687 | 0.508 | 0.552 |
| **`preserve`** (all versions, dated, in order) | **0.766** | 0.746 | 0.761 | 0.791 |
| `latest` (ceiling) | 0.826 | 0.836 | 0.806 | 0.836 |

Each cell is n = 67, and each pooled value is n = 201.

Per-reader `preserve − collapse` (paired 95% CI):

- llama3.1:8b: +0.582 [+0.463, +0.702]
- qwen2.5:3b: +0.612 [+0.463, +0.746]
- gemma2:2b: +0.627 [+0.493, +0.746]

On a planted world, H4c measured +0.578 for this difference. On real user
histories, where nothing was planted, it is +0.607.

## Secondary

- **Dates do the work. `preserve − undated` = +0.184 [+0.124, +0.249].**
  - It is clearly positive for qwen2.5:3b (+0.254) and gemma2:2b (+0.239).
  - For llama3.1:8b it is +0.060 [−0.060, +0.179]. The 8B model often
    resolves the order from the content itself, without dates.
  - This matches what was predicted. It is also the opposite of H4c's
    finding that the contested mark added nothing: a mark says *that*
    versions disagree, while a validity time says *which one is current*.
- **Keeping history against keeping only the newest value:**
  `preserve − latest` = −0.060 [−0.149, +0.035].
  - Non-inferiority at −0.05 is **not** shown, because the lower bound is
    −0.149.
  - On this data, last-write-wins is correct by construction (§5 of the
    registration), and showing both versions sometimes leads a reader to
    the older one.
  - The point estimate is a 6-point cost. The interval includes zero, so
    the cost is not established either.
  - What preserving buys, robustness when the later write is the wrong one
    (poisoning, a mistaken correction), cannot be tested on this data.
  - The honest product statement is the one in the table: preserve with
    dates is far better than keeping the first write, close to but not
    shown equal to keeping only the last, and it keeps the history that
    last-write-wins throws away.
- **The prediction that `collapse` would score below `no_memory` failed.**
  `collapse − no_memory` = +0.144 [+0.075, +0.219].
  - H4c's world penalised acting on a stale memory. A stale answer here is
    simply graded wrong.
  - Some old values are still accepted, for example where the question asks
    for a count and the update did not change it.
  - So on QA, a stale memory is not worse than no memory. It is just much
    worse than the right one.
- `preserve − no_memory` = +0.751 [+0.677, +0.821].

## Checks

- **8b. Is any arm above `latest` for any reader?** No.
- **8c. Is `undated` or `no_memory` within 0.05 of the ceiling?** No. So the
  primary result says something about the effect of dates.
- **Judge agreement with exact string match** (855 checkable answers):
  **0.887**.
- **Cost:** 2,010 local calls, 353k prompt tokens, 17k completion tokens, and
  about 2.3 model-hours.

## Limitations

1. The reader is given the evidence; it does not retrieve it. Q1 found that
   a vector store already retrieves 84% of knowledge-update answers
   correctly when it is given a full history.
2. Each fact has almost exactly two versions.
3. On this data the later value is always the correct one, so this run
   cannot test the robustness that preserving history is supposed to buy.
