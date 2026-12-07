## qwen2.5:3b

Seeds 100–100, 6 rounds, 4 agents; commit `289e4717`. 140 model calls, 42788 tokens, 0.2 h of model time.

**Outcome: NOT SUPPORTED**

| arm | success | negative transfer | worst agent | n |
|---|---|---|---|---|
| `isolated` | 0.500 | 0.000 | 0.167 | 24 |
| `share_all` | 0.625 | 0.208 | 0.500 | 24 |
| `oracle_share` | 0.750 | 0.000 | 0.667 | 24 |
| `share_all_reputation` | 0.625 | 0.167 | 0.500 | 24 |

- Headroom (oracle − uniform): **+0.125**
- Reputation − uniform: **+0.000** [+0.000, +0.000], 0% of headroom (needs ≥ 25%, interval above zero)
- Imports per sender pair under `share_all`: 10.5 (needs ≥ 10)
- Gated by reputation: 0 imports, of which 0 were correct for the recipient everywhere (collateral)
- Arms above the ceiling: none
