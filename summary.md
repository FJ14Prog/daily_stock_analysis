# 📊 Paper Trading Review - 2026-12-19

Rules: limit entry at ideal buy valid 5 sessions; max hold 20 sessions; costs 10 bps per side; stop first when stop and target touch the same day. Paper simulation only.

| Group | Signals | Closed | Open | Fill rate | Win rate | Expectancy (R) | Avg return | Max DD (R) | Buy&hold | SPY |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Buy | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| Buy downgraded by guardrail (shadow) | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| Watch/Hold plans (shadow) | 97 | 51 | 26 | 95.45% | 5.88% | -0.87 | -2.03% | -49.90 | -2.58% | -1.12% |

**Sell/Reduce direction check (10 sessions):** 0 closed, hit rate N/A, avg change N/A.

**Watch/Hold plans (shadow) exits:** target 2, target_gap 1, stop 36, stop_gap 11, ambiguous_stop 1
**Watch/Hold plans (shadow) diagnostics:** edge vs buy&hold of the same stock 0.55 pp per closed trade; median stop distance 0.91 ATR (54/92 plans with the stop under 1 ATR(14)).
**Excluded (incoherent plan, e.g. stop not below every entry or risk below 0.5% of entry):** Watch/Hold plans (shadow) 17

⚠️ Fewer than 30 closed trades in at least one group: results are not statistically meaningful yet.

For reference only, not investment advice.
