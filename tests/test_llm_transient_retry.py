# -*- coding: utf-8 -*-
"""Primary model retried with waits on 503/429 before fallback; fallback results flagged."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import src.analyzer as analyzer_module
from src.analyzer import (
    AnalysisResult,
    GeminiAnalyzer,
    _is_transient_llm_error,
    _llm_error_kind,
    _retry_after_seconds,
    apply_llm_fallback_notice,
)
from src.config import (
    Config,
    parse_llm_request_timeout_seconds,
    parse_llm_retry_budget_minutes,
    parse_llm_transient_retry_delays,
)

RESPONSE = json.dumps(
    {"sentiment_score": 60, "trend_prediction": "Sideways", "operation_advice": "Watch", "analysis_summary": "ok"}
)
OVERLOAD = RuntimeError(
    'litellm.ServiceUnavailableError: GeminiException - {"error": {"code": 503, '
    '"message": "This model is currently experiencing high demand.", "status": "UNAVAILABLE"}}'
)


@pytest.fixture(autouse=True)
def _hmac_env(monkeypatch):
    monkeypatch.setenv("LLM_USAGE_HMAC_SECRET", "test-secret")
    monkeypatch.setenv("LLM_USAGE_HMAC_KEY_VERSION", "test-v1")
    analyzer_module._DAILY_QUOTA_EXHAUSTED.clear()
    yield
    analyzer_module._DAILY_QUOTA_EXHAUSTED.clear()


def _analyzer(delays, budget=0.0):
    analyzer = GeminiAnalyzer.__new__(GeminiAnalyzer)
    analyzer._router = None
    analyzer._litellm_available = True
    analyzer._config_override = Config(
        litellm_model="primary-route",
        litellm_fallback_models=["backup-route"],
        gemini_request_delay=0,
        report_integrity_enabled=False,
        llm_transient_retry_delays=delays,
        llm_retry_budget_minutes=budget,
    )
    return analyzer


def _run(analyzer, failures_before_success, error=OVERLOAD):
    calls = []

    def dispatch(model, kwargs, **_):
        calls.append((model, bool(kwargs.get("stream"))))
        primary_calls = [c for c in calls if c[0] == "primary-route"]
        if model == "primary-route" and len(primary_calls) <= failures_before_success:
            raise error
        if kwargs.get("stream"):
            raise RuntimeError("stream not used in this test")
        return SimpleNamespace(
            model=model, usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content=RESPONSE))],
        )

    with patch.object(analyzer, "_dispatch_litellm_completion", side_effect=dispatch), \
         patch.object(analyzer, "_get_analysis_system_prompt", return_value="system"), \
         patch.object(analyzer, "_get_skill_prompt_sections", return_value=(None, None, True)), \
         patch.object(analyzer, "_format_prompt", return_value="prompt"), \
         patch("src.analyzer.time.sleep") as sleep:
        result = analyzer.analyze({"code": "AAPL", "stock_name": "Apple"})
    return result, calls, [c.args[0] for c in sleep.call_args_list]


def test_overload_is_transient_but_generic_failure_is_not() -> None:
    assert _is_transient_llm_error(OVERLOAD)
    assert _is_transient_llm_error(RuntimeError("429 RESOURCE_EXHAUSTED"))
    assert not _is_transient_llm_error(RuntimeError("primary unavailable"))
    assert not _is_transient_llm_error(ValueError("invalid api key"))


def test_primary_recovers_after_wait_and_no_fallback_used() -> None:
    # stream (503) + non-stream (503) on the first attempt, then non-stream ok after 30 s
    result, calls, sleeps = _run(_analyzer([30.0, 60.0]), failures_before_success=2)
    assert result.success
    assert sleeps.count(30.0) == 1 and 60.0 not in sleeps
    assert all(model == "primary-route" for model, _ in calls)
    assert calls[-1] == ("primary-route", False)  # retry skips streaming
    assert result.llm_fallback is None


def test_falls_back_after_retries_exhausted_and_flags_result() -> None:
    result, calls, sleeps = _run(_analyzer([30.0, 60.0]), failures_before_success=99)
    assert result.success
    assert [s for s in sleeps if s in (30.0, 60.0)] == [30.0, 60.0]
    assert calls[-1][0] == "backup-route"
    # 1st attempt stream + non-stream, then 2 non-stream retries
    assert sum(1 for model, _ in calls if model == "primary-route") == 4
    assert result.llm_fallback == {"configured": "primary-route", "used": "backup-route"}


def test_retries_disabled() -> None:
    result, calls, sleeps = _run(_analyzer([]), failures_before_success=99)
    assert [s for s in sleeps if s in (30.0, 60.0)] == []
    assert calls[-1][0] == "backup-route"


def test_parse_delays() -> None:
    assert parse_llm_transient_retry_delays(None) == [30.0, 60.0]
    assert parse_llm_transient_retry_delays("") == [30.0, 60.0]
    assert parse_llm_transient_retry_delays("off") == []
    assert parse_llm_transient_retry_delays("0") == []
    assert parse_llm_transient_retry_delays("10, x, 900, -1") == [10.0, 300.0]


def test_fallback_notice_marks_result() -> None:
    result = AnalysisResult(
        code="NVDA", name="NVIDIA", sentiment_score=35, trend_prediction="Bearish",
        operation_advice="Watch", confidence_level="Medium", report_language="en",
        dashboard={"phase_decision": {"data_limitations": ["quote: fallback"]}},
        llm_fallback={"configured": "gemini/gemini-3.6-flash", "used": "gemini-3.5-flash-lite"},
    )
    assert apply_llm_fallback_notice(result) == ["llm_fallback_flagged"]
    assert result.confidence_level == "Low"
    notes = result.dashboard["phase_decision"]["data_limitations"]
    assert notes[0].startswith("⚠️ Generated by fallback model gemini-3.5-flash-lite because the primary model gemini-3.6-flash")
    assert notes[1] == "quote: fallback"
    # idempotent
    apply_llm_fallback_notice(result)
    assert len(result.dashboard["phase_decision"]["data_limitations"]) == 2


def test_fallback_notice_explains_capped_confidence() -> None:
    result = AnalysisResult(
        code="JPM", name="JPM", sentiment_score=58, trend_prediction="Sideways",
        operation_advice="Watch", confidence_level="Medium", report_language="en",
        dashboard={"phase_decision": {"confidence_reason": "Confidence is medium due to pre-market phase."}},
        llm_fallback={"configured": "gemini/gemini-3.6-flash", "used": "gemini-3.5-flash-lite"},
    )
    apply_llm_fallback_notice(result)
    apply_llm_fallback_notice(result)
    reason = result.dashboard["phase_decision"]["confidence_reason"]
    assert reason == (
        "Capped at Low (fallback model); the model's own assessment follows: "
        "Confidence is medium due to pre-market phase."
    )


def test_no_notice_without_fallback() -> None:
    result = AnalysisResult(code="AAPL", name="Apple", sentiment_score=50, trend_prediction="x", operation_advice="Watch")
    assert apply_llm_fallback_notice(result) == []


# --------------------------------------------------------------------------- quota / budget

RATE_LIMIT = RuntimeError(
    'litellm.RateLimitError: geminiException - {"error": {"code": 429, "message": "You exceeded your current '
    'quota, please check your plan and billing details. Please retry in 7.5s.", "status": "RESOURCE_EXHAUSTED"}}'
)
DAILY_QUOTA = RuntimeError(
    'litellm.RateLimitError: geminiException - {"error": {"code": 429, "message": "You exceeded your current '
    'quota", "status": "RESOURCE_EXHAUSTED", "details": [{"violations": [{"quotaId": '
    '"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}'
)


def test_error_kinds_and_retry_hint() -> None:
    assert _llm_error_kind(OVERLOAD) == "overloaded"
    assert _llm_error_kind(RATE_LIMIT) == "rate_limit"
    assert _llm_error_kind(DAILY_QUOTA) == "quota_daily"
    assert _llm_error_kind(ValueError("invalid api key")) is None
    assert _retry_after_seconds(RATE_LIMIT) == 7.5
    assert _retry_after_seconds(OVERLOAD) is None


def test_rate_limit_retries_once_with_provider_hint() -> None:
    result, calls, sleeps = _run(_analyzer([30.0, 60.0]), failures_before_success=5, error=RATE_LIMIT)
    assert sleeps == [8.5]  # one retry, hint 7.5 s + 1 s, not 30 + 60
    assert [c[0] for c in calls].count("primary-route") == 3  # stream, non-stream, one retry
    assert calls[-1][0] == "backup-route"
    assert result.llm_fallback is not None


def test_daily_quota_skips_retries_and_primary_for_the_rest_of_the_run() -> None:
    analyzer = _analyzer([30.0, 60.0])
    result, calls, sleeps = _run(analyzer, failures_before_success=5, error=DAILY_QUOTA)
    assert sleeps == []
    assert calls[-1][0] == "backup-route"
    assert "primary-route" in analyzer_module._DAILY_QUOTA_EXHAUSTED
    # Next stock in the same run: the primary is not called at all.
    _, calls2, sleeps2 = _run(analyzer, failures_before_success=0)
    assert [c[0] for c in calls2] == ["backup-route"] * len(calls2)
    assert sleeps2 == []


def test_spent_retry_budget_falls_back_without_waiting(monkeypatch) -> None:
    monkeypatch.setattr(analyzer_module, "_PROCESS_START_MONOTONIC", analyzer_module.time.monotonic() - 3600)
    _, calls, sleeps = _run(_analyzer([30.0, 60.0], budget=15.0), failures_before_success=5)
    assert sleeps == []
    assert calls[-1][0] == "backup-route"


def test_parse_retry_budget() -> None:
    assert parse_llm_retry_budget_minutes(None) == 15.0
    assert parse_llm_retry_budget_minutes("off") == 0.0
    assert parse_llm_retry_budget_minutes("20") == 20.0
    assert parse_llm_retry_budget_minutes("abc") == 15.0


def test_parse_request_timeout() -> None:
    assert parse_llm_request_timeout_seconds(None) == 180.0
    assert parse_llm_request_timeout_seconds("") == 180.0
    assert parse_llm_request_timeout_seconds("off") == 0.0
    assert parse_llm_request_timeout_seconds("0") == 0.0
    assert parse_llm_request_timeout_seconds("120") == 120.0
    assert parse_llm_request_timeout_seconds("5") == 30.0
    assert parse_llm_request_timeout_seconds("abc") == 180.0


def _capture_timeouts(analyzer, error=None):
    seen = []

    def dispatch(model, kwargs, **_):
        seen.append((model, kwargs.get("timeout"), bool(kwargs.get("stream"))))
        if error is not None and model == "primary-route":
            raise error
        if kwargs.get("stream"):
            raise RuntimeError("stream not used in this test")
        return SimpleNamespace(
            model=model, usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content=RESPONSE))],
        )

    with patch.object(analyzer, "_dispatch_litellm_completion", side_effect=dispatch), \
         patch.object(analyzer, "_get_analysis_system_prompt", return_value="system"), \
         patch.object(analyzer, "_get_skill_prompt_sections", return_value=(None, None, True)), \
         patch.object(analyzer, "_format_prompt", return_value="prompt"), \
         patch("src.analyzer.time.sleep") as sleep:
        result = analyzer.analyze({"code": "AAPL", "stock_name": "Apple"})
    return result, seen, [c.args[0] for c in sleep.call_args_list]


def test_default_request_timeout_is_applied_to_every_call() -> None:
    analyzer = _analyzer([30.0, 60.0])
    _, seen, _ = _capture_timeouts(analyzer)
    assert seen and all(timeout == 180.0 for _, timeout, _ in seen)


def test_request_timeout_disabled_leaves_provider_default() -> None:
    analyzer = _analyzer([30.0, 60.0])
    analyzer._config_override.llm_request_timeout_seconds = 0.0
    _, seen, _ = _capture_timeouts(analyzer)
    assert seen and all(timeout is None for _, timeout, _ in seen)


def test_timed_out_primary_falls_back_without_retry_waits() -> None:
    hung = RuntimeError("litellm.Timeout: Connection timed out after 180.0 seconds.")
    assert _llm_error_kind(hung) is None
    result, seen, sleeps = _capture_timeouts(_analyzer([30.0, 60.0]), error=hung)
    assert sleeps == []
    assert seen[-1][0] == "backup-route"
    assert result.llm_fallback == {"configured": "primary-route", "used": "backup-route"}


class _FakeStreamClient:
    def __init__(self, seconds: float) -> None:
        self.read_timeout = seconds


@pytest.fixture
def fake_stream_client(monkeypatch):
    # Other test modules may install a litellm stub without HTTPHandler; the
    # selection logic is tested with a fake, the real client separately.
    monkeypatch.setattr(analyzer_module, "_STREAM_HTTP_CLIENTS", {})
    monkeypatch.setattr(analyzer_module, "_build_stream_http_client", _FakeStreamClient)


def test_real_stream_client_carries_timeout() -> None:
    pytest.importorskip("litellm.llms.custom_httpx.http_handler")
    client = analyzer_module._build_stream_http_client(180.0)
    assert client.client.timeout.read == 180.0
    assert client.client.timeout.connect == 10.0


def test_stream_client_only_for_gemini_with_positive_timeout(fake_stream_client) -> None:
    from src.analyzer import _stream_http_client

    client = _stream_http_client("gemini/gemini-3.6-flash", None, 180.0)
    assert client is not None
    assert client.read_timeout == 180.0
    assert _stream_http_client("gemini/gemini-3.6-flash", None, 180.0) is client  # reused
    assert _stream_http_client("route-alias", "gemini", 120) is not None
    assert _stream_http_client("openai/gpt-4o-mini", "openai", 180.0) is None
    assert _stream_http_client("gemini/gemini-3.6-flash", None, None) is None
    assert _stream_http_client("gemini/gemini-3.6-flash", None, 0) is None


def test_gemini_stream_call_carries_timeout_client(fake_stream_client) -> None:
    analyzer = GeminiAnalyzer.__new__(GeminiAnalyzer)
    analyzer._router = None
    analyzer._litellm_available = True
    analyzer._config_override = Config(
        litellm_model="gemini/gemini-3.6-flash",
        litellm_fallback_models=[],
        gemini_api_keys=["test-key-1234567890"],
        gemini_request_delay=0,
        report_integrity_enabled=False,
        llm_transient_retry_delays=[],
        llm_request_timeout_seconds=150.0,
    )
    seen = []

    def dispatch(model, kwargs, **_):
        seen.append(dict(kwargs))
        if kwargs.get("stream"):
            raise RuntimeError("stream not used in this test")
        return SimpleNamespace(
            model=model, usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content=RESPONSE))],
        )

    with patch.object(analyzer, "_dispatch_litellm_completion", side_effect=dispatch), \
         patch.object(analyzer, "_get_analysis_system_prompt", return_value="system"), \
         patch.object(analyzer, "_get_skill_prompt_sections", return_value=(None, None, True)), \
         patch.object(analyzer, "_format_prompt", return_value="prompt"), \
         patch("src.analyzer.time.sleep"):
        analyzer.analyze({"code": "AAPL", "stock_name": "Apple"})

    stream_calls = [kw for kw in seen if kw.get("stream")]
    plain_calls = [kw for kw in seen if not kw.get("stream")]
    assert stream_calls and plain_calls
    assert stream_calls[0]["timeout"] == 150.0
    assert stream_calls[0]["client"].read_timeout == 150.0
    assert "client" not in plain_calls[0] and plain_calls[0]["timeout"] == 150.0
