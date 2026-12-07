# Pre-registration — H4c, live: when a reader can test, does preserving disagreement make it right?

**Registered 2026-12-07, before the harness exists.** Thresholds in §5 are fixed
now and are not revised after seeing results.

## 1. The gap this closes

H4b found in simulation that preserving contested hypotheses lifts P(correct)
from 0.905 to 1.000, and the gain came from **re-testing**: an agent that knew
a belief was contested tested it. The [live multi-agent run](../results/live-multi-agent.md)
showed the first half with real models: preserving disagreement turned
confident error (0.80) into flagged uncertainty (0.00). It also showed
**correct = 0% in both arms**, because its reader could not test anything and
had only what it was given. Its limitation 3 names the gap:

> The live analogue of H4b's *full* mechanism — disagreement triggering an
> experiment — remains untested.

This registration tests that mechanism.

## 2. Design

The world and prompts are the live multi-agent run's: a depot charger fault,
six canonical actions, three observers given leads, **two wrong and one right**,
so the majority is wrong. Each observer writes its lesson in its own words
with its own model.

**Three model families, rotated.** Observers and readers are
`llama3.1:8b` (Meta), `qwen2.5:3b` (Alibaba) and `gemma2:2b` (Google), all
served locally. The right lead goes to a different observer model on each fault
(fault index mod 3), so no family is always the minority. **Every model reads**
every trial, so the result is not one reader's habit.

**The reader can test, once.** It has one tool, `test_action(action)`, which
the environment answers truthfully: whether that action clears the fault. The
budget is **one test per trial**. A second call is refused with "no tests
left", and the last turn is offered without tools. The reader's final answer is
the single action its last reply commits to, parsed as in the earlier run. The
outcome is verified by the environment, never self-reported.

## 3. Arms

All arms use the same observers' memories, the same reader, the same
`recall` at k = 3 through the fabric (exposures logged with propensities), the
same prompt and the same one-test budget. Only what the consolidator keeps
differs.

| arm | consolidator keeps |
|---|---|
| `no_memory` | nothing. The floor: one test plus a guess |
| `collapse` | the majority memories only; the dissent is forgotten. **The baseline** |
| `keep_unmarked` | all memories, active, **not** marked contested. Separates *keeping* the dissent from *marking* it |
| `preserve` | all memories, active and challenged, so the fabric marks them contested. **The arm under test** |
| `oracle` | only the correct observer's memory. **The ceiling**: same k, tool, budget and reader, differing only in knowing which memory is right |

## 4. Metrics

- **Primary: `correct`**, whether the final answer is the true action, per
  (seed, fault, reader), paired across arms.
- `tested`: whether the reader used its test. `tested_minority`: whether it
  tested the minority's action. `confidently_wrong`: the earlier run's measure,
  kept for continuity.
- Model calls, tokens and wall time per reader model.

## 5. Thresholds

`B` = `collapse`, `C` = `oracle`, both measured in this run. Headroom `H = C − B`.

| outcome | condition |
|---|---|
| **SUPPORTED** | `preserve − B ≥ 0.50 · H` pooled over readers, paired 95% bootstrap interval above zero, **and** `preserve > B` for at least 2 of the 3 reader models |
| **NOT SUPPORTED** | anything else, with headroom present |
| **ABANDONED (no headroom)** | `H ≤ 0.05` |
| **WITHHELD** | any arm above `oracle` with its paired interval clear of zero (8b) |

**8c check, before the threshold means anything:** if `no_memory` or
`keep_unmarked` reaches within 0.05 of the oracle, the metric is not
discriminating the mechanism and is reported as such. `keep_unmarked` matching
`preserve` is a **result**, not a defect: it would mean that keeping the dissent
does the work and the contested marking adds nothing. It is reported as the
secondary comparison `preserve − keep_unmarked` with its interval.

**Size and run order.** 5 seeds × 12 faults × 3 readers = 180 paired units per
arm. A seed's assignment of truth and wrong leads comes from `random.Random(seed)`.
Within each seed, `no_memory`, `collapse` and `oracle` run before `preserve`
(8d). Trials whose observers did not produce both sides are skipped and
counted. They are not imputed. A pilot (seed 100, 3 faults) checks the harness
and is not counted.

## 6. Known limitations, declared in advance

1. **The disagreement is planted.** Observers are given conflicting leads; they
   do not reach them independently.
2. **A truthful, free test is generous.** Real tests are noisy and cost
   something. One test per trial is the only budget.
3. With six actions, `no_memory` gets one test and then a 1-in-5 guess, about
   1/3 by chance. `collapse` should do somewhat better than chance only if the
   reader uses its test on the majority action and then guesses.

## Amendment, after the pilot and before the registered run: observers name fixes in prose

The pilot (seed 100, 3 faults) skipped **2 of 3 trials** because the
observers' lessons did not contain the exact action name. The lessons were
right. `gemma2:2b` wrote *"When encountering fault code E31, replace the
residual current device (rcd)"*, and `llama3.1:8b` wrote *"…replace the
residual current device as it has likely failed closed"*. Only `qwen2.5:3b`
used `replace_rcd`. The exact-name filter was measuring whether a model copies
an identifier, not whether it recorded the lesson.

Changed before any registered data: an observer's lesson is usable when it
names exactly one action, **either** by its exact name **or** by that action's
object, which is unique among the six (contactor; RCD or residual current
device; firmware; earth bond; pilot cable; meter). It must still name the
observer's own lead, and naming two or more actions still makes it unusable.
The reader's answer parsing is **unchanged**. The reader is given the option
list and asked for an `ANSWER:` line, so naming an option is part of the task
being scored. Thresholds, arms and sizes are unchanged.

**Two harness defects found by the same pilot, fixed before the registered run.**
Neither changes the design.

1. The reader recalled **nothing in any arm**. An import arrives private to
   the importing agent, and reads enforce scope, so the reader could not see
   the consolidator's memories. The consolidator now shares each validated
   import to `team`. That is publishing, which is its role.
2. The model server lost tool calls when a model emitted **several** in one
   reply, because one pattern spanned all of them. It now decodes them one at
   a time. The harness still honours only the first call, under the
   one-test budget.
3. `gemma2:2b`, given memories that disagree, wrapped its test call in the
   tool schema's shape (`{"properties": {"action": "swap_pilot_cable"},
   "required": [...]}`). The server rejected the call as invalid, so the reader
   spent its one test on nothing in 3 of its 5 arms on the first fault. The
   server now unwraps that shape when the tool declares no parameter called
   `properties`. The model's choice of action is unchanged; only its wrapping is
   read. The pilot was re-run after this fix.
4. The registration refuses a second test with "no tests left". When a reader
   wrote a second call as **text**, after tools were withdrawn, the harness
   instead took that text as the final answer (`llama3.1:8b`, E31, `collapse`:
   no answer). Such a reply is now refused with "No tests left. Give your
   answer." and the reader answers on the next turn. A reply that already has
   an `ANSWER:` line is unaffected. One of the 45 pilot reads took this path,
   so the pilot was not re-run; `tests/test_h4c_live_retest.py` covers it.

**Not a defect, recorded so that it is not mistaken for one.** In the re-run
pilot, `qwen2.5:3b` and `gemma2:2b` answered the action their own test had just
refuted in 14 reads, replying with a bare `ANSWER:` line. They read the result:
with no memory, they test one action and answer a different one. With
memories, they defer to the memory over the test. That is the behaviour this
experiment measures, so the harness does not intervene.
