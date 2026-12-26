# 📊 Paper Trading Review - 2026-12-26

Rules: limit entry at ideal buy valid 5 sessions; max hold 20 sessions; costs 10 bps per side; stop first when stop and target touch the same day. Paper simulation only.

| Group | Signals | Closed | Open | Fill rate | Win rate | Expectancy (R) | Avg return | Max DD (R) | Buy&hold | SPY |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Buy | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| Buy downgraded by guardrail (shadow) | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| Watch/Hold plans (shadow) | 115 | 52 | 35 | 85.53% | 7.69% | -0.83 | -1.84% | -49.90 | -2.38% | -0.99% |

**Sell/Reduce direction check (10 sessions):** 2 closed, hit rate 0.00%, avg change 10.65%.

**Watch/Hold plans (shadow) exits:** target 3, target_gap 1, stop 36, stop_gap 11, ambiguous_stop 1
**Watch/Hold plans (shadow) diagnostics:** edge vs buy&hold of the same stock 0.54 pp per closed trade; median stop distance 0.96 ATR (60/110 plans with the stop under 1 ATR(14)).
**Excluded (incoherent plan, e.g. stop not below every entry or risk below 0.5% of entry):** Watch/Hold plans (shadow) 17

⚠️ Fewer than 30 closed trades in at least one group: results are not statistically meaningful yet.

For reference only, not investment advice.
