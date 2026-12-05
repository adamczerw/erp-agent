"""ErpAgent: the BenchmarkAgent the runner talks to.

Turns ``PlannerDecision`` into ``BenchmarkAction`` (with the grounder for clicks) and tells
the planner what actually ran. Variants are configurations, not subclasses:

    ErpAgent(Planner(..., grounded=False))                       # planner only
    ErpAgent(Planner(..., grounded=True), grounder)              # planner + grounder
    ErpAgent(Planner(..., grounded=False, demo=demo))            # planner + demo
    ErpAgent(Planner(..., grounded=True, demo=demo), grounder)   # planner + grounder + demo
"""

from __future__ import annotations

import json
import logging

import anthropic
import google.auth.exceptions
import google.genai.errors
import httpx
import openai
from openadapt_evals.adapters.base import BenchmarkAction, BenchmarkObservation, BenchmarkTask
from openadapt_evals.agents.base import BenchmarkAgent

from erp_agent.agent.llm import BudgetExceeded
from erp_agent.agent.planner import Planner, PlannerDecision

logger = logging.getLogger(__name__)

# Failures of the model call itself. Anything else (e.g. KeyError) is a bug and stays visible as one.
MODEL_CALL_ERRORS = (
    anthropic.APIError,
    openai.APIError,
    google.genai.errors.APIError,
    google.auth.exceptions.GoogleAuthError,
    httpx.HTTPError,  # google-genai lets network errors through
    BudgetExceeded,
)


class ModelCallError(Exception):
    """A planner or grounder model call failed. The runner reads ``error_type``."""

    error_type = "infrastructure"


class ErpAgent(BenchmarkAgent):
    """Planner -> (grounder for clicks) -> BenchmarkAction.

    Args:
        planner: Decides the next action and keeps the context.
        grounder: Resolves ``decision.target`` to a click in pixels (``OmniParserGrounder``
            or any ``BenchmarkAgent`` that returns a pixel click; upstream grounders that
            return 0-1 would need converting). Must be given exactly when
            ``planner.grounded`` is True.
    """

    def __init__(self, planner: Planner, grounder: BenchmarkAgent | None = None):
        if planner.grounded != (grounder is not None):
            raise ValueError("a grounder is needed exactly when planner.grounded is True")
        self.planner = planner
        self.grounder = grounder

    def act(
        self,
        observation: BenchmarkObservation,
        task: BenchmarkTask,
        history: list[tuple[BenchmarkObservation, BenchmarkAction]] | None = None,
    ) -> BenchmarkAction:
        """Return the next action. ``history`` from the runner is ignored: the planner keeps its own.

        1. ``observation.raw_observation["action_error"]`` (key or text that couldn't be
           typed in the previous step) -> ``planner.add_feedback``.
        2. ``decision = planner.plan(observation, task)``.
        3. ``action, actually_executed, feedback = self._to_action(decision, observation)``.
        4. ``planner.record(decision, actually_executed, feedback)``.
        5. Add planner output and reasoning to ``action.raw_action`` for traces. Merge, don't
           replace: FAIL keeps ``error_type`` and ``reason`` there (read by the runner), and a
           grounded click keeps the grounder's element details.

        Raises:
            ModelCallError: A model call failed (API, network, budget). The step isn't recorded.
        """

        if observation.raw_observation:
            action_error = observation.raw_observation.get("action_error")
            if action_error:
                self.planner.add_feedback(action_error)


        try:
            decision = self.planner.plan(observation, task)
            action, actually_executed, feedback = self._to_action(decision, observation)
        except MODEL_CALL_ERRORS as e:
            raise ModelCallError(f"{type(e).__name__}: {e}") from e

        self.planner.record(decision, actually_executed, feedback)
        action.raw_action = {
            **(action.raw_action or {}),
            "thought": decision.reasoning,
            "planner_output": decision.raw,
        }
        return action

    def reset(self) -> None:
        """Called by the runner before every task."""
        self.planner.reset()

    def _to_action(
        self, decision: PlannerDecision, observation: BenchmarkObservation
    ) -> tuple[BenchmarkAction, str | None, str | None]:
        """Map a decision to (action, actually_executed, feedback).

        ``actually_executed`` is None when the action is the decision itself. Only a
        grounded click sets it (see ``_ground``).

        DONE                 -> BenchmarkAction("done")
        FAIL                 -> BenchmarkAction("error", raw_action={"error_type": "agent",
                                "reason": decision.reasoning})   # runner.py:513 -> not a success
        wait                 -> BenchmarkAction("wait")  (also an invalid response:
                                ``decision.invalid`` is then the feedback)
        click / double_click -> grounded: self._ground(...); else planner.to_pixels(decision).
                                The history keeps the model's own values (e.g. 0-1000),
                                so ``actually_executed`` stays None.
        type / key / scroll  -> straight from the fields
        """

        if decision.invalid:
            return BenchmarkAction("wait"), None, decision.invalid
        if decision.decision == "DONE":
            return BenchmarkAction("done"), None, None
        if decision.decision == "FAIL":
            action = BenchmarkAction(
                "error", raw_action={"error_type": "agent", "reason": decision.reasoning}
            )
            return action, None, None

        action_type = decision.action_type
        if action_type in ("click", "double_click"):
            if self.planner.grounded:
                return self._ground(decision, observation)
            x, y = self.planner.to_pixels(decision, observation.viewport)
            action = BenchmarkAction(action_type, x=x, y=y)
        elif action_type == "type":
            action = BenchmarkAction("type", text=decision.text)
        elif action_type == "key":
            action = BenchmarkAction("key", key=decision.key, modifiers=decision.modifiers)
        elif action_type == "scroll":
            action = BenchmarkAction("scroll", scroll_direction=decision.scroll_direction)
        elif action_type == "wait":
            action = BenchmarkAction("wait")
        else:
            raise ValueError(f"unknown action type: {action_type}")
        return action, None, None

    def _ground(
        self, decision: PlannerDecision, observation: BenchmarkObservation
    ) -> tuple[BenchmarkAction, str | None, str | None]:
        """Resolve ``decision.target`` with the grounder. Returns (action, actually_executed, feedback).

        - Grounding failed (the grounder returned ``wait``): ``wait``, ``"wait"``,
          ``"grounding failed: <reason>"``.
        - Otherwise a click at the grounder's pixels with ``decision.action_type`` (so a
          double_click stays one) and the grounder's ``raw_action``. ``actually_executed``
          names the element that was hit, e.g. ``click (412, 230) on "Save draft"``, so the
          planner can tell when the grounder picked the wrong one. Without element text
          (icons) only the pixels.
        """
        grounding_task = BenchmarkTask(task_id="grounder", instruction=decision.target, domain="web")
        grounded = self.grounder.act(observation, grounding_task)
        details = grounded.raw_action or {}

        if grounded.type == "wait":
            reason = details.get("grounding_failed", "unknown reason")
            return BenchmarkAction("wait", raw_action=details), "wait", f"grounding failed: {reason}"

        action = BenchmarkAction(decision.action_type, x=grounded.x, y=grounded.y, raw_action=details)
        actually_executed = f"{action.type} ({action.x}, {action.y})"
        if text := (details.get("element_text") or "").strip():
            actually_executed += f" on {json.dumps(text)}"
        return action, actually_executed, None
