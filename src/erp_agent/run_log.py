"""Adds to a run directory what the runner doesn't save: settings, commit, tokens, cost, final state.

    config.json                commit, uncommitted files and the command line arguments
    tasks/<task>/
        usage.json             totals of the task's model calls, and the calls with their step
        screenshots/final.png  the screen when the task ended (step_NNN.png are from before each action)
        db.sql.gz              the Dolibarr DB when the task ended

The calls come from ``data/llm_usage.jsonl`` (see ``agent.llm``), which is only read: ``RunLog``
remembers where the file ended and takes the records added since then. Model calls made by another
process during the run (e.g. a notebook) would be counted too.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from openadapt_evals.adapters.base import BenchmarkAction, BenchmarkObservation, BenchmarkResult

from erp_agent.agent import llm
from erp_agent.desktop.vnc_desktop import VncDesktop
from erp_agent.dolibarr.dolibarr import Dolibarr

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]


class RunLog:
    """Pass ``on_step`` and ``on_task_complete`` to ``EvaluationConfig``. Tasks must run one at a time."""

    def __init__(self, run_dir: Path, desktop: VncDesktop, backend: Dolibarr | None = None):
        self.run_dir = run_dir
        self.desktop = desktop
        self.backend = backend
        self._position = llm.USAGE_LOG.stat().st_size if llm.USAGE_LOG.exists() else 0  # bytes already read
        self._step = 0
        self._calls: list[dict[str, Any]] = []  # of the current task

    def save_config(self, args: dict[str, Any]) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        config = {
            "commit": _git("rev-parse", "HEAD").strip(),
            "uncommitted": _git("status", "--porcelain").splitlines(),  # empty: the commit is the exact code
            "args": args,
        }
        (self.run_dir / "config.json").write_text(json.dumps(config, indent=2))

    def on_step(self, obs: BenchmarkObservation, action: BenchmarkAction, step: int) -> None:
        # Called after the model chose the action, so the new records belong to this step.
        self._read_calls()
        self._step = step + 1

    def on_task_complete(self, result: BenchmarkResult) -> None:
        self._read_calls()  # a failed call ends the task without on_step
        calls = self._calls
        self._step = 0
        self._calls = []

        usage: dict[str, Any] = {
            "calls": len(calls),
            "failed": sum("error" in c for c in calls),
        }
        for key in ("input_tokens", "output_tokens", "thinking_tokens", "cost_usd", "latency_s"):
            usage[key] = round(sum(c[key] or 0 for c in calls), 6)
        usage["per_call"] = calls

        task_dir = self.run_dir / "tasks" / result.task_id
        (task_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        (task_dir / "usage.json").write_text(json.dumps(usage, indent=2))

        # A failure here must not stop the remaining tasks.
        try:
            (task_dir / "screenshots" / "final.png").write_bytes(self.desktop.screenshot())
        except Exception:
            logger.exception("No final screenshot for task %s", result.task_id)
        if self.backend is not None:
            try:
                self.backend.dump(task_dir / "db.sql.gz")
            except Exception:
                logger.exception("No DB dump for task %s", result.task_id)

    def _read_calls(self) -> None:
        """Move the records added to ``USAGE_LOG`` since the last read to ``_calls``."""
        if not llm.USAGE_LOG.exists():
            return
        with llm.USAGE_LOG.open("rb") as f:
            f.seek(self._position)
            new = f.read()
        self._position += len(new)
        self._calls += [{"step": self._step, **json.loads(line)} for line in new.splitlines()]


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout
