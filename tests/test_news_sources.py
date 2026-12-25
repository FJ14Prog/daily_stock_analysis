# -*- coding: utf-8 -*-
"""News sources: code-rendered links of what the model saw; publication-date rules."""

from __future__ import annotations

from src.analyzer import AnalysisResult
from src.notification import NotificationService
from src.report_language import get_report_labels
from src.search_service import SearchResponse, SearchResult, SearchService, collect_news_sources


def _item(n: int, url: str = None, date: str = "2026-11-19") -> SearchResult:
    return SearchResult(
        title=f"Headline {n} [x]",
        snippet="snippet " * 5,
        url=url if url is not None else f"https://news.example.com/{n}",
        source="news.example.com",
        published_date=date,
    )


def _intel():
    return {
        "risk_check": SearchResponse(query="q", results=[_item(5), _item(6)], provider="Tavily"),
        "latest_news": SearchResponse(
            query="q",
            results=[_item(1), _item(2, url=""), _item(3), _item(1), _item(4), _item(99)],
            provider="Tavily",
        ),
        "earnings": SearchResponse(query="q", results=[_item(7)], provider="Tavily", success=False),
    }


def test_collect_follows_prompt_order_cap_and_dedup() -> None:
    sources = collect_news_sources(_intel(), limit=10)
    urls = [s["url"].rsplit("/", 1)[-1] for s in sources]
    # Only the first 4 per dimension (as shown to the model); empty URL and duplicate skipped.
    assert urls == ["1", "3", "5", "6"]
    assert sources[0] == {
        "date": "2026-11-19",
        "source": "news.example.com",
        "title": "Headline 1 [x]",
        "url": "https://news.example.com/1",
        "undated": False,
    }


def test_dated_first_newest_first_and_undated_capped() -> None:
    intel = {
        "latest_news": SearchResponse(
            query="q",
            results=[_item(1, date=None), _item(2, date="2026-11-21"), _item(3, date=None), _item(4, date="2026-11-23")],
            provider="Tavily",
        ),
        "market_analysis": SearchResponse(
            query="q", results=[_item(5, date=None), _item(6, date="2026-11-22")], provider="Tavily"
        ),
    }
    sources = collect_news_sources(intel, limit=6, max_undated=2)
    assert [s["url"].rsplit("/", 1)[-1] for s in sources] == ["4", "6", "2", "1", "3"]
    assert [s["undated"] for s in sources] == [False, False, False, True, True]
    # Dated items always win the slots.
    assert len(collect_news_sources(intel, limit=2)) == 2
    assert all(not s["undated"] for s in collect_news_sources(intel, limit=2))


def test_intel_report_states_publication_dates() -> None:
    service = SearchService.__new__(SearchService)
    text = SearchService.format_intel_report(service, _intel(), "Apple")
    assert "dates in brackets are publication dates" in text


def _result(sources):
    return AnalysisResult(
        code="AAPL", name="Apple", sentiment_score=55, trend_prediction="Sideways",
        operation_advice="Watch", report_language="en", news_sources=sources,
    )


def test_render_sources_block() -> None:
    items = collect_news_sources(_intel(), limit=2)
    items.append({"date": None, "source": "quotes.example.com", "title": "Quote page", "url": "https://quotes.example.com/q?a=(1)", "undated": True})
    payload = {"window_days": 3, "items": items}
    lines = NotificationService._news_sources_lines(_result(payload), get_report_labels("en"))
    assert lines[1] == (
        "**📎 Sources** (publication dates; news from the last 3 days, older or undated items are "
        "analyst/reference pages used as background only):"
    )
    # Domain inside the link text (no bare auto-linked domain).
    assert lines[2] == "- 2026-11-19 · [Headline 1 (x) — news.example.com](https://news.example.com/1)"
    assert lines[4] == "- undated · [Quote page — quotes.example.com](https://quotes.example.com/q?a=%281%29)"
    assert len(lines) == 5


def test_render_does_not_repeat_source_already_in_title() -> None:
    payload = {"window_days": 3, "items": [{"date": "2026-11-23", "source": "finance.yahoo.com", "title": "AAPL quote - finance.yahoo.com", "url": "https://finance.yahoo.com/quote/AAPL"}]}
    lines = NotificationService._news_sources_lines(_result(payload), get_report_labels("en"))
    assert lines[2] == "- 2026-11-23 · [AAPL quote - finance.yahoo.com](https://finance.yahoo.com/quote/AAPL)"


def test_render_nothing_without_sources() -> None:
    labels = get_report_labels("en")
    assert NotificationService._news_sources_lines(_result(None), labels) == []
    assert NotificationService._news_sources_lines(_result({"window_days": 3, "items": []}), labels) == []


def test_prompt_contains_publication_date_rule() -> None:
    from types import SimpleNamespace
    from unittest.mock import patch

    from src.analyzer import GeminiAnalyzer

    with patch.object(GeminiAnalyzer, "_init_litellm", return_value=None):
        analyzer = GeminiAnalyzer()
    context = {"code": "AAPL", "stock_name": "Apple", "date": "2026-11-20", "today": {}}
    fake_cfg = SimpleNamespace(news_max_age_days=3, news_strategy_profile="medium")
    with patch("src.analyzer.get_config", return_value=fake_cfg):
        en = analyzer._format_prompt(context, "Apple", news_context="news", report_language="en")
        zh = analyzer._format_prompt(context, "Apple", news_context="news", report_language="zh")
    assert "is the article's publication date, not necessarily when the event happened" in en
    assert "Never present an old event as new" in en
    assert "方括号中的日期为文章发布日期" in zh


# --------------------------------------------------------------------------- low-quality sources


def test_low_quality_reason(monkeypatch) -> None:
    from src.utils.source_quality import low_quality_reason

    assert low_quality_reason("https://www.facebook.com/cnninternational/posts/1") == "blocked_domain"
    assert low_quality_reason("https://m.facebook.com/x") == "blocked_domain"
    assert low_quality_reason("https://www.benzinga.com:8443/quote/XOM/analyst-ratings") == "non_standard_port"
    assert (
        low_quality_reason("https://www.jdsupra.com/post/fileServer.aspx?fName=74247f44-3d6d.pdf")
        == "pdf_attachment"
    )
    # Exchange filings served as direct PDFs stay.
    assert low_quality_reason("https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0613/example.pdf") is None
    assert low_quality_reason("https://www.benzinga.com/news/1") is None
    # Quote/chart pages carry no dated event (2026-12-03 market review cited them).
    assert low_quality_reason("https://finance.yahoo.com/quote/XOM") == "quote_page"
    assert low_quality_reason("https://tw.stock.yahoo.com/quote/%5EDJI") == "quote_page"
    assert low_quality_reason("https://www.google.com/finance/quote/NVDA:NASDAQ") == "quote_page"
    assert low_quality_reason("https://www.moomoo.com/quote/us?chain_id=1") == "quote_page"
    assert low_quality_reason("https://cn.investing.com/indices/us-30-candlestick") == "quote_page"
    assert low_quality_reason("https://kuku.baidu.com/landing/tscp_doc/5ea6") == "blocked_domain"
    assert low_quality_reason("https://finance.yahoo.com") == "homepage"
    assert low_quality_reason("https://www.nasdaq.com/articles/x", "Access Denied") == "error_page"
    assert low_quality_reason("https://example.com/news/1", "Just a moment...") == "error_page"
    assert low_quality_reason("https://www.nasdaq.com/articles/x", "Prediction: S&P 500 in 2027") is None
    assert low_quality_reason("https://www.cnbc.com/") == "homepage"
    assert low_quality_reason("https://finance.yahoo.com/news/apple-stock-1.html") is None
    assert low_quality_reason("https://www.cnbc.com/2026/12/02/stock-market-today-live-updates.html") is None
    monkeypatch.setenv("NEWS_SOURCE_BLOCKLIST", "settlementinsight.com, .spam.net")
    assert low_quality_reason("https://settlementinsight.com/apple-charger-lawsuit") == "blocked_domain"
    assert low_quality_reason("https://a.spam.net/x") == "blocked_domain"


def test_low_quality_sources_are_filtered_from_news_and_sources() -> None:
    from datetime import date

    today = date.today().isoformat()
    bad = [
        _item(1, url="https://www.facebook.com/oilnowgy/posts/1", date=today),
        _item(2, url="https://www.benzinga.com:8443/quote/XOM/analyst-ratings", date=today),
        _item(3, url="https://www.jdsupra.com/post/fileServer.aspx?fName=a.pdf", date=today),
    ]
    good = _item(4, url="https://www.reuters.com/markets/xom", date=today)
    response = SearchResponse(query="q", results=[*bad, good], provider="Tavily")
    service = SearchService.__new__(SearchService)
    filtered = service._filter_news_response(response, search_days=3, max_results=6, log_scope="test", keep_unknown=True)
    assert [item.url for item in filtered.results] == ["https://www.reuters.com/markets/xom"]
    sources = collect_news_sources({"latest_news": response})
    assert [entry["url"] for entry in sources] == ["https://www.reuters.com/markets/xom"]


# --------------------------------------------------------------------------- market review sources


def _market_analyzer(language: str):
    from unittest.mock import patch

    from src.config import Config
    from src.market_analyzer import MarketAnalyzer

    with patch("src.market_analyzer.DataFetcherManager"):
        analyzer = MarketAnalyzer(region="us", config=Config())
    analyzer._get_output_language = lambda: language
    return analyzer


def _market_news():
    return [
        _item(1, url="https://www.reuters.com/markets/us/stocks-1", date="2026-11-25"),
        _item(2, url="", date="2026-11-25"),
        _item(3, url="https://apnews.com/article/stocks (live)", date=""),
    ]


def test_market_prompt_numbers_news_and_requires_grounding() -> None:
    from src.market_analyzer import MarketOverview

    prompt = _market_analyzer("en")._build_review_prompt(MarketOverview(date="2026-11-25"), _market_news())
    assert "[N1] Headline 1 [x]" in prompt and "[N3] Headline 3 [x]" in prompt
    assert "News grounding: describe news events ONLY if they appear in [Market News]" in prompt
    zh = _market_analyzer("zh")._build_review_prompt(MarketOverview(date="2026-11-25"), _market_news())
    assert "新闻须有据" in zh


def test_market_review_sources_block_after_news_catalysts() -> None:
    from src.market_analyzer import MarketOverview

    review = (
        "## 2026-11-25 US Market Recap\n\n### 1. Market Summary\nx\n\n"
        "### 3. News Catalysts\nDip buying [N1].\n\n### 4. Outlook\ny\n"
    )
    out = _market_analyzer("en")._inject_data_into_review(review, MarketOverview(date="2026-11-25"), _market_news())
    catalysts, outlook = out.split("### 4. Outlook")
    assert "**📎 Sources** (news given to the model" in catalysts
    assert "- [N1] 2026-11-25 · [Headline 1 \\[x\\] — reuters.com](https://www.reuters.com/markets/us/stocks-1)" in catalysts
    assert "[N2]" not in catalysts  # no URL -> not listed
    assert "- [N3] undated · [Headline 3 \\[x\\] — apnews.com](https://apnews.com/article/stocks%20%28live%29)" in catalysts
    # Without the heading the block is appended at the end; without news nothing is added.
    plain = _market_analyzer("en")._inject_data_into_review("## Recap\ntext\n", MarketOverview(date="2026-11-25"), _market_news())
    assert plain.rstrip().endswith("(https://apnews.com/article/stocks%20%28live%29)")
    assert "Sources" not in _market_analyzer("en")._inject_data_into_review(review, MarketOverview(date="2026-11-25"), [])


def test_market_review_news_deduped_by_title() -> None:
    from src.market_analyzer import MarketAnalyzer

    title = "Stock market today: Legendary investor Warren Buffett dies at age 96"
    news = [
        {"title": title, "url": "https://finance.yahoo.com/markets/live/a.html"},
        {"title": title + " ", "url": "https://finance.yahoo.com/markets/live/b.html"},
        {"title": "Other story", "url": "https://www.cnbc.com/x.html"},
    ]
    unique = MarketAnalyzer._dedupe_news_by_title(news)
    assert [item["url"] for item in unique] == [
        "https://finance.yahoo.com/markets/live/a.html",
        "https://www.cnbc.com/x.html",
    ]


def test_retraction_notices_are_low_quality() -> None:
    from src.utils.source_quality import low_quality_reason

    url = "https://www.prnewswire.com/news-releases/d-i-s-r-e-g-a-r-d--eli-lilly-and-company-302969285.html"
    assert low_quality_reason(url, "/D I S R E G A R D - Eli Lilly and Company/") == "retracted_release"
    assert low_quality_reason(url, "DISREGARD: Acme Corp release") == "retracted_release"
    assert low_quality_reason(url, "Please disregard the prior release") == "retracted_release"
    # The word later in an ordinary headline is not a retraction notice.
    assert low_quality_reason("https://example.com/news/1", "Investors disregard Fed risk") is None


def _scored(title: str, score: int, category: str, url: str) -> SearchResult:
    return SearchResult(
        title=title,
        snippet="",
        url=url,
        source="",
        published_date=None,
        relevance_score=score,
        relevance_category=category,
    )


def test_zero_relevance_only_response_is_dropped_for_stock_searches() -> None:
    # 2026-12-16 AAPL: a CFPB complaint form and an Oxford law blog (score 0)
    # reached the Sources block because nothing else was left in that response.
    response = SearchResponse(
        query="Apple Inc. risk insider selling lawsuit litigation",
        results=[
            _scored("Submit a complaint", 0, "macro_market_news", "https://www.consumerfinance.gov/complaint"),
            _scored("Oxford Business Law Blog", 0, "sector_related_news", "https://blogs.law.ox.ac.uk/oblb"),
        ],
        provider="Tavily",
        success=True,
    )
    strict = SearchService._filter_ranked_news_for_context(response, log_scope="t", drop_all_zero_relevance=True)
    assert strict.results == []
    # Index / name-only searches keep the previous fallback.
    lenient = SearchService._filter_ranked_news_for_context(response, log_scope="t")
    assert len(lenient.results) == 2


# --------------------------------------------------------------------------- future news dates
# News dates after the report time are marked unverified (2026-12-14 AAPL).
from datetime import datetime as _dt, timezone as _tz  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from src.news_date_guardrail import apply_future_news_date_guard  # noqa: E402

_NOW = _dt(2026, 12, 14, 22, 41, tzinfo=_tz.utc)


def _guard_result(sources=None):
    return SimpleNamespace(
        code="AAPL",
        report_language="en",
        news_sources={"items": sources or []},
        dashboard={
            "intelligence": {
                "latest_news": "[2026-12-15] Wall Street consensus maintains a Moderate Buy rating.",
                "positive_catalysts": ["Catalyst 1: [2026-12-15] Consensus target implies upside.", "[2026-12-14] Guidance."],
                "risk_alerts": ["[2026-12-13] Insider sale."],
            },
            "phase_decision": {"data_limitations": ["Chip distribution data unavailable"]},
        },
    )


def test_future_dates_without_a_dated_source_are_marked() -> None:
    result = _guard_result()
    assert apply_future_news_date_guard(result, now=_NOW) == 2
    intel = result.dashboard["intelligence"]
    assert intel["latest_news"].startswith("[date unverified] Wall Street")
    assert intel["positive_catalysts"][0] == "Catalyst 1: [date unverified] Consensus target implies upside."
    assert intel["positive_catalysts"][1] == "[2026-12-14] Guidance."  # same day: kept
    assert intel["risk_alerts"] == ["[2026-12-13] Insider sale."]
    limitations = result.dashboard["phase_decision"]["data_limitations"]
    assert limitations[0] == "Chip distribution data unavailable"
    assert "2026-12-15" in limitations[-1] and "unverified" in limitations[-1]


def test_future_date_backed_by_a_source_is_kept() -> None:
    # Sites in Asian time zones can be dated "tomorrow" in UTC terms.
    result = _guard_result(sources=[{"date": "2026-12-15", "url": "https://example.com/news/1"}])
    assert apply_future_news_date_guard(result, now=_NOW) == 0
    assert result.dashboard["intelligence"]["latest_news"].startswith("[2026-12-15]")
    assert len(result.dashboard["phase_decision"]["data_limitations"]) == 1


def test_no_intelligence_block_is_a_no_op() -> None:
    result = SimpleNamespace(code="X", report_language="zh", news_sources=None, dashboard={})
    assert apply_future_news_date_guard(result, now=_NOW) == 0
    assert result.dashboard == {}


def test_finviz_quote_page_is_low_quality() -> None:
    from src.utils.source_quality import low_quality_reason

    assert low_quality_reason("https://finviz.com/quote.ashx?t=MSFT&ta=1&p=d&ty=fc") == "quote_page"
    # A news path that merely contains the word stays.
    assert low_quality_reason("https://example.com/news/quoted-in-report-1") is None


def test_email_html_escapes_stray_angle_brackets() -> None:
    from src.formatters import escape_stray_angle_brackets, markdown_to_html_document

    # 2026-12-21 JPM: "(MA5<MA10<MA20)" hid the rest of the line in the email.
    html = markdown_to_html_document("Strongest Bearish Signal: alignment (MA5<MA10<MA20) persists")
    assert "MA10" in html and "persists" in html
    assert escape_stray_angle_brackets("a <br> b <strong>x</strong> <!-- c -->") == "a <br> b <strong>x</strong> <!-- c -->"
    assert escape_stray_angle_brackets("1 < 2 and 3<4") == "1 < 2 and 3&lt;4"
    assert escape_stray_angle_brackets("code `a<b` and ```\nx<y\n``` kept") == "code `a<b` and ```\nx<y\n``` kept"


def test_url_embedded_date_and_cjk_detection() -> None:
    from datetime import date

    from src.utils.source_quality import has_cjk_text, url_embedded_date

    # 2026-12-23 AAPL source dated "today" by the provider, URL from 2025.
    assert url_embedded_date(
        "https://www.marketbeat.com/instant-alerts/filing-apple-inc-nasdaqaapl-stock-position-cut-2025-08-15"
    ) == date(2025, 8, 15)
    assert url_embedded_date("https://www.bloomberg.com/news/articles/2026-12-22/stock-market-today") == date(2026, 12, 22)
    assert url_embedded_date("https://example.com/2026/12/22/story") == date(2026, 12, 22)
    assert url_embedded_date("https://example.com/q3-2025-earnings-1234") is None
    assert url_embedded_date("https://example.com/2026-13-45/bad") is None
    assert has_cjk_text("大摩首席美股策略師堅定看多")
    assert has_cjk_text("トヨタ") and has_cjk_text("삼성전자")
    assert not has_cjk_text("Stock Market Today: Dow, S&P Live Updates")


def _dated(title: str, published: str, url: str) -> SearchResult:
    return SearchResult(title=title, snippet="s", url=url, source="example.com", published_date=published)


def test_filter_redates_from_url_and_drops_cjk_titles() -> None:
    from datetime import datetime, timedelta

    today = datetime.now().date()
    old = (today - timedelta(days=30)).isoformat()
    service = SearchService(bocha_keys=["dummy"], searxng_public_instances_enabled=False, news_max_age_days=3)
    response = SearchResponse(
        query="q",
        provider="Mock",
        success=True,
        results=[
            _dated("Apple stock position cut", today.isoformat(), f"https://www.marketbeat.com/instant-alerts/apple-{old}"),
            _dated("大摩首席美股策略師堅定看多", today.isoformat(), "https://hao.cnyes.com/post/283849"),
            _dated("Stock Market Today", today.isoformat(), f"https://www.bloomberg.com/news/articles/{today.isoformat()}/live"),
        ],
    )
    kept = service._filter_news_response(
        response, search_days=3, max_results=10, log_scope="t", exclude_cjk_titles=True
    )
    assert [item.title for item in kept.results] == ["Stock Market Today"]
    # Without the language flag the CJK source stays; the re-dated alert is still dropped.
    kept = service._filter_news_response(response, search_days=3, max_results=10, log_scope="t")
    assert [item.title for item in kept.results] == ["大摩首席美股策略師堅定看多", "Stock Market Today"]


def test_us_stock_news_drops_cjk_titles_only_for_english_reports() -> None:
    from datetime import datetime
    from unittest.mock import MagicMock, patch

    fresh = datetime.now().date().isoformat()
    response = SearchResponse(
        query="q",
        provider="Mock",
        success=True,
        results=[
            _dated("苹果 AAPL 股价上涨", fresh, "https://finance.example.invalid/news/aapl-zh"),
            _dated("Apple AAPL shares rise on services growth", fresh, "https://finance.example.invalid/news/aapl-en"),
        ],
    )

    def titles(english: bool) -> list:
        service = SearchService(bocha_keys=["dummy"], searxng_public_instances_enabled=False, news_max_age_days=3)
        service._providers[0].search = MagicMock(return_value=response)
        with patch.object(SearchService, "_report_language_is_english", return_value=english):
            return [item.title for item in service.search_stock_news("AAPL", "Apple Inc.", max_results=5).results]

    assert "苹果 AAPL 股价上涨" not in titles(True)
    assert "Apple AAPL shares rise on services growth" in titles(True)
    assert "苹果 AAPL 股价上涨" in titles(False)


def test_us_market_review_queries_are_english_and_drop_cjk() -> None:
    from unittest.mock import MagicMock

    from src.core.market_profile import US_PROFILE
    from src.market_analyzer import MarketAnalyzer
    from src.utils.source_quality import has_cjk_text

    assert not any(has_cjk_text(query) for query in US_PROFILE.news_queries)

    analyzer = MarketAnalyzer.__new__(MarketAnalyzer)
    analyzer.region = "us"
    analyzer.profile = US_PROFILE
    analyzer.search_service = MagicMock()
    analyzer.search_service.search_stock_news.return_value = SearchResponse(query="q", results=[], provider="Mock", success=True)
    analyzer._get_review_language = lambda: "en"
    analyzer.search_market_news()
    calls = analyzer.search_service.search_stock_news.call_args_list
    assert calls and all(call.kwargs["exclude_cjk_titles"] is True for call in calls)


def test_intel_report_marks_undated_and_old_items_as_background() -> None:
    from datetime import datetime, timedelta

    today = datetime.now().date()
    service = SearchService(bocha_keys=["dummy"], searxng_public_instances_enabled=False, news_max_age_days=3)
    intel = {
        "market_analysis": SearchResponse(
            query="q",
            provider="Tavily",
            success=True,
            results=[
                _dated("Apple 11 Analysts Update Price Targets", None, "https://example.com/a"),
                _dated("Barclays lifts target", (today - timedelta(days=39)).isoformat(), "https://example.com/b"),
                _dated("Fresh analyst note", today.isoformat(), "https://example.com/c"),
            ],
        )
    }
    text = service.format_intel_report(intel, "Apple")
    lines = {line.strip().split(". ", 1)[1]: line for line in text.splitlines() if line.strip()[:2] in {"1.", "2.", "3."}}
    assert lines["Apple 11 Analysts Update Price Targets [undated — 仅作背景 / background only]"]
    old = (today - timedelta(days=39)).isoformat()
    assert lines[f"Barclays lifts target [{old} — 仅作背景 / background only]"]
    assert lines[f"Fresh analyst note [{today.isoformat()}]"]
    assert "never give them a recent date" in text


def test_prompt_forbids_background_items_in_dated_fields() -> None:
    import inspect

    from src import analyzer

    source = inspect.getsource(analyzer)
    assert "Items tagged `background only`" in source
    assert "仅作背景 / background only" in source
