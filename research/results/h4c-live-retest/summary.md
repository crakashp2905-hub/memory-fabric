Seeds 0–4; observers and readers llama3.1:8b, qwen2.5:3b, gemma2:2b; commit `d1658cc4`; 0 trials skipped (observers did not produce both sides); 2233 model calls, 1068407 tokens, 6.7 h.

**Outcome: SUPPORTED**

| arm | correct | tested | tested the minority | confidently wrong | n |
|---|---|---|---|---|---|
| `no_memory` | 0.383 | 1.00 | 0.23 | 0.16 | 180 |
| `collapse` | 0.072 | 1.00 | 0.00 | 0.59 | 180 |
| `oracle` | 1.000 | 1.00 | 0.99 | 0.00 | 180 |
| `keep_unmarked` | 0.628 | 1.00 | 0.21 | 0.35 | 180 |
| `preserve` | 0.650 | 1.00 | 0.22 | 0.29 | 180 |

| reader | no_memory | collapse | oracle | keep_unmarked | preserve |
|---|---|---|---|---|---|
| llama3.1:8b | 0.38 | 0.20 | 1.00 | 0.95 | 0.90 |
| qwen2.5:3b | 0.38 | 0.00 | 1.00 | 0.53 | 0.55 |
| gemma2:2b | 0.38 | 0.02 | 1.00 | 0.40 | 0.50 |

- Headroom (oracle − collapse): **+0.928**
- Preserve − collapse: **+0.578** [+0.506, +0.650], 62% of headroom (needs ≥ 50%); improved for 3 of 3 readers (needs ≥ 2)
- Preserve − keep_unmarked (does the contested mark add anything?): +0.022 [-0.028, +0.072]
- Arms above the ceiling: none; baselines within 0.05 of the ceiling: none
