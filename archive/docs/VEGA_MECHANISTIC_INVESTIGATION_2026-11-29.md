# Vega mechanistic investigation (NMO checklist item 6.3) — findings at HEAD

Status: **premise corrected, no new experiment run, no holdout touched.**

## What the checklist assumed

NMO_PRODUCTION_CHECKLIST_2026-11-29.md §6.3 opens: "Prior documented pilot: deterministic reader
50%, Vega 56%, shuffled-evidence placebo 55%, oracle 100%; specificity margin 1 percentage point
versus required 5 ... confirmatory study was refused and holdout unread." It asks to "freeze and
reproduce prior pilot," investigate "candidate evidence-sensitive components," and "test
candidate pathways with matched activation patching and ablation," framing this as Vega's first
real mechanistic-debugging case because the system was, at the time that text was written,
failing.

## What is actually true at commit 3e20ee0c (this baseline)

That description is `archive/docs/VEGA_NEXT_DECISION.md` dated 2026-11-25 — the **v2/v3 reader era**.
Work completed later in this same repository (`archive/docs/FREEZE_RELEASE_DECISION.md`, §Vega)
superseded it:

* Reader **v4** passed its full sealed S1/S2/S3 ladder on fresh holdout wordings: S1 margin
  +0.125 (lower bound +0.0975) against a 0.10 bar, S2 +0.1275 (lower bound +0.0975) against
  0.05, S3 +0.13 (lower bound +0.0875) against 0.03, 0 unsafe omissions at every stage (tightest
  bound 0.005-0.0149), and no arm beat the oracle ceiling at any stage.
* Status: **efficacy QUALIFIED; SHADOW pending a signed production switch (F05-08)** — not
  "HOLD," and not failing specificity.
* The v1-v3 holdout (seeds 200-263) is **permanently spent** (an earlier v3 run's policy breach
  exposed it); v4's own holdout is a separate, fresh one and is itself now spent for any future
  claim.

So §6.3's premise — Vega as a *failing* system needing root-cause mechanistic debugging — does
not hold at this HEAD. It held in late November before the v4 work; it does not hold now.

## Was there still an open mechanistic question?

Yes, narrower than the checklist frames it: *why* did v1-v3 underperform, and does mechanistic
(activation-level) evidence add anything to the explanation already on file.

That explanation already exists, from inexpensive (non-mechanistic) methods, and already
satisfies most of what §6.3 asks for:

`research/results/vega-cdm/freeze/specificity/diagnosis.json` (pre-dates this session's work)
measured the model's own output probabilities — `p_doubt`, `p_cleared` per note — across real and
shuffled-evidence inputs, with a finding directly on point: **"the margin p(doubt) - p(cleared)
separates doubt notes from cleared notes on both calibration splits, so the content is read; the
loss is in the acceptance rule, which is the repair candidate."** In other words: the model's
output already carries a specific, content-sensitive signal; the v2/v3 failure was a *decision-rule*
bug (how that signal got converted into "doubt" vs. "cleared"), not a representational failure
inside the model that would need activation patching to find. v4's ladder pass is consistent with
that diagnosis having been correct: the readers that came after this diagnosis, not a change to
the underlying model, are what moved every margin from failing to passing.

This is exactly checklist §6.3's own instruction to "compare neural diagnosis with inexpensive
prompt/acceptance-rule/output-only diagnosis" — except the inexpensive diagnosis came first, was
correct, and the mechanistic question it would be compared against no longer has a live discrepancy
to explain.

## Why no new mechanistic experiment was run here

§6.3's remaining action items ("verify Vega's underlying local model and instrumentation
compatibility," "test candidate pathways with matched activation patching and ablation") require
loading Vega's actual models — vega-U 0.19.0 (Qwen3.5-0.8B) and the Qwen2.5-1.5B-Instruct planner,
per `archive/docs/VEGA_NEXT_DECISION.md` — through a real tensor runtime. This environment has no
`torch`/`transformers` installed, and installing them (torch's CPU wheel alone is ~900MB) was
judged too risky against this container's remaining disk budget (~5.5GB, shared with unrelated
in-flight git/CI work) — see `qualification/neural-memory-baseline-2026-11-29.json` and
`archive/neural/src/memory_fabric_neural/runtime/reference_backend.py`'s module docstring for the same
reasoning applied to Phase I. `research/checklist/nmo-ledger.json` records the §6.3 action items
needing a real model as `BLOCKED_RESOURCE`, for that one reason, not as "not worth doing."

## What this record does and does not claim

* Does not touch, read, or re-score the v1-v3 holdout (seeds 200-263) or the v4 holdout: no new
  experiment ran against either.
* Does not claim the mechanistic question is answered with activation-level evidence — only that
  the cheaper, already-on-file diagnosis correctly anticipated what the ladder then confirmed, so
  there is no live anomaly for a mechanistic study to explain until a *new* question is posed
  (e.g., about F05-08's production behavior once signed, which is a different, future question).
* Does not change Vega's status. It is still SHADOW pending F05-08, exactly as
  `archive/docs/FREEZE_RELEASE_DECISION.md` already states — this document does not and cannot authorize
  that switch.
* If a genuinely new question about Vega's real model arises later (e.g., does the v4 reader's
  output probability still separate content the way the pre-v4 diagnosis showed), that is a fresh
  study: a new pre-registration, fresh data, and the tensor-runtime install this environment
  could not safely do as of this report (2026-11-29).
