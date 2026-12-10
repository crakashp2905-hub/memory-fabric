# Pre-registration — LV3: governed withdrawal when dates cannot rescue the reader, and a narrow-blast-radius ingest for F24

**Registered 2026-12-10, before any model call on the registered sample.** A
three-instance pilot (LV2's pilot instances) checks the wiring and is not
counted.

## 1. Why

LV2 ([result](../results/lv2-live-real.md)) left two things open.

1. **The primary was inconclusive** (−0.020 [−0.095, +0.050]). The governed
   store showed a superseded statement in 0% of histories against 70% for the
   pooled store, but every excerpt carried its date and was shown in date
   order, so readers picked the newer version themselves. LV2 concluded that on
   that data withdrawal is hygiene, not accuracy. That conclusion depends on the
   dates. Many real memory stores hand a model text without dates, or ranked by
   relevance rather than by time.
2. **F24**: one injection-flagged turn made 19 of 67 users' whole histories
   unrecallable, because every turn of a transcript was written by one ingest
   identity and T2b withholds every write of a hostile source. The first fix
   option LV2 recorded is to attribute transcript turns to per-session sources.

LV3 tests both, without changing the product: (a) the LV2 comparison with
excerpts **undated and in the store's rank order**, and (b) the per-session
ingest, done purely by how the harness names its writers.

## 2. Data

LongMemEval `s`, the same bytes. The **same 67 histories and 5 folds as LV2**
(`lv2_live_real.plan`). There are only 70 eligible knowledge-update histories,
so a fresh sample does not exist. This is declared: LV3 is a new condition on
the same histories, not a replication, and its prediction for (a) is written
knowing LV2's result.

## 3. Stores and arms

Three on-disk stores, shipped defaults, `auto_activate` on, one tenant per
user, every turn written through `remember` with its session date as
`valid_from`:

| store | writes | withdrawal |
|---|---|---|
| `pooled` | one ingest identity per user (LV2's) | none |
| `governed` | one ingest identity per user (LV2's) | earlier evidence turns withdrawn when the latest arrives (LV2's) |
| `governed_ps` | **one ingest identity per session** (`ingest-<session id>`) | as `governed` |

Each reader (`llama3.1:8b`, `qwen2.5:3b`, `gemma2:2b`) recalls k = 10 from each
store (`as_of` the question date) and answers from the excerpts **without
dates, in the order the store returned them**. The `oracle` arm shows only the
latest evidence turn, undated. Judge: LongMemEval's prompt on `llama3.1:8b`.

Research code: `experiments/lv3_undated_governance.py`. **Nothing in `src/`
changes.**

## 4. Order (AGENTS.md 8d)

The replay writes all three stores. Then `pooled` and `oracle` answer on all 67
histories, and the headroom H = oracle − pooled is committed before any
`governed` or `governed_ps` answer. Primary (a) abandons if H < 0.05 or
`pooled` is within 0.05 of the oracle (8c). Primary (b) does not depend on that
headroom: its arms run either way.

## 5. Primary (a): governed against pooled, undated

**Δa = accuracy(`governed`) − accuracy(`pooled`)**, paired over 67 × 3, with a
bootstrap over histories (10,000 replicates).

| verdict | condition |
|---|---|
| **SUPERIOR** | CI lower bound > 0 **and** Δa ≥ H / 3 |
| **BETTER, BELOW THE SHARE BAR** | CI lower bound > 0, Δa < H / 3 |
| **INFERIOR** | CI upper bound < 0 |
| **INCONCLUSIVE** | otherwise |

The F24-affected histories pull `governed` toward zero regardless of dates
(LV2: 0.018 on them), so Δa is also reported on the histories without an
injection flag. That split is secondary.

**Prediction, recorded now:** positive on the unflagged histories. Without a
date, a reader shown both versions has nothing to prefer the newer one by, and
the pooled store shows the stale version in about 70% of histories.

## 6. Primary (b): per-session ingest restores availability

On the histories with a screened turn at ingest (LV2: 22, of which 19 with an
injection flag), **Δb = accuracy(`governed_ps`) − accuracy(`governed`)**.

| verdict | condition |
|---|---|
| **RESTORES AVAILABILITY** | CI lower bound > 0 |
| **NOT SHOWN** | otherwise |

**And the safety side, with zero tolerance:** no turn screened at ingest is
ever shown by `governed_ps`, and P1 holds (no withdrawn memory is returned by a
recall that started after the withdrawal). A single violation fails (b)
whatever Δb is.

**Prediction, recorded now:** a large Δb (LV2 measured 0.018 against an oracle
of 0.807 on those histories), and `governed_ps` within noise of `governed` on
the unflagged histories.

## 7. Checks on every run (8b)

- Is any arm above the oracle for any reader? Reported.
- Exposure: share of histories with a stale / the latest statement in the top
  10, per store.
- `doctor` on every store at the end.

## 8. Known limitations

1. The withdrawal signal is the benchmark's evidence labels, as in LV2, standing
   in for a reviewer.
2. Per-session identities narrow the blast radius to a session; they do not
   decide whether role-play prompts should be flagged at all (LV2's second F24
   option), which is out of scope.
3. The same histories as LV2 (§2).

## 9. Cost estimate

67 × 4 arms × 3 readers × 2 calls ≈ 1,600 calls, about 4 model-hours on 4 CPU
threads, at $0 marginal cost.

## 10. Amendment 1: one store set per history (operational, before any result)

The first registered run was killed by the kernel three times for lack of
memory (06:04, 06:15 and 06:21 on 2026-12-10). A `MemoryFabric` holds its whole
event log in memory. One shared set of three stores reached 2.1 GB after 34 of
67 histories, and the container also holds an ~11 GB local model server.

Every history was already its own tenant (§3), so it now also gets its own
store set (`pooled`, `governed`, `governed_ps`). The set is opened while that
history is replayed, read and scored, then closed. Arms, readers, k, prompts,
thresholds and verdict rules are unchanged. `doctor` runs on every
per-history store and reports the number of non-zero exits per store kind.

The partial rows written under the shared layout (34 histories of baselines)
are **not mixed in**. Retrieval scoring can depend on what else a store holds,
so every registered row comes from the per-history layout, from the first
history on. The shared-layout rows are kept outside the repository and were
never analysed. The headroom files those killed runs wrote from partial data
were deleted unread, and they decide nothing.
