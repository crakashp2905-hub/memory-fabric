## qwen2.5:3b

Seeds 0–4, 12 rounds, 4 agents; commit `ace97413`. 1177 model calls, 425102 tokens, 0.9 h of model time.

**Outcome: ABANDONED (no headroom)**

| arm | success | negative transfer | worst agent | n |
|---|---|---|---|---|
| `isolated` | 0.550 | 0.000 | 0.483 | 240 |
| `share_all` | 0.633 | 0.121 | 0.517 | 240 |
| `oracle_share` | 0.583 | 0.062 | 0.467 | 240 |
| `share_all_reputation` | 0.621 | 0.129 | 0.517 | 240 |

- Headroom (oracle − uniform): **-0.050**
- Reputation − uniform: **-0.013** [-0.033, +0.008], nan% of headroom (needs ≥ 25%, interval above zero)
- Imports per sender pair under `share_all`: 10.5 (needs ≥ 10)
- Gated by reputation: 30 imports, of which 9 were correct for the recipient everywhere (collateral)
- Arms above the ceiling: none
