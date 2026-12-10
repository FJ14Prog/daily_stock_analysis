# -*- coding: utf-8 -*-
"""Ex-dividend notice: part of a session's drop is the dividend adjustment.

On the ex-dividend date the price opens lower by roughly the dividend amount
(2026-12-01: KO 0.53 USD ≈ 0.55 % of its −1.50 % day). Without this context the
model attributes the whole move to news. Uses the yfinance dividend events in
``fundamental_context['earnings'].dividend.events``.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from src.report_language import normalize_report_language

logger = logging.getLogger(__name__)

_NOTES: Dict[str, str] = {
    "en": (
        "ℹ️ Ex-dividend on the analysed session {day}: {amount} per share{pct}. Part of the day's "
        "price change is this mechanical adjustment, not news."
    ),
    "zh": "ℹ️ 本次分析的交易日 {day} 为除息日：每股派息 {amount}{pct}，当日价格变动中有一部分是除息调整，并非消息面所致。",
    "ko": "ℹ️ 분석 거래일 {day}은(는) 배당락일입니다: 주당 {amount}{pct}. 당일 가격 변동 일부는 뉴스가 아닌 배당락 조정입니다.",
}
_PCT: Dict[str, str] = {"en": " (~{pct:.2f}% of the previous close)", "zh": "（约为前收盘价的 {pct:.2f}%）", "ko": " (전일 종가의 약 {pct:.2f}%)"}


def detect_ex_dividend(
    fundamental_context: Optional[Mapping[str, Any]],
    session: Any,
    prev_close: Any = None,
) -> Optional[Dict[str, Any]]:
    """Return ``{date, amount, pct}`` when ``session`` is an ex-dividend date, else None."""
    day = _as_date(session)
    if day is None:
        return None
    for event in _dividend_events(fundamental_context):
        if _as_date(event.get("ex_dividend_date") or event.get("event_date")) != day:
            continue
        amount = _positive(event.get("cash_dividend_per_share"))
        if amount is None:
            return None
        base = _positive(prev_close)
        return {
            "date": day.isoformat(),
            "amount": round(amount, 4),
            "pct": round(amount / base * 100, 2) if base else None,
        }
    return None


def render_ex_dividend_note(event: Mapping[str, Any], language: str = "en", currency: Optional[str] = None) -> str:
    language = normalize_report_language(language)
    amount = f"{event['amount']:.2f}" + (f" {currency}" if currency else "")
    pct = _PCT.get(language, _PCT["en"]).format(pct=event["pct"]) if event.get("pct") is not None else ""
    return _NOTES.get(language, _NOTES["en"]).format(day=event["date"], amount=amount, pct=pct)


def apply_ex_dividend_notice(
    result: Any,
    fundamental_context: Optional[Mapping[str, Any]],
    *,
    session: Any = None,
    report_language: Optional[str] = None,
) -> List[str]:
    """Add the ex-dividend note to the report's data limitations; returns adjustment codes."""
    try:
        snapshot = getattr(result, "market_snapshot", None) or {}
        day = session or (snapshot.get("date") if isinstance(snapshot, Mapping) else None)
        prev_close = snapshot.get("prev_close") if isinstance(snapshot, Mapping) else None
        event = detect_ex_dividend(fundamental_context, day, prev_close)
    except Exception as exc:  # pragma: no cover - never block a report
        logger.warning("[ex_dividend] skipped: %s", exc)
        return []
    if event is None:
        return []
    language = normalize_report_language(report_language or getattr(result, "report_language", "en"))
    note = render_ex_dividend_note(event, language, _currency(fundamental_context))
    dashboard = result.dashboard if isinstance(getattr(result, "dashboard", None), dict) else {}
    result.dashboard = dashboard
    phase_decision = dashboard.get("phase_decision")
    if not isinstance(phase_decision, dict):
        phase_decision = {}
        dashboard["phase_decision"] = phase_decision
    limitations = phase_decision.get("data_limitations")
    if not isinstance(limitations, list):
        limitations = []
    if note not in limitations:
        limitations.insert(0, note)
    phase_decision["data_limitations"] = limitations
    dashboard["ex_dividend_event"] = dict(event)
    logger.info("[ex_dividend] %s %s", getattr(result, "code", ""), event)
    return ["ex_dividend_flagged"]


def _dividend_payload(context: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    if not isinstance(context, Mapping):
        return {}
    earnings = context.get("earnings")
    if not isinstance(earnings, Mapping):
        return {}
    data = earnings.get("data") if isinstance(earnings.get("data"), Mapping) else earnings
    dividend = data.get("dividend") if isinstance(data, Mapping) else None
    return dividend if isinstance(dividend, Mapping) else {}


def _dividend_events(context: Optional[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    events = _dividend_payload(context).get("events")
    return [event for event in events if isinstance(event, Mapping)] if isinstance(events, list) else []


def _currency(context: Optional[Mapping[str, Any]]) -> Optional[str]:
    value = _dividend_payload(context).get("currency")
    return str(value) if value else None


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _positive(value: Any) -> Optional[float]:
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None
