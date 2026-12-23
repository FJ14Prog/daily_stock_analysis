# -*- coding: utf-8 -*-
"""Paper-trading evaluator: fills, exits, gaps, costs, no look-ahead, summary."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.services.paper_evaluator import (
    Bar,
    EvalConfig,
    dedupe_ledger,
    evaluate_signal,
    plan_quality_issues,
    render_summary_markdown,
    rows_to_csv,
    summarize,
)

SESSION = date(2026, 11, 2)  # Monday
ZERO_COST = EvalConfig(cost_bps=0.0, entry_valid_sessions=3, max_hold_sessions=5, direction_sessions=3)


def _days(n: int, start: date = SESSION):
    out, day = [], start
    while len(out) < n:
        day += timedelta(days=1)
        if day.weekday() < 5:
            out.append(day)
    return out


def _bars(ohlc):
    return [Bar(d, *values) for d, values in zip(_days(len(ohlc)), ohlc)]


def _signal(decision="buy", ideal=100.0, stop=95.0, target=110.0, **extra):
    record = {
        "session_date": SESSION.isoformat(), "ticker": "TEST", "decision": decision, "advice": decision.title(),
        "score": 70, "ideal_buy": ideal, "stop_loss": stop, "take_profit": target,
    }
    record.update(extra)
    return record


def test_session_day_bar_is_never_used() -> None:
    same_day = Bar(SESSION, 99, 120, 90, 100)  # would fill and hit target
    later = _bars([(105, 106, 104, 105)] * 5)
    row = evaluate_signal(_signal(), [same_day, *later], config=ZERO_COST)
    assert row["status"] == "not_filled"


def test_limit_fill_then_target() -> None:
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110), (110, 110, 109, 109)])
    row = evaluate_signal(_signal(), bars, config=ZERO_COST)
    assert row["status"] == "closed"
    assert row["entry_price"] == 100.0  # intraday at the limit
    assert row["exit_reason"] == "target" and row["exit_price"] == 110.0
    assert row["r_multiple"] == 2.0 and row["return_pct"] == 10.0
    assert row["hold_sessions"] == 2
    assert row["planned_rr"] == 2.0


def test_gap_below_limit_fills_at_open() -> None:
    bars = _bars([(98, 99, 97, 98)] * 5)
    row = evaluate_signal(_signal(), bars, config=ZERO_COST)
    assert row["entry_price"] == 98.0


def test_stop_gap_exits_at_open_not_stop() -> None:
    bars = _bars([(100, 101, 99, 100), (90, 91, 89, 90)])
    row = evaluate_signal(_signal(), bars, config=ZERO_COST)
    assert row["exit_reason"] == "stop_gap" and row["exit_price"] == 90.0
    assert row["r_multiple"] == -2.0  # worse than the planned -1R


def test_stop_and_target_same_bar_assumes_stop() -> None:
    bars = _bars([(100, 101, 99.5, 100), (100, 112, 94, 100)])
    row = evaluate_signal(_signal(), bars, config=ZERO_COST)
    assert row["exit_reason"] == "ambiguous_stop" and row["r_multiple"] == -1.0


def test_intraday_fill_does_not_count_same_bar_target() -> None:
    # Opens above the limit, dips to fill and also prints the target: order unknown.
    bars = _bars([(103, 111, 99, 104), (104, 105, 103, 104), (104, 105, 103, 104), (104, 105, 103, 104), (104, 105, 103, 104)])
    row = evaluate_signal(_signal(), bars, config=ZERO_COST)
    assert row["exit_reason"] == "timeout"
    assert row["exit_price"] == 104.0


def test_timeout_and_open_trade() -> None:
    flat = [(100, 101, 99, 100)] + [(101, 102, 100.5, 101)] * 4
    assert evaluate_signal(_signal(), _bars(flat), config=ZERO_COST)["exit_reason"] == "timeout"
    assert evaluate_signal(_signal(), _bars(flat[:3]), config=ZERO_COST)["status"] == "open"


def test_pending_entry_when_window_not_finished() -> None:
    assert evaluate_signal(_signal(), _bars([(105, 106, 104, 105)]), config=ZERO_COST)["status"] == "pending_entry"


def test_costs_reduce_result() -> None:
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)])
    row = evaluate_signal(_signal(), bars, config=EvalConfig(cost_bps=10, entry_valid_sessions=3, max_hold_sessions=5))
    # entry 100.10, exit 109.89
    assert row["return_pct"] == pytest.approx(9.7802, abs=1e-3)
    assert row["r_multiple"] == pytest.approx(1.958, abs=1e-3)


def test_split_inside_window_excludes_signal() -> None:
    bars = _bars([(100, 101, 99, 100), (100, 111, 100, 110)])
    row = evaluate_signal(_signal(), bars, config=ZERO_COST, split_days=[bars[1].day])
    assert row["status"] == "excluded_split"


def test_watch_plans_shadow_excluded_or_skipped() -> None:
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)])
    assert evaluate_signal(_signal("hold"), bars, config=ZERO_COST)["group"] == "shadow"
    # Levels present but out of order: counted as an incoherent plan, not hidden as no_plan.
    incoherent = evaluate_signal(_signal("hold", ideal=100, stop=101, target=110), bars, config=ZERO_COST)
    assert incoherent["group"] == "shadow"
    assert incoherent["status"] == "excluded_plan"
    assert "stop_not_below_entry" in incoherent["plan_issues"]
    # No entry level at all (e.g. "N/A"): still no_plan.
    missing = _signal("hold", ideal=None, stop=471.0, target=488.3)
    assert evaluate_signal(missing, bars, config=ZERO_COST)["status"] == "no_plan"


def test_real_jpm_watch_plan_with_stop_above_price_is_excluded() -> None:
    # 2026-12-01 JPM: entry 320.64 / secondary 320.47 / stop 331.07 / target 355.36.
    jpm = _signal("hold", ideal=320.64, stop=331.07, target=355.36, secondary_buy=320.47,
                  plan_violations=["stop_loss_not_below_entry_high", "hold_stop_loss_at_or_above_current_price"])
    row = evaluate_signal(jpm, _bars([(324, 326, 322, 324)] * 5), config=ZERO_COST)
    assert row["status"] == "excluded_plan"
    assert row["plan_issues"] == [
        "risk_below_min_pct",
        "stop_loss_not_below_entry_high",
        "stop_not_below_entry",
        "stop_not_below_secondary_entry",
    ]
    assert row["r_multiple"] is None


def test_invalid_buy_plan() -> None:
    bars = _bars([(100, 101, 99, 100)] * 5)
    row = evaluate_signal(_signal(stop=100.0), bars, config=ZERO_COST)
    assert row["status"] == "excluded_plan"
    assert "stop_not_below_entry" in row["plan_issues"]
    row = evaluate_signal(_signal(target=99.0), bars, config=ZERO_COST)
    assert row["status"] == "excluded_plan" and "target_not_above_entry" in row["plan_issues"]
    assert evaluate_signal(_signal(target=None), bars, config=ZERO_COST)["status"] == "invalid_plan"


def test_sell_direction_check() -> None:
    bars = _bars([(100, 101, 97, 98), (98, 99, 95, 96), (96, 97, 93, 94)])
    row = evaluate_signal(_signal("sell"), bars, config=ZERO_COST)
    assert row["group"] == "direction" and row["direction_correct"] is True
    assert row["benchmark_return_pct"] == -6.0


def test_benchmark_returns() -> None:
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)])
    spy = _bars([(500, 501, 499, 500), (500, 506, 499, 505)])
    row = evaluate_signal(_signal(), bars, config=ZERO_COST, benchmark_bars=spy)
    assert row["benchmark_return_pct"] == pytest.approx(6.7961, abs=1e-3)  # 103 -> 110
    assert row["spy_return_pct"] == 1.0


def test_dedupe_keeps_last_record_per_session_and_ticker() -> None:
    records = [_signal(score=50), _signal(score=60), _signal(ticker="MSFT")]
    out = dedupe_ledger(records)
    assert len(out) == 2
    assert [r["score"] for r in out if r["ticker"] == "TEST"] == [60]


def test_summary_and_rendering() -> None:
    win = evaluate_signal(_signal(), _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)]), config=ZERO_COST)
    loss = evaluate_signal(_signal(ticker="B"), _bars([(100, 101, 99, 100), (90, 91, 89, 90)]), config=ZERO_COST)
    summary = summarize([win, loss])
    buy = summary["buy"]
    assert buy["closed"] == 2 and buy["win_rate"] == 0.5
    assert buy["expectancy_r"] == 0.0  # (+2 - 2) / 2
    assert buy["max_drawdown_r"] == -2.0
    assert buy["small_sample"] is True
    text = render_summary_markdown(summary, as_of="2026-11-28", config=ZERO_COST)
    assert "# 📊 Paper Trading Review - 2026-11-28" in text
    assert "| Buy | 2 | 2 | 0 | 100.00% | 50.00% | 0.00 |" in text
    assert "not statistically meaningful" in text
    csv_text = rows_to_csv([win, loss])
    assert csv_text.splitlines()[0].startswith("session_date,ticker,decision")
    assert len(csv_text.splitlines()) == 3


def test_weekly_workflow_wiring() -> None:
    from pathlib import Path

    import yaml

    workflow = yaml.safe_load(Path(".github/workflows/paper-evaluation.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["evaluate"]
    assert job["permissions"] == {"contents": "write"}
    steps = {step["name"]: step for step in job["steps"]}
    assert steps["Checkout paper ledger branch"]["with"] == {"ref": "paper-ledger", "path": "paper-ledger"}
    assert "scripts/evaluate_paper_ledger.py" in steps["Evaluate ledger"]["run"]
    assert "evaluations.csv summary.md" in steps["Push evaluation"]["run"]
    triggers = workflow.get("on") or workflow.get(True)
    assert triggers["schedule"][0]["cron"].endswith("* * 6")


def test_script_writes_outputs_without_network(tmp_path, monkeypatch) -> None:
    import json

    import scripts.evaluate_paper_ledger as script

    ledger = tmp_path / "signals.jsonl"
    ledger.write_text(json.dumps(_signal()) + "\n", encoding="utf-8")
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)])
    monkeypatch.setattr(script, "fetch_bars", lambda symbol, start: (bars, []))
    assert script.main(["--ledger", str(ledger), "--cost-bps", "0"]) == 0
    assert (tmp_path / "evaluations.csv").read_text(encoding="utf-8").count("\n") == 2
    assert "Paper Trading Review" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_script_without_ledger_is_noop(tmp_path) -> None:
    import scripts.evaluate_paper_ledger as script

    assert script.main(["--ledger", str(tmp_path / "missing.jsonl")]) == 0


# --------------------------------------------------------------------------- plan quality


def test_incoherent_plans_are_excluded_before_simulation() -> None:
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)] + [(110, 110, 109, 109)] * 3)
    # Real 2026-11-24 NVDA shape: stop 148 above the secondary entry 145.
    nvda = _signal("hold", ideal=149.5, stop=148.0, target=172.5, secondary_buy=145.0,
                   plan_violations=["stop_loss_not_below_entry_low", "position_size_with_non_buy_decision"])
    row = evaluate_signal(nvda, bars, config=ZERO_COST)
    assert row["status"] == "excluded_plan"
    assert row["plan_issues"] == ["stop_loss_not_below_entry_low", "stop_not_below_secondary_entry"]
    assert row["planned_rr"] == pytest.approx(15.3333, abs=1e-4)
    assert row["r_multiple"] is None


def test_plan_quality_checks() -> None:
    # Non-structural notes do not exclude.
    ok = _signal(secondary_buy=97.0, plan_violations=["position_size_with_non_buy_decision", "risk_control_stop_mismatch"])
    assert plan_quality_issues(ok) == []
    # Computed checks work without guardrail codes (older ledger lines).
    assert plan_quality_issues(_signal(secondary_buy=94.0)) == ["stop_not_below_secondary_entry"]
    assert plan_quality_issues(_signal(stop=99.6)) == ["risk_below_min_pct"]
    # A secondary entry above the ideal (breakout entry) is not checked against the stop.
    assert plan_quality_issues(_signal(secondary_buy=103.0)) == []
    assert plan_quality_issues(_signal(plan_violations=["stop_loss_too_close_to_entry"])) == ["stop_loss_too_close_to_entry"]


def test_summary_counts_and_renders_exclusions() -> None:
    bars = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)] + [(110, 110, 109, 109)] * 3)
    good = evaluate_signal(_signal("hold"), bars, config=ZERO_COST)
    bad = evaluate_signal(_signal("hold", secondary_buy=94.0), bars, config=ZERO_COST)
    summary = summarize([good, bad])
    shadow = summary["shadow"]
    assert shadow["signals"] == 2 and shadow["closed"] == 1 and shadow["excluded_plan"] == 1
    assert shadow["expectancy_r"] == 2.0
    text = render_summary_markdown(summary, as_of="2026-11-28", config=ZERO_COST)
    assert "Excluded (incoherent plan" in text and "Watch/Hold plans (shadow) 1" in text
    assert "stop_not_below_secondary_entry" in rows_to_csv([bad])


def test_stop_distance_in_atr_and_edge_vs_buy_hold() -> None:
    # 15 sessions of history before the signal with a true range of 2.0 each.
    history = [Bar(SESSION - timedelta(days=20 - i), 100.0, 101.0, 99.0, 100.0) for i in range(15)]
    forward = _bars([(103, 104, 99.5, 102), (102, 111, 101, 110)] + [(110, 110, 109, 109)] * 3)
    row = evaluate_signal(_signal("hold"), history + forward, config=ZERO_COST)
    assert row["stop_atr"] == 2.5  # (100 - 95) / ATR 2.0
    assert row["status"] == "closed"

    short = evaluate_signal(_signal("hold"), forward, config=ZERO_COST)
    assert short["stop_atr"] is None  # not enough history: no ATR

    summary = summarize([row, short])
    shadow = summary["shadow"]
    assert shadow["median_stop_atr"] == 2.5
    assert shadow["tight_stops"] == 0 and shadow["stops_measured"] == 1
    expected_edge = (float(row["return_pct"]) - float(row["benchmark_return_pct"]) + float(short["return_pct"]) - float(short["benchmark_return_pct"])) / 2
    assert shadow["edge_vs_buy_hold_pct"] == pytest.approx(expected_edge, abs=1e-3)
    text = render_summary_markdown(summary, as_of="2026-12-12", config=ZERO_COST)
    assert "**Watch/Hold plans (shadow) diagnostics:** edge vs buy&hold of the same stock" in text
    assert "median stop distance 2.50 ATR (0/1 plans with the stop under 1 ATR(14))" in text
    assert "stop_atr" in rows_to_csv([row]).splitlines()[0]


def test_downgraded_buy_is_its_own_group() -> None:
    from src.services.paper_evaluator import GROUP_DOWNGRADED_BUY, classify

    record = _signal(decision="hold", raw_decision="buy", raw_score=66, downgrade_reason="buy_near_resistance")
    assert classify(record) == GROUP_DOWNGRADED_BUY
    assert classify(_signal(decision="hold")) == "shadow"  # plain watch plan unchanged
    bars = _bars([(101, 102, 99, 100), (100, 111, 100, 110)])
    row = evaluate_signal(record, bars, config=ZERO_COST)
    assert row["group"] == GROUP_DOWNGRADED_BUY
    summary = summarize([row])
    assert summary[GROUP_DOWNGRADED_BUY]["signals"] == 1
    assert "Buy downgraded by guardrail (shadow)" in render_summary_markdown(summary, as_of="2026-11-28", config=ZERO_COST)


def test_excluded_session_records_are_dropped() -> None:
    from src.services.paper_evaluator import EXCLUDED_SESSIONS

    assert "2026-12-22" in EXCLUDED_SESSIONS
    kept = dedupe_ledger([
        _signal(session_date="2026-12-22", ticker="NVDA"),
        _signal(session_date="2026-12-21", ticker="NVDA"),
    ])
    assert [r["session_date"] for r in kept] == ["2026-12-21"]
