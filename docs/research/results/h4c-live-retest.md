# Result — H4c, live: when a reader can test, preserving disagreement makes it right

- **Registration:** [prereg/h4c-live-retest.md](../prereg/h4c-live-retest.md), committed before the harness existed. Four harness amendments are recorded there, all made after the pilot and before any registered data.
- **Run:** 2026-12-07 to 2026-12-08. Three model families as observers and readers: `llama3.1:8b` (Meta), `qwen2.5:3b` (Alibaba), `gemma2:2b` (Google). All are Q4_K_M GGUF on 4 CPUs through `tools/ollama_compat_server.py`, with `nomic-embed-text` v1.5 for recall. 5 seeds × 12 faults × 3 readers = **180 paired units per arm**, and 0 trials skipped. 2,233 model calls, 1,068,407 tokens, 6.7 h of model time.
- **Commits:** the harness was started at `3baf41c5`. Seeds 0–3 are checkpointed in `b2ba7c0c`, `48553053`, `51dda2a0` and `d1658cc4`. The summary records `d1658cc4`, the HEAD when the run resumed. The harness, server and library are byte-identical between the two commits (`git diff 3baf41c5 d1658cc4 -- experiments tools src` is empty).
- **Raw:** [h4c-live-retest/](../../../research/results/h4c-live-retest/), one file per seed with every reader's full reply, plus the summary. The pilot (seed 100, not counted) is in `pilot/`.
- **Reproduce:** `python -m experiments.h4c_live_retest` against a server serving the three models and the embedder. Seed checkpoints are reused if present.

## Outcome: **SUPPORTED**

| arm | correct | tested | tested the minority | confidently wrong | n |
|---|---|---|---|---|---|
| `no_memory` (floor) | 0.383 | 1.00 | 0.23 | 0.16 | 180 |
| `collapse` (baseline B) | **0.072** | 1.00 | 0.00 | 0.59 | 180 |
| `oracle` (ceiling C) | 1.000 | 1.00 | 0.99 | 0.00 | 180 |
| `keep_unmarked` | 0.628 | 1.00 | 0.21 | 0.35 | 180 |
| `preserve` (under test) | **0.650** | 1.00 | 0.22 | 0.29 | 180 |

Against the registration's §5:

| condition | needed | measured | |
|---|---|---|---|
| headroom `H = C − B` | > 0.05 | **+0.928** | ✅ |
| `preserve − B`, pooled | ≥ 0.50 · H = 0.464 | **+0.578**, 62% of headroom | ✅ |
| paired 95% bootstrap interval | above zero | [+0.506, +0.650] | ✅ |
| `preserve > B` per reader | ≥ 2 of 3 | **3 of 3** | ✅ |
| any arm above the oracle (8b) | none | none | ✅ |
| 8c: `no_memory` or `keep_unmarked` within 0.05 of the oracle | neither | 0.383 and 0.628 against 1.000 | ✅ |

| reader | no_memory | collapse | oracle | keep_unmarked | preserve | preserve − collapse [95% CI] |
|---|---|---|---|---|---|---|
| `llama3.1:8b` | 0.38 | 0.20 | 1.00 | 0.95 | 0.90 | +0.700 [+0.583, +0.817] |
| `qwen2.5:3b` | 0.38 | 0.00 | 1.00 | 0.53 | 0.55 | +0.550 [+0.433, +0.683] |
| `gemma2:2b` | 0.38 | 0.02 | 1.00 | 0.40 | 0.50 | +0.483 [+0.350, +0.617] |

This closes the gap named in limitation 3 of the [live multi-agent run](live-multi-agent.md). There, a reader that could not test was right 0% of the time in both arms. Here, with one truthful test, preserving the dissent lifts correctness from 0.07 to 0.65, and it does so for all three model families.

## Secondary: the contested mark adds nothing measurable

`preserve − keep_unmarked` = **+0.022** [−0.028, +0.072]. Keeping the dissenting memory does the work. Marking it contested made no detectable difference pooled over readers. The registration said in advance that this would be a result, not a defect.

Per reader, descriptively, with no correction for three comparisons: `llama3.1:8b` −0.050 [−0.150, +0.050], `qwen2.5:3b` +0.017 [−0.067, +0.100], `gemma2:2b` +0.100 [+0.017, +0.200]. The one interval clear of zero is the smallest model's. That pattern fits the idea that weaker readers need the flag more, but this run was not registered to test that and does not establish it.

## How the readers got there: elimination, not re-testing the dissent

H4b's simulated mechanism was that an agent which knows a belief is contested **tests it**. That is not what happened here. Grouped by which action the reader spent its one test on:

| arm | tested the majority's action | tested the minority's action | tested something else |
|---|---|---|---|
| `no_memory` | 18 reads, 0.33 correct | 42, 1.00 | 120, 0.18 |
| `collapse` | 174, 0.08 | 0, — | 6, 0.00 |
| `keep_unmarked` | 124, **0.56** | 38, 0.97 | 18, 0.39 |
| `preserve` | 130, **0.56** | 40, 1.00 | 10, 0.40 |

In `preserve` the readers tested the **majority's** action 72% of the time. The test refuted it, and they then answered the dissent in a little over half of those reads. The gain comes from **elimination**: the test removes the majority's claim, and only the preserved dissent remains to take its place. Under `collapse` the same refutation leaves nothing to fall back on, and the readers mostly answered the refuted action anyway (0.59 confidently wrong). The contested mark did not change which action readers chose to test: 22% tested the minority with it and 21% without it.

Two things follow:

1. **A wrong majority memory is worse than no memory.** `collapse − no_memory` = **−0.311** [−0.383, −0.239]. A reader with no memory tests one action and guesses well enough to reach 0.38. Given the majority's lesson, readers trust it over their own refuting test.
2. **Preserving the dissent recovers that loss and more.** `preserve − no_memory` = **+0.267** [+0.167, +0.367] pooled. Per reader this is clear only for `llama3.1:8b` (+0.517); the 3B and 2B intervals include zero.

## Cost

| | model calls | per read |
|---|---|---|
| `llama3.1:8b` reading | 633 | 2.1 |
| `qwen2.5:3b` reading | 640 | 2.1 |
| `gemma2:2b` reading | 600 | 2.0 |
| observers writing lessons | 360 | — |

The memory path itself makes no model calls. Every call above is an agent reading, testing, answering or writing.

## Deviations and incidents

- **Container restart during seed 4.** The container running the experiment restarted after seed 4 had completed 152 of its 180 reads. Those partial reads were never written to a checkpoint and are not in any result. The model server was restarted with the same command and models, and the harness resumed from the seed 0–3 checkpoints, re-running seed 4 from its beginning. The log of the interrupted attempt is kept outside the repository, and nothing from it was used.
- **Harness amendments.** Four were made after the pilot and before any registered data. They are listed in the registration and do not touch the thresholds, arms or sizes.

## Limitations

The registration's three still apply. The disagreement is planted. The test is free, truthful and one per trial. With six actions, the floor sits near a third.

Added after the run:

4. **The readers are small.** At 8B the reader used the dissent almost perfectly (0.90 to 0.95). At 3B and 2B it reached about half. The result is pooled over a capacity spread, and the effect shrinks with size.
5. **The mechanism is elimination.** A world where refuting the majority does not narrow the answer to the dissent, for example with several dissenters or a noisy test, would not show this gain for the same reason. That world is untested.
