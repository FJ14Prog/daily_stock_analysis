# -*- coding: utf-8 -*-
"""Ex-dividend notice on the analysed session (mechanical drop, not news)."""

from types import SimpleNamespace

from src.ex_dividend_guardrail import apply_ex_dividend_notice, detect_ex_dividend, render_ex_dividend_note

CTX = {
    "earnings": {
        "data": {
            "dividend": {
                "currency": "USD",
                "events": [
                    {"ex_dividend_date": "2026-12-01", "cash_dividend_per_share": 0.53},
                    {"ex_dividend_date": "2026-09-15", "cash_dividend_per_share": 0.53},
                ],
            }
        }
    }
}


def test_detects_only_on_the_ex_date() -> None:
    assert detect_ex_dividend(CTX, "2026-12-01", "95.41") == {"date": "2026-12-01", "amount": 0.53, "pct": 0.56}
    assert detect_ex_dividend(CTX, "2026-12-02", "95.41") is None
    assert detect_ex_dividend({}, "2026-12-01") is None
    assert detect_ex_dividend(CTX, "2026-12-01")["pct"] is None


def test_note_text() -> None:
    event = {"date": "2026-12-01", "amount": 0.53, "pct": 0.56}
    assert render_ex_dividend_note(event, "en", "USD") == (
        "ℹ️ Ex-dividend on the analysed session 2026-12-01: 0.53 USD per share (~0.56% of the previous "
        "close). Part of the day's price change is this mechanical adjustment, not news."
    )


def test_apply_adds_limitation_once() -> None:
    result = SimpleNamespace(
        code="KO", report_language="en",
        market_snapshot={"date": "2026-12-01", "prev_close": "95.41"},
        dashboard={"phase_decision": {"data_limitations": ["Chip data unavailable"]}},
    )
    assert apply_ex_dividend_notice(result, CTX) == ["ex_dividend_flagged"]
    apply_ex_dividend_notice(result, CTX)
    notes = result.dashboard["phase_decision"]["data_limitations"]
    assert len(notes) == 2 and notes[0].startswith("ℹ️ Ex-dividend on the analysed session 2026-12-01")
    assert result.dashboard["ex_dividend_event"]["amount"] == 0.53
    other_day = SimpleNamespace(code="KO", report_language="en", market_snapshot={"date": "2026-12-02"}, dashboard={})
    assert apply_ex_dividend_notice(other_day, CTX) == []
