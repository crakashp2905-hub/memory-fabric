# Result — PB3, live: reputation weighting against uniform weighting

- **Registration:** [prereg/pb3-reputation-live.md](../prereg/pb3-reputation-live.md), committed in `289e4717` before the registered run.
- **Run:** 2026-12-07, `qwen2.5:3b` (Q4_K_M GGUF, llama.cpp on 4 CPUs through `tools/ollama_compat_server.py`), `nomic-embed-text` v1.5, 5 seeds × 12 rounds × 4 agents, commit `ace97413`. 1,177 model calls, 425,102 tokens, 0.9 h of model time.
- **Raw:** [pb3-reputation-live/](../../../research/results/pb3-reputation-live/), one checkpoint per seed plus the summary. Pilot (seed 100, not counted) in `pilot/`.
- **Reproduce:** `python -m experiments.pb3_reputation` against a server serving the two models.

## Outcome: **ABANDONED (no headroom)**, and the ceiling is the reason

| arm | success | negative transfer | worst agent | n |
|---|---|---|---|---|
| `isolated` | 0.550 | 0.000 | 0.483 | 240 |
| `share_all` (uniform: the baseline) | **0.633** | 0.121 | 0.517 | 240 |
| `oracle_share` (the registered ceiling) | 0.583 | 0.062 | 0.467 | 240 |
| `share_all_reputation` (under test) | 0.621 | 0.129 | 0.517 | 240 |

- Headroom, oracle − uniform: **−0.050**. The registration abandons at `H ≤ 0.02`, so no verdict on PB3 is reported.
- Reputation − uniform: **−0.013**, 95% CI [−0.033, +0.008]. No sign of benefit in this run regardless of headroom.
- Data condition met: 10.5 imports per sender pair (needs ≥ 10). The gate fired on two seeds and quarantined **30 imports, 9 of them correct** at every site of their recipient.
- Sharing helps at all: `share_all − isolated` = **+0.083** [+0.017, +0.146].

## The ceiling was wrong, which is the finding

**The registered "oracle" scored below the uniform baseline**: −0.050, CI [−0.117, +0.021].
That is not significant, so the registration's withhold rule (an arm above
the ceiling with its interval clear of zero) did not fire. But a ceiling
that the baseline it bounds beats on four of five seeds and ties on the fifth is a
ceiling built wrong (AGENTS.md 8b). An arm above the ceiling is a proof
the ceiling is wrong, not a surprising result.

The cause is the oracle's rule, carried over from Phase B's amendment: share a
lesson only if it is **correct at every site the recipient works**. That rule
was written to stop the oracle sending `north` a cold-store lesson that misled
it on urban episodes. It also withholds every lesson that is right at one of
the recipient's sites and wrong at the other, **including for the episodes at
the site where it is right**. Uniform sharing sends those lessons, and
retrieval is conditioned on the episode's site, so the agent can use them.

The numbers say the same:

| | `share_all` | `oracle_share` |
|---|---|---|
| a memory correct for *this* episode reached context | 0.858 | 0.808 |
| `north` (two sites, each overlapping a different neighbour) | 0.717 | 0.567 |
| `west` (one site: "every site" is "this site") | 0.783 | 0.800 |

The oracle loses exactly where the "every site" condition and the
"this episode" condition diverge, and ties where they coincide. The ceiling
that would bound this experiment knows the **episode's** site. It shares, or
exposes, whatever is correct for the decision being made. That is not the
registered arm. Building it now and reporting PB3 against it would be choosing
the bar after seeing the data, so it is recorded as the design for a
re-registration (PB3b), not run here.

## What can be said

1. **Reputation weighting did not help here**: −0.013 [−0.033, +0.008]. It also
   paid for its gating with good memory: 9 of the 30 imports it quarantined
   were correct everywhere for their recipient.
2. **This world gives reputation little to find.** The registration's own
   limitation 1 predicted it: wrongness in DepotWorld is territorial, so a
   sender is wrong *for some of a recipient's sites*, not wrong in general. A
   per-sender success rate averages over exactly the distinction that matters.
3. **Phase B's oracle definition is not a ceiling with these live agents.**
   The Phase B result that used it (oracle above every arm in its run) is not
   contradicted, because a different runtime and different episodes are
   involved. But its definition should not be reused without an
   episode-conditioned variant beside it.

## Pilot, for the record

Seed 100, 6 rounds (not counted): `share_all` 0.625, oracle 0.750,
reputation 0.625. The gate never fired: no sender reached n ≥ 3 at a
recipient in six rounds. The pilot's ceiling sat above the baseline, which is
why the defect was not visible before the registered run.

## Secondary: a deviation from the registration

The registration's secondary arm (`llama3.1:8b`) is not reported here. With the
primary abandoned for a ceiling defect, replicating the same four arms on a
second model would measure the same broken bar twice. It is deferred to PB3b.
