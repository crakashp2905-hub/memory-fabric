Seeds 100–100; observers and readers llama3.1:8b, qwen2.5:3b, gemma2:2b; commit `3fa981b1`; 0 trials skipped (observers did not produce both sides); 108 model calls, 52039 tokens, 0.3 h.

**Outcome: SUPPORTED**

| arm | correct | tested | tested the minority | confidently wrong | n |
|---|---|---|---|---|---|
| `no_memory` | 0.333 | 1.00 | 0.00 | 0.33 | 9 |
| `collapse` | 0.000 | 1.00 | 0.00 | 0.67 | 9 |
| `oracle` | 1.000 | 1.00 | 1.00 | 0.00 | 9 |
| `keep_unmarked` | 0.556 | 1.00 | 0.00 | 0.44 | 9 |
| `preserve` | 0.556 | 1.00 | 0.00 | 0.44 | 9 |

| reader | no_memory | collapse | oracle | keep_unmarked | preserve |
|---|---|---|---|---|---|
| llama3.1:8b | 0.33 | 0.00 | 1.00 | 1.00 | 1.00 |
| qwen2.5:3b | 0.33 | 0.00 | 1.00 | 0.33 | 0.33 |
| gemma2:2b | 0.33 | 0.00 | 1.00 | 0.33 | 0.33 |

- Headroom (oracle − collapse): **+1.000**
- Preserve − collapse: **+0.556** [+0.222, +0.889], 56% of headroom (needs ≥ 50%); improved for 3 of 3 readers (needs ≥ 2)
- Preserve − keep_unmarked (does the contested mark add anything?): +0.000 [+0.000, +0.000]
- Arms above the ceiling: none; baselines within 0.05 of the ceiling: none
