# -*- coding: utf-8 -*-
"""Flag reports whose price data is older than the session they describe.

2026-12-22: Yahoo had no valid bar for the 22nd (NaN rows). The quote fell back
to the 21st, the report was titled "2026-12-22" and the paper ledger recorded
seven signals for the 22nd built on the 21st's prices. When the latest valid
quote date is earlier than the session being reported, the report says so at
the top of the stock card and the paper ledger skips the record.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Optional

from src.report_language import normalize_report_language

logger = logging.getLogger(__name__)

STALE_SESSION_KEY = "stale_session"


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _note(language: str, expected: date, data_date: date) -> str:
    if language == "zh":
        return (
            f"⚠️ 数据过期：行情源没有 {expected.isoformat()} 的有效数据，本分析使用的是 "
            f"{data_date.isoformat()} 的价格，结论不代表 {expected.isoformat()} 交易日。"
        )
    if language == "ko":
        return (
            f"⚠️ 오래된 데이터: 시세 제공처에 {expected.isoformat()} 유효 데이터가 없어 "
            f"{data_date.isoformat()} 가격으로 분석했습니다. {expected.isoformat()} 거래일 결론이 아닙니다."
        )
    return (
        f"⚠️ Stale data: the price source has no valid data for {expected.isoformat()}; "
        f"this analysis uses prices from {data_date.isoformat()} and does not describe "
        f"the {expected.isoformat()} session."
    )


def apply_stale_session_notice(
    result: Any,
    *,
    quote_date: Any,
    expected_session: Any,
    report_language: Optional[str] = None,
) -> bool:
    """Mark ``result`` when its quote is older than ``expected_session``; returns True if marked."""
    try:
        data_date = _as_date(quote_date)
        expected = _as_date(expected_session)
        if data_date is None or expected is None or data_date >= expected:
            return False
        language = normalize_report_language(report_language or getattr(result, "report_language", "en"))
        note = _note(language, expected, data_date)
        dashboard = result.dashboard if isinstance(getattr(result, "dashboard", None), dict) else {}
        result.dashboard = dashboard
        dashboard[STALE_SESSION_KEY] = {
            "expected_session": expected.isoformat(),
            "data_date": data_date.isoformat(),
        }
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
        core = dashboard.get("core_conclusion")
        if isinstance(core, dict):
            sentence = str(core.get("one_sentence") or "")
            if not sentence.startswith("⚠️"):
                core["one_sentence"] = f"{note} {sentence}".strip()
        logger.warning(
            "[stale_session] %s: data %s < expected session %s",
            getattr(result, "code", ""),
            data_date,
            expected,
        )
        return True
    except Exception as exc:  # pragma: no cover - never block a report
        logger.warning("[stale_session] skipped: %s", exc)
        return False


def is_stale_session(result: Any) -> bool:
    dashboard = getattr(result, "dashboard", None)
    return isinstance(dashboard, dict) and isinstance(dashboard.get(STALE_SESSION_KEY), dict)
