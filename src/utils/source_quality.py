# -*- coding: utf-8 -*-
"""Low-quality news source filter.

Search providers sometimes return social-media posts, PDF attachments or URLs
on non-standard ports (e.g. ``benzinga.com:8443``, a Facebook post, a
governance-survey PDF served by JD Supra's file handler). They add noise to the prompt and to the
"Sources" block. ``low_quality_reason`` flags them so callers can drop them.

Extra blocked domains can be added with ``NEWS_SOURCE_BLOCKLIST`` (comma
separated, e.g. ``example.com,spam.net``); subdomains match.
"""

from __future__ import annotations

import os
import re
from datetime import date
from typing import FrozenSet, Optional
from urllib.parse import urlparse

DEFAULT_BLOCKED_DOMAINS: FrozenSet[str] = frozenset({
    "facebook.com",
    "fb.com",
    "instagram.com",
    "threads.net",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "linkedin.com",
    "reddit.com",
    "pinterest.com",
    "youtube.com",
    # Document-sharing libraries, not news.
    "kuku.baidu.com",
    "wenku.baidu.com",
})

# Price/chart pages carry no dated news event (e.g. ``/quote/AAPL``,
# ``google.com/finance/quote/...``, ``cn.investing.com/indices/us-30-candlestick``).
_QUOTE_PATH_SEGMENTS = ("quote", "quotes")
_CHART_PATH_MARKERS = ("candlestick",)

_STANDARD_PORTS = {None, 80, 443}


def blocked_domains() -> FrozenSet[str]:
    extra = {
        part.strip().lower().lstrip(".")
        for part in os.getenv("NEWS_SOURCE_BLOCKLIST", "").split(",")
        if part.strip()
    }
    return DEFAULT_BLOCKED_DOMAINS | extra


# Titles of anti-bot / error pages captured instead of an article
# (2026-12-09: "Access Denied — nasdaq.com" cited as [N6]).
_ERROR_PAGE_TITLES = (
    "access denied",
    "just a moment",
    "attention required",
    "403 forbidden",
    "404 not found",
    "page not found",
    "are you a robot",
)


# Wire-service notices that withdraw an earlier release (2026-12-16: a PR
# Newswire "/D I S R E G A R D - Eli Lilly and Company/" notice was cited as a
# positive catalyst). Matched on the title's leading letters only, so spaced
# spellings match and an ordinary headline using the word later does not.
_RETRACTION_PREFIXES = ("disregard", "pleasedisregard", "retraction")
_NON_LETTERS_RE = re.compile(r"[^a-z]")


def _is_retraction_notice(heading: str) -> bool:
    letters = _NON_LETTERS_RE.sub("", heading[:60])
    return any(letters.startswith(prefix) for prefix in _RETRACTION_PREFIXES)


def low_quality_reason(url: str, title: Optional[str] = None) -> Optional[str]:
    """Return why ``url`` (and its ``title``) is a low-quality news source, or None."""
    heading = str(title or "").strip().lower()
    if heading and any(heading.startswith(marker) for marker in _ERROR_PAGE_TITLES):
        return "error_page"
    if heading and _is_retraction_notice(heading):
        return "retracted_release"
    text = str(url or "").strip()
    if not text:
        return None
    try:
        parsed = urlparse(text)
        port = parsed.port
    except ValueError:
        return "invalid_url"
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if port not in _STANDARD_PORTS:
        return "non_standard_port"
    # Attachments served through a generic file handler (``?fName=...pdf``) are
    # usually unrelated documents; direct PDF paths are kept because exchange
    # filings (HKEX, SEC exhibits, IR releases) are often PDFs.
    if ".pdf" in parsed.query.lower():
        return "pdf_attachment"
    for domain in blocked_domains():
        if host == domain or host.endswith("." + domain):
            return "blocked_domain"
    path = parsed.path.lower()
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        # Site front page (e.g. ``https://finance.yahoo.com``): no specific story.
        return "homepage"
    # "quote" also as a file name, e.g. finviz.com/quote.ashx?t=MSFT (2026-12-18).
    if any(segment.split(".", 1)[0] in _QUOTE_PATH_SEGMENTS for segment in segments):
        return "quote_page"
    if any(marker in path for marker in _CHART_PATH_MARKERS):
        return "quote_page"
    return None


# Chinese/Japanese/Korean script (Han, kana, Hangul).  US reports are written in
# English; a source titled in these scripts cannot be checked by the reader.
_CJK_TEXT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

# A full calendar date inside a URL path, e.g. ``.../alert-name-2025-08-15`` or
# ``/2026/12/22/``.
_URL_DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-/_](0[1-9]|1[0-2])[-/_](0[1-9]|[12]\d|3[01])(?!\d)")


def has_cjk_text(text: Optional[str]) -> bool:
    """True when ``text`` contains Chinese, Japanese or Korean characters."""
    return bool(text and _CJK_TEXT_RE.search(text))


def url_embedded_date(url: Optional[str]) -> Optional[date]:
    """Return the latest full date written in the URL path, if any.

    Aggregators such as MarketBeat serve old alerts under a stock page and the
    search provider dates them on the day they are crawled (2026-12-23 results
    whose URLs end in ``-2025-08-15``).  The date in the URL is the publication
    date of that content.
    """
    if not url:
        return None
    try:
        path = urlparse(url).path or ""
    except ValueError:
        return None
    found = []
    for year, month, day in _URL_DATE_RE.findall(path):
        try:
            found.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return max(found) if found else None
