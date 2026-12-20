"""Tests for the usage log in llm.py (no model calls)."""

from __future__ import annotations

import json

import pytest

from erp_agent.agent import llm


@pytest.fixture
def usage_log(tmp_path, monkeypatch):
    path = tmp_path / "data" / "llm_usage.jsonl"
    monkeypatch.setattr(llm, "USAGE_LOG", path)
    return path


@pytest.mark.parametrize("thinking_level", ["low", None])
def test_thinking_level_is_logged(usage_log, thinking_level):
    llm._log_usage("gemini-x", "planner", thinking_level, 100, 50, 40, 0.01)
    record = json.loads(usage_log.read_text())
    assert record["thinking_level"] == thinking_level
    assert record["thinking_tokens"] == 40


def test_totals_are_split_by_thinking_level(usage_log):
    llm._log_usage("gemini-x", "planner", "low", 100, 50, 40, 0.01)
    llm._log_usage("gemini-x", "planner", "low", 100, 50, 40, 0.01)
    llm._log_usage("gemini-x", "planner", "high", 100, 500, 400, 0.10)
    totals = llm.usage_totals()
    assert totals["gemini-x", "low"]["calls"] == 2
    assert totals["gemini-x", "low"]["cost_usd"] == pytest.approx(0.02)
    assert totals["gemini-x", "high"]["thinking_tokens"] == 400


def test_records_without_thinking_level_count_as_default(usage_log):
    llm._log_usage("gemini-x", "planner", None, 100, 50, 40, 0.01)
    old = json.loads(usage_log.read_text())
    del old["thinking_level"]
    with usage_log.open("a") as f:
        f.write(json.dumps(old) + "\n")
    assert llm.usage_totals()["gemini-x", "default"]["calls"] == 2


def test_failed_calls_are_counted_apart(usage_log):
    llm._log_usage("gemini-x", "planner", "low", 100, 50, 40, 0.01, latency_s=6.0)
    llm._log_usage("gemini-x", "planner", "low", 0, 0, 0, 0.0, latency_s=190.0, error="ServerError: 504")
    t = llm.usage_totals()["gemini-x", "low"]
    assert (t["calls"], t["failed"], t["input_tokens"]) == (1, 1, 100)


class FakeModels:
    """``client.models`` that records the config and answers with ``result`` (or raises it)."""

    def __init__(self, result):
        self.result = result
        self.config = None

    def generate_content(self, *, model, contents, config):
        self.config = config
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def gemini(monkeypatch):
    """Patch the Gemini client; returns a function that installs a FakeModels with a given result."""

    def install(result):
        models = FakeModels(result)
        client = type("Client", (), {"models": models})()
        monkeypatch.setattr(llm, "_gemini_client", lambda: client)
        return models

    return install


def gemini_response(text="ok"):
    from google.genai import types

    return types.GenerateContentResponse(
        candidates=[types.Candidate(
            content=types.Content(role="model", parts=[types.Part.from_text(text=text)]),
            finish_reason=types.FinishReason.STOP,
        )],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=100, candidates_token_count=20, thoughts_token_count=10,
        ),
    )


def call(**kwargs):
    return llm.call_model("hi", model="gemini-4-neon", provider="google", cost_label="test", **kwargs)


def test_gemini_call_retries_with_a_limit_per_attempt(usage_log, gemini):
    models = gemini(gemini_response())
    call(timeout=45)
    http = models.config.http_options
    assert http.timeout == 45_000
    assert http.retry_options.attempts == llm.GEMINI_ATTEMPTS > 1
    assert {429, 503, 504} <= set(http.retry_options.http_status_codes)


def test_gemini_latency_is_logged(usage_log, gemini):
    gemini(gemini_response())
    assert call() == "ok"
    record = json.loads(usage_log.read_text())
    assert record["latency_s"] >= 0
    assert record["input_tokens"] == 100 and "error" not in record


def test_failed_gemini_call_is_logged_and_raised(usage_log, gemini):
    gemini(TimeoutError("attempts exhausted"))
    with pytest.raises(TimeoutError):
        call()
    record = json.loads(usage_log.read_text())
    assert record["error"] == "TimeoutError: attempts exhausted"
    assert record["latency_s"] >= 0 and record["cost_usd"] == 0


def test_finish_reason_is_logged(usage_log, monkeypatch):
    from types import SimpleNamespace

    from google.genai import types

    response = SimpleNamespace(
        text="{",
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
        usage_metadata=SimpleNamespace(prompt_token_count=100, thoughts_token_count=40, candidates_token_count=10),
    )
    client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs: response))
    monkeypatch.setattr(llm, "_gemini_client", lambda: client)
    llm.call_model("hi", model="gemini-4-hydrogen", provider="google")
    record = json.loads(usage_log.read_text())
    assert record["finish_reason"] == "MAX_TOKENS"
    assert record["output_tokens"] == 50
