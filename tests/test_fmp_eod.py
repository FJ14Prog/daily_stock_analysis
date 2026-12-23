# -*- coding: utf-8 -*-
"""Tests for the FMP end-of-day backfill of US sessions missing on Yahoo."""
import os
import sys
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

if 'fake_useragent' not in sys.modules:
    sys.modules['fake_useragent'] = MagicMock()

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from data_provider import fmp_eod  # noqa: E402
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote  # noqa: E402

SESSION = date(2026, 12, 22)
AAPL_PAYLOAD = [
    {"symbol": "AAPL", "date": "2026-12-22", "open": 345.03, "high": 345.62, "low": 340.72,
     "close": 341.54, "volume": 32543793},
    {"symbol": "AAPL", "date": "2026-12-21", "open": 336.2, "high": 342.59, "low": 336.0,
     "close": 342.01, "volume": 39085316},
    {"symbol": "AAPL", "date": "2026-12-18", "open": 331.72, "high": 338.8, "low": 326.33,
     "close": 337.76, "volume": 146212119},
]


def _response(payload):
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


class TestFetchSessionBars(unittest.TestCase):
    def setUp(self):
        fmp_eod.clear_cache()
        self.addCleanup(fmp_eod.clear_cache)
        env = patch.dict(os.environ, {"FMP_API_KEY": "test-key"})
        env.start()
        self.addCleanup(env.stop)

    @patch('data_provider.fmp_eod.requests.get')
    def test_returns_session_and_previous_bar(self, mock_get):
        mock_get.return_value = _response(AAPL_PAYLOAD)
        session_bar, prev_bar = fmp_eod.fetch_session_bars("aapl", SESSION)
        self.assertEqual(session_bar["date"], SESSION)
        self.assertAlmostEqual(session_bar["close"], 341.54)
        self.assertAlmostEqual(session_bar["low"], 340.72)
        self.assertEqual(prev_bar["date"], date(2026, 12, 21))
        params = mock_get.call_args.kwargs["params"]
        self.assertEqual(params["symbol"], "AAPL")
        self.assertEqual(params["to"], "2026-12-22")

    @patch('data_provider.fmp_eod.requests.get')
    def test_result_is_cached_per_symbol_and_session(self, mock_get):
        mock_get.return_value = _response(AAPL_PAYLOAD)
        fmp_eod.fetch_session_bars("AAPL", SESSION)
        fmp_eod.fetch_session_bars("AAPL", SESSION)
        self.assertEqual(mock_get.call_count, 1)

    @patch('data_provider.fmp_eod.requests.get')
    def test_missing_session_returns_none(self, mock_get):
        mock_get.return_value = _response(AAPL_PAYLOAD[1:])
        self.assertIsNone(fmp_eod.fetch_session_bars("AAPL", SESSION))

    @patch('data_provider.fmp_eod.requests.get')
    def test_error_payload_and_http_failure_return_none(self, mock_get):
        mock_get.return_value = _response({"Error Message": "Invalid API KEY."})
        self.assertIsNone(fmp_eod.fetch_session_bars("AAPL", SESSION))
        fmp_eod.clear_cache()
        mock_get.side_effect = ConnectionError("down")
        self.assertIsNone(fmp_eod.fetch_session_bars("AAPL", SESSION))

    @patch('data_provider.fmp_eod.requests.get')
    def test_invalid_session_bar_is_rejected(self, mock_get):
        bad = dict(AAPL_PAYLOAD[0], close=float("nan"))
        mock_get.return_value = _response([bad] + AAPL_PAYLOAD[1:])
        self.assertIsNone(fmp_eod.fetch_session_bars("AAPL", SESSION))

    @patch('data_provider.fmp_eod.requests.get')
    def test_without_api_key_no_request(self, mock_get):
        with patch.dict(os.environ, {"FMP_API_KEY": ""}):
            self.assertIsNone(fmp_eod.fetch_session_bars("AAPL", SESSION))
        mock_get.assert_not_called()


class TestBackfillQuote(unittest.TestCase):
    def _stale_quote(self):
        return UnifiedRealtimeQuote(
            code="AAPL", name="Apple Inc.", source=RealtimeSource.YFINANCE, quote_date="2026-12-21",
            price=342.01, pre_close=336.2, change_pct=1.73, volume=39085316, pe_ratio=40.1,
        )

    def test_reprices_quote_from_fmp_session(self):
        bars = fmp_eod._parse_bar(AAPL_PAYLOAD[0]), fmp_eod._parse_bar(AAPL_PAYLOAD[1])
        with patch('data_provider.fmp_eod.fetch_session_bars', return_value=bars):
            quote = fmp_eod.backfill_quote(self._stale_quote(), "AAPL", SESSION)
        self.assertEqual(quote.source, RealtimeSource.FMP)
        self.assertEqual(quote.fallback_from, "yfinance")
        self.assertEqual(quote.quote_date, "2026-12-22")
        self.assertAlmostEqual(quote.price, 341.54)
        self.assertAlmostEqual(quote.pre_close, 342.01)
        self.assertAlmostEqual(quote.change_pct, -0.14)
        self.assertEqual(quote.volume, 32543793)
        self.assertAlmostEqual(quote.pe_ratio, 40.1)  # non-price fields kept

    def test_unchanged_when_fmp_has_no_bar(self):
        stale = self._stale_quote()
        with patch('data_provider.fmp_eod.fetch_session_bars', return_value=None):
            self.assertIs(fmp_eod.backfill_quote(stale, "AAPL", SESSION), stale)


class TestPipelineQuoteBackfill(unittest.TestCase):
    def setUp(self):
        from src.core.pipeline import StockAnalysisPipeline
        self.pipeline_cls = StockAnalysisPipeline

    def _quote(self, quote_date):
        return UnifiedRealtimeQuote(code="AAPL", source=RealtimeSource.YFINANCE, quote_date=quote_date, price=1.0)

    @patch('src.core.pipeline.resolve_report_date', return_value=SESSION)
    def test_stale_us_quote_is_backfilled(self, _mock_session):
        stale = self._quote("2026-12-21")
        with patch('data_provider.fmp_eod.backfill_quote', return_value="filled") as backfill:
            result = self.pipeline_cls._backfill_stale_us_quote(stale, "aapl", "us")
        backfill.assert_called_once_with(stale, "AAPL", SESSION)
        self.assertEqual(result, "filled")

    @patch('src.core.pipeline.resolve_report_date', return_value=SESSION)
    def test_current_or_non_us_quote_untouched(self, _mock_session):
        with patch('data_provider.fmp_eod.backfill_quote') as backfill:
            current = self._quote("2026-12-22")
            self.assertIs(self.pipeline_cls._backfill_stale_us_quote(current, "AAPL", "us"), current)
            stale = self._quote("2026-12-21")
            self.assertIs(self.pipeline_cls._backfill_stale_us_quote(stale, "600519", "cn"), stale)
            undated = self._quote(None)
            self.assertIs(self.pipeline_cls._backfill_stale_us_quote(undated, "AAPL", "us"), undated)
            self.assertIsNone(self.pipeline_cls._backfill_stale_us_quote(None, "AAPL", "us"))
        backfill.assert_not_called()


if __name__ == '__main__':
    unittest.main()
