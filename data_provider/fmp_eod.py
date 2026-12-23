# -*- coding: utf-8 -*-
"""
FMP end-of-day backfill for US sessions that Yahoo has not published yet.

Yahoo sometimes has no valid daily bar for the session being reported
(2026-12-22: every US index and stock came back with NaN prices).  This module
fetches that one session from Financial Modeling Prep's stable EOD endpoint so
the report can still use the correct session.  It is a narrow backfill, not a
general data source: callers only use it when Yahoo's latest valid bar is
older than the expected session.

Free plan: 250 calls/day.  Each (symbol, session) pair is requested at most
once per process.  Without ``FMP_API_KEY`` every call returns ``None``.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import os
import threading
from datetime import date, timedelta
from typing import Any, Dict, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

_FMP_EOD_URL = "https://financialmodelingprep.com/stable/historical-price-eod/full"
_LOOKBACK_DAYS = 10

FmpBar = Dict[str, Any]

_cache: Dict[Tuple[str, str], Optional[Tuple[FmpBar, FmpBar]]] = {}
_cache_lock = threading.Lock()


def _api_key() -> Optional[str]:
    key = (os.getenv("FMP_API_KEY") or "").strip()
    return key or None


def is_fmp_configured() -> bool:
    return _api_key() is not None


def _to_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_bar(raw: Any) -> Optional[FmpBar]:
    if not isinstance(raw, dict):
        return None
    try:
        bar_date = date.fromisoformat(str(raw.get("date") or "")[:10])
    except ValueError:
        return None
    close = _to_float(raw.get("close"))
    if close is None or close <= 0:
        return None
    open_ = _to_float(raw.get("open"))
    high = _to_float(raw.get("high"))
    low = _to_float(raw.get("low"))
    if high is not None and low is not None and high < low:
        return None
    volume = _to_float(raw.get("volume"))
    return {
        "date": bar_date,
        "open": open_ if open_ is not None else close,
        "high": high if high is not None else close,
        "low": low if low is not None else close,
        "close": close,
        "volume": volume if volume is not None and volume >= 0 else 0.0,
    }


def _request_bars(symbol: str, session_date: date, api_key: str) -> list:
    params = {
        "symbol": symbol,
        "from": (session_date - timedelta(days=_LOOKBACK_DAYS)).isoformat(),
        "to": session_date.isoformat(),
        "apikey": api_key,
    }
    resp = requests.get(_FMP_EOD_URL, params=params, timeout=15)
    resp.raise_for_status()
    payload = resp.json()
    if isinstance(payload, dict):
        # Errors come back as {"Error Message": "..."}; never log the URL (key).
        message = payload.get("Error Message") or payload.get("error") or "unexpected payload"
        raise ValueError(str(message)[:200])
    return payload if isinstance(payload, list) else []


def fetch_session_bars(symbol: str, session_date: date) -> Optional[Tuple[FmpBar, FmpBar]]:
    """
    Return ``(session_bar, previous_bar)`` for ``symbol`` from FMP, or ``None``.

    ``session_bar`` is dated exactly ``session_date``; ``previous_bar`` is the
    latest bar before it.  Any failure (no key, HTTP error, missing session)
    returns ``None`` so callers keep their existing behaviour.
    """
    api_key = _api_key()
    if not api_key or not symbol or session_date is None:
        return None
    cache_key = (symbol.strip().upper(), session_date.isoformat())
    with _cache_lock:
        if cache_key in _cache:
            return _cache[cache_key]

    result: Optional[Tuple[FmpBar, FmpBar]] = None
    try:
        bars = [bar for bar in (_parse_bar(raw) for raw in _request_bars(cache_key[0], session_date, api_key)) if bar]
        session_bar = next((bar for bar in bars if bar["date"] == session_date), None)
        earlier = sorted((bar for bar in bars if bar["date"] < session_date), key=lambda bar: bar["date"])
        if session_bar is not None and earlier:
            result = (session_bar, earlier[-1])
            logger.info("[FMP] %s: backfilled session %s", cache_key[0], session_date)
        else:
            logger.warning("[FMP] %s: no bar for session %s", cache_key[0], session_date)
    except Exception as exc:  # network, HTTP status, JSON, payload errors
        logger.warning("[FMP] %s: request failed for session %s: %s", cache_key[0], session_date, type(exc).__name__)

    with _cache_lock:
        _cache[cache_key] = result
    return result


def backfill_quote(quote: Any, symbol: str, session_date: date) -> Any:
    """
    Return a copy of ``quote`` priced from FMP's ``session_date`` bar.

    Used when the realtime quote belongs to an older session than the one being
    reported.  Returns ``quote`` unchanged when FMP has no bar for the session.
    """
    bars = fetch_session_bars(symbol, session_date)
    if bars is None:
        return quote
    session_bar, prev_bar = bars
    price = session_bar["close"]
    prev_close = prev_bar["close"]
    change = price - prev_close
    from .realtime_types import RealtimeSource

    previous_source = getattr(getattr(quote, "source", None), "value", None)
    return dataclasses.replace(
        quote,
        source=RealtimeSource.FMP,
        fallback_from=previous_source or getattr(quote, "fallback_from", None),
        quote_date=session_date.isoformat(),
        provider_timestamp=None,
        is_stale=None,
        stale_seconds=None,
        price=price,
        change_pct=round(change / prev_close * 100, 2),
        change_amount=round(change, 4),
        volume=int(session_bar["volume"]),
        amount=None,
        volume_ratio=None,
        amplitude=round((session_bar["high"] - session_bar["low"]) / prev_close * 100, 2),
        open_price=session_bar["open"],
        high=session_bar["high"],
        low=session_bar["low"],
        pre_close=prev_close,
    )


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
