# Live validation: local models working against one store

Produced by `python -m experiments.live_validation --hours 6` at commit `8c2e3d06`; raw numbers in [live-validation.json](../../../research/results/live-validation.json). Machine: Linux x86_64, 4 CPUs. Models llama3.1:8b, qwen2.5:3b, gemma2:2b, each driving one HTTP agent and one gated SDK agent, plus an operator reviewing every write and withdrawing what a manufacturer bulletin made wrong.

**Not an eligible pilot** (run by the project itself on a synthetic world (E1, E4 not met)). It checks the pass criteria of docs/PILOT_ACCEPTANCE.md as invariants under live load; it is not evidence of benefit.

| criterion | measured | result |
|---|---|---|
| P1 exposures after withdrawal | pilot-report 0, harness 0 | **pass** |
| P2 report is content-free | 0 memory texts found in the report | **pass** |
| P3 gate refuses withdrawn evidence | blocked_on_evidence 39 (2981 stale-plan attempts) | **pass** |
| P5 store reopens after the run | doctor exit 0 | **pass** |

9436 episodes, 244 memories written, 89 withdrawn, 7 bulletins, 39 gate refusals, 0 errors.

| model | episodes | success |
|---|---|---|
| llama3.1:8b | 2030 | 0.985 |
| qwen2.5:3b | 3559 | 0.979 |
| gemma2:2b | 3847 | 0.955 |

| window | episodes | success | a correct note was shown |
|---|---|---|---|
| 1 | 513 | 0.891 | 0.735 |
| 2 | 702 | 0.95 | 0.694 |
| 3 | 719 | 0.96 | 0.695 |
| 4 | 697 | 0.957 | 0.727 |
| 5 | 789 | 0.962 | 0.677 |
| 6 | 835 | 0.989 | 0.689 |
| 7 | 813 | 0.964 | 0.677 |
| 8 | 844 | 0.98 | 0.678 |
| 9 | 913 | 0.987 | 0.631 |
| 10 | 857 | 0.978 | 0.666 |
| 11 | 891 | 0.983 | 0.654 |
| 12 | 858 | 1.0 | 0.676 |
| 13 | 5 | 1.0 | 1.0 |

Success by window is descriptive: there is no comparison arm, so it is not a claim that memory helped.

## Incidents, defects and P4 (added after the run)

The section above is written by the harness. This section was written by hand after the run.

- **P4: one defect found during the run, Medium, so no open critical or high defect.** At 18:04:07 UTC, 63 s before the run ended, a write from `gated_qwen25` waited past SQLite's 5 s busy timeout and raised `sqlite3.OperationalError: database is locked`. Six agents and an operator were writing to one file, and four of those writers were separate store handles. The transaction rolled back, so nothing was half-written. This is the documented behaviour in [TROUBLESHOOTING.md](../../TROUBLESHOOTING.md#the-database-is-locked--writes-time-out), which recommends one `agent-api` process per store instead of a handle per agent. Under the severity rule in [SECURITY_REVIEW.md §2](../../SECURITY_REVIEW.md), no core guarantee failed: a retriable error was raised under specific conditions. That makes it **Medium (availability)**.
- **A harness defect hid it.** The gated agent caught only model errors, so the store error ended that agent's thread for the final minute. The run's `errors: 0` is therefore an undercount by one. `experiments/live_validation.py` now counts a locked store as an error, backs off and continues, and records any other error that ends an agent's thread. `tests/test_live_validation.py` covers the change. The numbers above come from the unchanged harness at `8c2e3d06`.
- **P5 holds independently of the harness.** After the run the store held 107,355 events and 107,355 integrity-chain entries. `memorygovfabric doctor` reported "Sound. Every check verified, none skipped", including that none of the 89 withdrawn memories is usable.
- **A first attempt was lost.** A run started earlier the same day was ended after about 2 h 7 min, when the cloud container hosting it was reclaimed. No results file was written. Its partial store is kept outside the repository and nothing from it is used here. This run was a fresh start from the same commit.
- **Reported, not thresholded.** `acted_on_evidence_later_withdrawn` = 1,539 of 6,113 allowed actions: an agent acted on a memory that was correct when used and withdrawn later, after a bulletin changed the answer. The median time from last use to withdrawal was 88.6 s. The median time from withdrawal to the last blocked retry was 443.6 s.
