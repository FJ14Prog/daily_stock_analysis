# -*- coding: utf-8 -*-
"""
End-of-day backfill for US sessions that Yahoo has not published yet.

Sources, in order: Financial Modeling Prep (``FMP_API_KEY``), then Alpha
Vantage (``AV_BACKFILL_API_KEY``) for stocks the FMP free plan does not cover
(LLY is "Premium" on FMP Basic, 2026-12-28).  The Alpha Vantage key uses its own
variable on purpose: ``ALPHAVANTAGE_API_KEY`` would also enable the regular
AlphaVantageFetcher, which runs ahead of Yahoo and would spend the 25 free
calls/day on routine requests.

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
_AV_URL = "https://www.alphavantage.co/query"
_LOOKBACK_DAYS = 10

FmpBar = Dict[str, Any]

_cache: Dict[Tuple[str, str], Optional[Tuple[FmpBar, FmpBar]]] = {}
_cache_lock = threading.Lock()


def _api_key() -> Optional[str]:
    key = (os.getenv("FMP_API_KEY") or "").strip()
    return key or None


def _av_api_key() -> Optional[str]:
    key = (os.getenv("AV_BACKFILL_API_KEY") or "").strip()
    return key or None


def is_fmp_configured() -> bool:
    return _api_key() is not None


def _to_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_bar(raw: Any, source: str = "fmp") -> Optional[FmpBar]:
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
        "source": source,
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


def _request_av_bars(symbol: str, api_key: str) -> list:
    params = {"function": "TIME_SERIES_DAILY", "symbol": symbol, "outputsize": "compact", "apikey": api_key}
    resp = requests.get(_AV_URL, params=params, timeout=15)
    resp.raise_for_status()
    payload = resp.json()
    series = payload.get("Time Series (Daily)") if isinstance(payload, dict) else None
    if not isinstance(series, dict):
        # Rate limit / premium notices come back as {"Note"|"Information"|"Error Message": ...}.
        message = ""
        if isinstance(payload, dict):
            message = payload.get("Note") or payload.get("Information") or payload.get("Error Message") or ""
        raise ValueError(str(message or "unexpected payload")[:200])
    return [
        {
            "date": day,
            "open": values.get("1. open"),
            "high": values.get("2. high"),
            "low": values.get("3. low"),
            "close": values.get("4. close"),
            "volume": values.get("5. volume"),
        }
        for day, values in series.items()
        if isinstance(values, dict)
    ]


def _describe_error(exc: Exception) -> str:
    """Short, key-free description of a request failure."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is not None:
        body = ""
        try:
            body = (response.text or "").strip().replace("\n", " ")[:120]
        except Exception:
            body = ""
        return f"HTTP {status}: {body}" if body else f"HTTP {status}"
    if isinstance(exc, ValueError):
        return f"ValueError: {str(exc)[:120]}"
    return type(exc).__name__


def _session_pair(bars: list, session_date: date) -> Optional[Tuple[FmpBar, FmpBar]]:
    session_bar = next((bar for bar in bars if bar["date"] == session_date), None)
    earlier = sorted((bar for bar in bars if bar["date"] < session_date), key=lambda bar: bar["date"])
    if session_bar is None or not earlier:
        return None
    return session_bar, earlier[-1]


def _fetch_from_fmp(symbol: str, session_date: date, api_key: str) -> Optional[Tuple[FmpBar, FmpBar]]:
    try:
        bars = [bar for bar in (_parse_bar(raw, "fmp") for raw in _request_bars(symbol, session_date, api_key)) if bar]
    except Exception as exc:  # network, HTTP status, JSON, payload errors
        logger.warning("[FMP] %s: request failed for session %s: %s", symbol, session_date, _describe_error(exc))
        return None
    pair = _session_pair(bars, session_date)
    if pair is None:
        logger.warning("[FMP] %s: no bar for session %s", symbol, session_date)
    else:
        logger.info("[FMP] %s: backfilled session %s", symbol, session_date)
    return pair


def _fetch_from_alpha_vantage(symbol: str, session_date: date, api_key: str) -> Optional[Tuple[FmpBar, FmpBar]]:
    try:
        raw_bars = _request_av_bars(symbol, api_key)
    except Exception as exc:
        logger.warning("[AlphaVantage backfill] %s: request failed for session %s: %s", symbol, session_date, _describe_error(exc))
        return None
    bars = [bar for bar in (_parse_bar(raw, "alphavantage") for raw in raw_bars) if bar]
    pair = _session_pair(bars, session_date)
    if pair is None:
        logger.warning("[AlphaVantage backfill] %s: no bar for session %s", symbol, session_date)
    else:
        logger.info("[AlphaVantage backfill] %s: backfilled session %s", symbol, session_date)
    return pair


def fetch_session_bars(symbol: str, session_date: date) -> Optional[Tuple[FmpBar, FmpBar]]:
    """
    Return ``(session_bar, previous_bar)`` for ``symbol``, or ``None``.

    Tries FMP, then Alpha Vantage for stocks (not ``^`` indices).  ``session_bar``
    is dated exactly ``session_date`` and carries ``source``; ``previous_bar``
    is the latest bar before it.  Any failure (no key, HTTP error, missing
    session) returns ``None`` so callers keep their existing behaviour.  Each
    (symbol, session) pair is requested at most once per process.
    """
    fmp_key = _api_key()
    av_key = _av_api_key()
    if not (fmp_key or av_key) or not symbol or session_date is None:
        return None
    cache_key = (symbol.strip().upper(), session_date.isoformat())
    with _cache_lock:
        if cache_key in _cache:
            return _cache[cache_key]

    result: Optional[Tuple[FmpBar, FmpBar]] = None
    if fmp_key:
        result = _fetch_from_fmp(cache_key[0], session_date, fmp_key)
    if result is None and av_key and not cache_key[0].startswith("^"):
        result = _fetch_from_alpha_vantage(cache_key[0], session_date, av_key)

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
    source = RealtimeSource.ALPHA_VANTAGE if session_bar.get("source") == "alphavantage" else RealtimeSource.FMP
    return dataclasses.replace(
        quote,
        source=source,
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
