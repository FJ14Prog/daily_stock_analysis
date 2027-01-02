# 📊 Paper Trading Review - 2027-01-02

Rules: limit entry at ideal buy valid 5 sessions; max hold 20 sessions; costs 10 bps per side; stop first when stop and target touch the same day. Paper simulation only.

| Group | Signals | Closed | Open | Fill rate | Win rate | Expectancy (R) | Avg return | Max DD (R) | Buy&hold | SPY |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Buy | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| Buy downgraded by guardrail (shadow) | 8 | 1 | 7 | 100.00% | 0.00% | -1.11 | -1.96% | -1.11 | -1.72% | -1.93% |
| Watch/Hold plans (shadow) | 133 | 56 | 38 | 79.63% | 7.14% | -0.84 | -1.97% | -52.27 | -2.46% | -1.05% |

**Sell/Reduce direction check (10 sessions):** 5 closed, hit rate 0.00%, avg change 10.18%.

**Buy downgraded by guardrail (shadow) exits:** stop 1
**Watch/Hold plans (shadow) exits:** target 3, target_gap 1, stop 40, stop_gap 11, ambiguous_stop 1
**Buy downgraded by guardrail (shadow) diagnostics:** edge vs buy&hold of the same stock -0.24 pp per closed trade; median stop distance 1.24 ATR (3/8 plans with the stop under 1 ATR(14)).
**Watch/Hold plans (shadow) diagnostics:** edge vs buy&hold of the same stock 0.50 pp per closed trade; median stop distance 0.97 ATR (67/128 plans with the stop under 1 ATR(14)).
**Excluded (incoherent plan, e.g. stop not below every entry or risk below 0.5% of entry):** Watch/Hold plans (shadow) 17

⚠️ Fewer than 30 closed trades in at least one group: results are not statistically meaningful yet.

For reference only, not investment advice.
