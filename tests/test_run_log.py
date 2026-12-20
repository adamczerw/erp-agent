"""Tests for RunLog with the real runner; the agent only writes usage records (no model calls)."""

from __future__ import annotations

import json

import pytest
from openadapt_evals.adapters.base import (
    BenchmarkAction, BenchmarkAdapter, BenchmarkObservation, BenchmarkResult, BenchmarkTask,
)
from openadapt_evals.agents.base import BenchmarkAgent
from openadapt_evals.benchmarks.runner import EvaluationConfig, evaluate_agent_on_benchmark

from erp_agent.agent import llm
from erp_agent.dolibarr.dolibarr import DolibarrError
from erp_agent.run_log import RunLog


class FakeAdapter(BenchmarkAdapter):
    name = "fake"
    benchmark_type = "interactive"

    def list_tasks(self, domain=None):
        return [self.load_task("a"), self.load_task("b")]

    def load_task(self, task_id):
        return BenchmarkTask(task_id=task_id, instruction="", domain="erp")

    def reset(self, task):
        return BenchmarkObservation()

    def step(self, action):
        return BenchmarkObservation(), False, {}

    def evaluate(self, task):
        return BenchmarkResult(task_id=task.task_id, success=True, score=1.0)


class FakeAgent(BenchmarkAgent):
    """One call per step: two waits, then done. The second call of task ``fail_on`` raises."""

    def __init__(self, fail_on=None):
        self.fail_on = fail_on

    def reset(self):
        self.calls = 0

    def act(self, observation, task, history=None):
        self.calls += 1
        if task.task_id == self.fail_on and self.calls == 2:
            llm._log_usage("m", "planner", "low", 0, 0, 0, 0.0, latency_s=9.0, error="ServerError: 504")
            raise RuntimeError("504")
        llm._log_usage("m", "planner", "low", 100, 50, 40, 0.01, latency_s=2.0)
        return BenchmarkAction("done" if self.calls == 3 else "wait")


class FakeDesktop:
    def screenshot(self):
        return b"png"


class FakeBackend:
    def __init__(self, fail=False):
        self.fail = fail

    def dump(self, path):
        if self.fail:
            raise DolibarrError("mariadb-dump exited with 2")
        path.write_bytes(b"sql")


@pytest.fixture(autouse=True)
def usage_log(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "USAGE_LOG", tmp_path / "llm_usage.jsonl")


def run(tmp_path, agent, backend=None):
    log = RunLog(tmp_path / "runs/low/1", FakeDesktop(), backend or FakeBackend())
    config = EvaluationConfig(
        output_dir=str(tmp_path / "runs"), run_name="low/1", enable_live_tracking=False,
        on_step=log.on_step, on_task_complete=log.on_task_complete,
    )
    evaluate_agent_on_benchmark(agent, FakeAdapter(), config=config)
    return [
        json.loads((tmp_path / "runs/low/1/tasks" / task / "usage.json").read_text()) for task in ("a", "b")
    ]


def test_usage_is_split_by_task_and_step(tmp_path):
    for usage in run(tmp_path, FakeAgent()):
        assert (usage["calls"], usage["failed"]) == (3, 0)
        assert (usage["input_tokens"], usage["output_tokens"], usage["thinking_tokens"]) == (300, 150, 120)
        assert usage["cost_usd"] == pytest.approx(0.03)
        assert usage["latency_s"] == pytest.approx(6.0)
        assert [c["step"] for c in usage["per_call"]] == [0, 1, 2]


def test_usage_is_saved_after_a_failed_call(tmp_path):
    a, b = run(tmp_path, FakeAgent(fail_on="a"))
    assert (a["calls"], a["failed"], a["cost_usd"]) == (2, 1, 0.01)
    assert [c["step"] for c in a["per_call"]] == [0, 1]
    assert [c["step"] for c in b["per_call"]] == [0, 1, 2]


def test_earlier_records_are_skipped_and_kept(tmp_path):
    llm._log_usage("m", "planner", "low", 100, 50, 40, 0.01)
    before = llm.USAGE_LOG.read_text()
    assert run(tmp_path, FakeAgent())[0]["calls"] == 3
    after = llm.USAGE_LOG.read_text()
    assert after.startswith(before)
    assert "step" not in after


def test_final_screenshot_and_db_are_saved_per_task(tmp_path):
    run(tmp_path, FakeAgent(fail_on="a"))
    for task in ("a", "b"):
        task_dir = tmp_path / "runs/low/1/tasks" / task
        assert (task_dir / "screenshots/final.png").read_bytes() == b"png"
        assert (task_dir / "db.sql.gz").read_bytes() == b"sql"


def test_a_failed_dump_does_not_stop_the_run(tmp_path):
    assert [usage["calls"] for usage in run(tmp_path, FakeAgent(), FakeBackend(fail=True))] == [3, 3]


def test_config_has_the_commit_and_args(tmp_path):
    RunLog(tmp_path / "x", FakeDesktop()).save_config({"model": "m"})
    config = json.loads((tmp_path / "x/config.json").read_text())
    assert len(config["commit"]) == 40
    assert config["args"] == {"model": "m"}
