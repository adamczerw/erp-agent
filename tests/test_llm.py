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
