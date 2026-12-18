# -*- coding: utf-8 -*-
"""Mark news dates that cannot be true.

2026-12-14 (AAPL): the report generated at 22:41 UTC on 2026-12-14 tagged its
"Latest News" and a catalyst ``[2026-12-15]`` while every cited source was
undated. A news item cannot carry a date after the report was generated unless
a source given to the model is itself dated that day (sites in Asian time
zones publish "tomorrow" in UTC terms). Such dates are replaced with an
"unverified" tag and the report says so in its data limitations.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from typing import Any, Iterable, Optional, Set

from src.report_language import normalize_report_language

logger = logging.getLogger(__name__)

_BRACKET_DATE_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2})\]")

_UNVERIFIED_TAG = {
    "zh": "[日期未核实]",
    "en": "[date unverified]",
    "ko": "[날짜 미확인]",
}


def _note(language: str, count: int, dates: Iterable[str]) -> str:
    shown = ", ".join(sorted(set(dates)))
    if language == "zh":
        return f"⚠️ {count} 处新闻日期晚于报告生成时间且不在所给来源中（{shown}），已标记为日期未核实。"
    if language == "ko":
        return f"⚠️ 보고서 생성 시점 이후이며 제공된 출처에도 없는 뉴스 날짜 {count}건({shown})을 미확인으로 표시했습니다."
    return (
        f"⚠️ {count} news date(s) later than the report time and not found in the given sources "
        f"({shown}) were marked unverified."
    )


def _source_dates(result: Any) -> Set[str]:
    payload = getattr(result, "news_sources", None)
    items = payload.get("items") if isinstance(payload, dict) else None
    dates: Set[str] = set()
    for item in items or []:
        if isinstance(item, dict) and item.get("date"):
            dates.add(str(item["date"])[:10])
    return dates


def _parse(text: str) -> Optional[date]:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def apply_future_news_date_guard(
    result: Any,
    *,
    now: Optional[datetime] = None,
    report_language: Optional[str] = None,
) -> int:
    """Replace impossible ``[YYYY-MM-DD]`` dates in the news section; returns how many."""
    try:
        dashboard = getattr(result, "dashboard", None)
        intelligence = dashboard.get("intelligence") if isinstance(dashboard, dict) else None
        if not isinstance(intelligence, (dict, list)):
            return 0
        limit = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
        allowed = _source_dates(result)
        language = normalize_report_language(report_language or getattr(result, "report_language", "en"))
        tag = _UNVERIFIED_TAG.get(language, _UNVERIFIED_TAG["en"])
        replaced: list = []

        def fix_text(text: str) -> str:
            def repl(match: "re.Match[str]") -> str:
                raw = match.group(1)
                day = _parse(raw)
                if day is not None and day > limit and raw not in allowed:
                    replaced.append(raw)
                    return tag
                return match.group(0)

            return _BRACKET_DATE_RE.sub(repl, text)

        def walk(node: Any) -> Any:
            if isinstance(node, str):
                return fix_text(node)
            if isinstance(node, list):
                return [walk(item) for item in node]
            if isinstance(node, dict):
                return {key: walk(value) for key, value in node.items()}
            return node

        dashboard["intelligence"] = walk(intelligence)
        if not replaced:
            return 0
        phase_decision = dashboard.get("phase_decision")
        if not isinstance(phase_decision, dict):
            phase_decision = {}
            dashboard["phase_decision"] = phase_decision
        limitations = phase_decision.get("data_limitations")
        if not isinstance(limitations, list):
            limitations = []
        note = _note(language, len(replaced), replaced)
        if note not in limitations:
            limitations.append(note)
        phase_decision["data_limitations"] = limitations
        logger.info("[news_date_guard] %s: %s future date(s) marked: %s", getattr(result, "code", ""), len(replaced), replaced)
        return len(replaced)
    except Exception as exc:  # pragma: no cover - never block a report
        logger.warning("[news_date_guard] skipped: %s", exc)
        return 0
