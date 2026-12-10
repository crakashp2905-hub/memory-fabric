# Pre-registration — PB3, live: does weighting imports by sender reputation beat treating senders alike?

**Registered 2026-12-07, before the reputation arm exists in code.** The
thresholds in §5 are fixed now and are not revised after seeing results.

## 1. Why this is being run now

[Phase B](../../../research/prereg/phase-b-federated-agents.md) registered three hypotheses. PB1 was
killed, PB2 supported, and **PB3 was declared inconclusive because the arm was
never built**, while the run had 52 imports per sender pair, five times the
registered minimum of 10 ([result](../results/phase-b-federated-agents.md)
§6). That is a gap in the work rather than a finding, and this registration
closes it with the hypothesis, estimator and threshold Phase B fixed:

> **PB3 supported** if reputation weighting beats uniform weighting on success
> by **≥ 25% of the headroom**, interval clear of zero. **Inconclusive by
> design** if fewer than 10 imports per sender accumulate.
>
> Reputation is a success rate per sender, the simplest thing that could work.
> If PB3 fails, it fails for that estimator and says nothing about better ones.

## 2. What changes from Phase B, and why each change is not a free parameter

**The model runtime.** Phase B ran `qwen2.5:3b` through Ollama. This run uses
the same model family and size (`qwen2.5:3b`, Q4_K_M GGUF) through llama.cpp
behind an Ollama-compatible API (`tools/ollama_compat_server.py`), with
`nomic-embed-text` v1.5 as the embedder, on CPU. Quantisation, templates and
sampling are close to Phase B's but not proven identical, so **no number from
Phase B is reused**. Every arm, the baseline and the ceiling included, is
measured again in this run (AGENTS.md 8d).

**Only the four arms PB3 needs.** `isolated` (the floor), `share_all` (uniform
weighting: every import counts alike), `share_all_reputation` (the arm under
test) and `oracle_share` (the ceiling). The Phase B code is reused unchanged
for the other three. Exposure policy (epsilon-greedy 0.2 by value), k = 3,
firewall, rounds (12), seeds (0–4), world and the scheduled retraction at the
halfway round are identical across all four arms.

## 3. The arm under test: `share_all_reputation`

Everything `share_all` shares is shared. Imports carry equal weight until
evidence says otherwise. Weights are binary: an import is in the recipient's
store and eligible for exposure, or it is quarantined there by the recipient.

Per recipient `r` and sender `s`, after each round:

- `n_s`: episodes at `r` with at least one of `s`'s imports in context. `k_s`:
  successes among them.
- `n_r`, `k_r`: all of `r`'s episodes so far, and its successes.
- Posteriors `p_s ~ Beta(1 + k_s, 1 + n_s − k_s)` and
  `p_r ~ Beta(1 + k_r, 1 + n_r − k_r)`.
- **Gate:** if `n_s ≥ 3` and `P(p_s < p_r) ≥ 0.8`, the recipient quarantines
  every active import from `s` (actor `r`, reason "sender reputation"), and any
  later import from `s` is quarantined on arrival. The gate is one-way.

`P(p_s < p_r)` is estimated from 2,000 paired draws from an RNG seeded by
(seed, round, recipient, sender), so it is reproducible. The comparison is
against the recipient's own overall rate, not an absolute 0.5, so that a hard
territory does not make every sender look bad. Outcomes are the environment's
verified results, never self-reported. Every exposure that remains is still
chosen by the fabric's logged-propensity policy (principle 4). The gate removes
candidates. It does not reorder exposures behind the log.

## 4. Metrics

- **Primary: `success`** per agent-episode, paired across arms by (seed,
  round, agent): every arm sees the same episodes.
- `negative_transfer`, worst agent's success, imports and wrong imports, as in
  Phase B.
- **`gated`**: imports quarantined by reputation. **`gated_correct`**: those
  that were correct at every site of the recipient. Collateral damage, reported
  so that a pass bought by discarding good memory is visible.
- Model calls, tokens and wall time.

## 5. Thresholds

Let `B` = success of `share_all` (uniform), `C` = success of `oracle_share`,
both **measured in this run** at k = 3 on the same episodes. Headroom `H = C − B`.

| outcome | condition |
|---|---|
| **SUPPORTED** | `rep − B ≥ 0.25 · H` **and** the paired 95% bootstrap interval of `rep − B` is above zero **and** the worst agent under reputation is not below the worst agent under `share_all` |
| **NOT SUPPORTED** | anything else, with the data conditions below met |
| **INCONCLUSIVE (data)** | fewer than 10 imports per sender pair under `share_all` (Phase B's declared condition) |
| **ABANDONED (no headroom)** | `H ≤ 0.02`: the uniform baseline already sits within two points of the ceiling, so there is nothing for any weighting to recover (8c) |

**Ceiling checks (8b), on every run:** any arm above `oracle_share` by more
than its own interval invalidates the ceiling and the verdict is withheld. The
oracle has the same k, the same exposure policy, the same budget and the same
model as every other arm. It differs only in knowing which memories are
correct for the recipient.

**Run order (8d):** each seed runs `isolated`, `share_all` and `oracle_share`
before `share_all_reputation`, so the baseline and ceiling exist before the
method is measured. A pilot (seed 100, 6 rounds) checks the harness and is not
counted.

## 6. Secondary (reported, not part of the verdict)

The same four arms on `llama3.1:8b` (Meta, 8B), to see whether the direction
holds for a larger model from another family. It is not part of the verdict
because one replication on a different model is a different experiment, and
pooling it would let a pass on one model carry a fail on the other.

## 7. Known limitations, declared in advance

1. **Wrongness in DepotWorld is mostly territorial, not sender-dependent.** A
   sender is not worse across the board. Its lessons are wrong *for a given
   recipient* where territories differ, plus a uniform 25% poisoning. Per
   recipient-sender reputation can capture the first; nothing can single out a
   sender for the second. A null here may say that this world gives reputation
   little to find.
2. Binary weights and a single estimator, as Phase B §8 declared.
3. Four agents and 12 rounds: at most 12 outcomes per recipient-sender pair to
   learn from.
