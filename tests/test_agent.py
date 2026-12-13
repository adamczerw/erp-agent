"""Tests for ErpAgent with a fake planner model and a fake grounder."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import anthropic
import google.auth.exceptions
import google.genai.errors
import httpx
import openai
import pytest
from openadapt_evals.adapters.base import BenchmarkAction, BenchmarkObservation, BenchmarkTask

from erp_agent.agent.agent import ErpAgent, ModelCallError
from erp_agent.agent.grounding import GroundingServiceError
from erp_agent.agent.llm import BudgetExceeded
from erp_agent.agent.planner import Planner, PlannerDecision

TASK = BenchmarkTask(task_id="t", instruction="Create Acme", domain="web")
REQUEST = httpx.Request("POST", "http://model")


def _obs(action_error: str | None = None) -> BenchmarkObservation:
    raw = {"action_error": action_error} if action_error else None
    return BenchmarkObservation(screenshot=b"png", viewport=(1280, 800), raw_observation=raw)


def _response(decision: str = "COMMAND", **fields) -> str:
    return json.dumps({"reasoning": "because", "decision": decision, **fields})


CLICK = _response(action_type="click", target="Save draft")
WAIT = _response(action_type="wait")


@pytest.fixture
def model():
    """The planner's model call: set ``return_value`` or ``side_effect``."""
    with patch("erp_agent.agent.planner.call_model") as call:
        yield call


@pytest.fixture
def grounder():
    grounder = MagicMock()
    grounder.act.return_value = BenchmarkAction(
        "click", x=412, y=230, raw_action={"element_index": 3, "element_text": "Save draft"}
    )
    return grounder


@pytest.fixture
def agent(grounder):
    return ErpAgent(Planner("m"), grounder)


@pytest.fixture
def ungrounded():
    """Pixel coordinates: the planner's x, y reach the action unchanged."""
    return ErpAgent(Planner("m", grounded=False, coordinates="pixels"))


@pytest.fixture
def normalized():
    return ErpAgent(Planner("m", grounded=False))


# --- construction, reset ---


def test_grounder_must_match_planner(grounder):
    with pytest.raises(ValueError):
        ErpAgent(Planner("m", grounded=True))
    with pytest.raises(ValueError):
        ErpAgent(Planner("m", grounded=False), grounder)


def test_reset_clears_history(agent, model):
    model.return_value = WAIT
    agent.act(_obs(), TASK)
    agent.reset()
    assert agent.planner.history == []


# --- decision -> action ---


@pytest.mark.parametrize(
    "fields, expected",
    [
        ({"action_type": "type", "text": "Acme\n"}, {"type": "type", "text": "Acme\n"}),
        ({"action_type": "key", "key": "Tab"}, {"type": "key", "key": "Tab", "modifiers": None}),
        (
            {"action_type": "key", "key": "a", "modifiers": ["ctrl"]},
            {"type": "key", "key": "a", "modifiers": ["ctrl"]},
        ),
        ({"action_type": "scroll", "scroll_direction": "down"}, {"type": "scroll", "scroll_direction": "down"}),
        ({"action_type": "wait"}, {"type": "wait"}),
        ({"action_type": "click", "x": 10, "y": 20}, {"type": "click", "x": 10, "y": 20}),
        ({"action_type": "double_click", "x": 10, "y": 20}, {"type": "double_click", "x": 10, "y": 20}),
    ],
)
def test_command_fields_reach_the_action(ungrounded, model, fields, expected):
    model.return_value = _response(**fields)
    action = ungrounded.act(_obs(), TASK)

    assert {name: getattr(action, name) for name in expected} == expected
    [step] = ungrounded.planner.history
    assert step.actually_executed is None
    assert step.feedback is None


@pytest.mark.parametrize("action_type", ["click", "double_click"])
def test_normalized_click_is_converted_to_pixels(normalized, model, action_type):
    model.return_value = _response(action_type=action_type, x=500, y=500)
    action = normalized.act(_obs(), TASK)

    assert (action.type, action.x, action.y) == (action_type, 640, 400)


def test_normalized_click_stays_on_the_grid_in_the_history(normalized, model):
    model.return_value = _response(action_type="click", x=88, y=96)
    normalized.act(_obs(), TASK)

    [step] = normalized.planner.history
    assert step.actually_executed is None
    assert normalized.planner._format_history() == "1. action: click (88, 96)"


def test_non_click_does_not_call_the_grounder(agent, grounder, model):
    model.return_value = _response(action_type="type", text="Acme")
    agent.act(_obs(), TASK)
    grounder.act.assert_not_called()


def test_done(agent, model):
    model.return_value = _response("DONE")
    assert agent.act(_obs(), TASK).type == "done"


def test_fail_keeps_what_the_runner_reads(agent, model):
    model.return_value = _response("FAIL")
    action = agent.act(_obs(), TASK)

    assert action.type == "error"
    assert action.raw_action["error_type"] == "agent"
    assert action.raw_action["reason"] == "because"
    assert action.raw_action["thought"] == "because"


def test_invalid_response_is_a_wait_with_feedback(agent, model):
    model.return_value = "not json"
    action = agent.act(_obs(), TASK)

    assert action.type == "wait"
    assert action.raw_action["planner_output"] == "not json"
    [step] = agent.planner.history
    assert step.feedback.startswith("invalid output: ")
    assert step.actually_executed is None


def test_unknown_action_type_is_a_bug(agent):
    with pytest.raises(ValueError, match="unknown action type"):
        agent._to_action(PlannerDecision("COMMAND", "", action_type="fly"), _obs())


# --- grounding ---


@pytest.mark.parametrize("action_type", ["click", "double_click"])
def test_grounded_click(agent, grounder, model, action_type):
    model.return_value = _response(action_type=action_type, target="Save draft")
    observation = _obs()
    action = agent.act(observation, TASK)

    assert (action.type, action.x, action.y) == (action_type, 412, 230)
    grounder_observation, grounder_task = grounder.act.call_args.args
    assert grounder_observation is observation
    assert grounder_task.instruction == "Save draft"
    [step] = agent.planner.history
    assert step.actually_executed == f'{action_type} (412, 230) on "Save draft"'
    assert step.feedback is None


@pytest.mark.parametrize("raw_action", [None, {}, {"element_text": None}, {"element_text": "  "}])
def test_element_without_text_is_described_by_pixels(agent, grounder, model, raw_action):
    grounder.act.return_value = BenchmarkAction("click", x=412, y=230, raw_action=raw_action)
    model.return_value = CLICK
    agent.act(_obs(), TASK)
    assert agent.planner.history[0].actually_executed == "click (412, 230)"


@pytest.mark.parametrize(
    "raw_action, reason",
    [({"grounding_failed": "no_elements"}, "no_elements"), (None, "unknown reason")],
)
def test_failed_grounding_is_a_wait_with_feedback(agent, grounder, model, raw_action, reason):
    grounder.act.return_value = BenchmarkAction("wait", raw_action=raw_action)
    model.return_value = CLICK
    action = agent.act(_obs(), TASK)

    assert action.type == "wait"
    [step] = agent.planner.history
    assert step.actually_executed == "wait"
    assert step.feedback == f"grounding failed: {reason}"


# --- raw_action ---


def test_raw_action_is_merged_with_the_grounders(agent, model):
    model.return_value = CLICK
    assert agent.act(_obs(), TASK).raw_action == {
        "element_index": 3,
        "element_text": "Save draft",
        "thought": "because",
        "planner_output": CLICK,
    }


# --- feedback and history across steps ---


def test_action_error_reaches_the_next_prompt(agent, model):
    model.return_value = WAIT
    agent.act(_obs(), TASK)
    agent.act(_obs(action_error="unsupported key: F99"), TASK)

    assert "unsupported key: F99" in model.call_args.args[0]
    first, second = agent.planner.history
    assert first.feedback == "unsupported key: F99"
    assert second.feedback is None


def test_action_error_is_joined_to_existing_feedback(agent, model):
    model.return_value = "not json"
    agent.act(_obs(), TASK)
    before = agent.planner.history[0].feedback
    agent.act(_obs(action_error="bad key"), TASK)
    assert agent.planner.history[0].feedback == f"{before}; bad key"


def test_action_error_on_the_first_step_is_ignored(agent, model):
    model.return_value = WAIT
    agent.act(_obs(action_error="bad key"), TASK)
    assert agent.planner.history[0].feedback is None


def test_executed_click_is_shown_in_the_next_prompt(agent, model):
    model.return_value = CLICK
    agent.act(_obs(), TASK)
    agent.act(_obs(), TASK)
    assert '1. action: click "Save draft" -> click (412, 230) on "Save draft"' in model.call_args.args[0]


def test_runner_history_is_ignored(agent, model):
    model.return_value = WAIT
    agent.act(_obs(), TASK, history=[(_obs(), BenchmarkAction("type", text="from the runner"))])
    assert "from the runner" not in model.call_args.args[0]


# --- errors ---

MODEL_ERRORS = [
    anthropic.APIConnectionError(request=REQUEST),
    openai.APIConnectionError(request=REQUEST),
    google.genai.errors.APIError(429, {"error": {"message": "quota"}}),
    google.auth.exceptions.RefreshError("expired"),
    httpx.ConnectTimeout("slow"),
    BudgetExceeded("over budget"),
]


@pytest.mark.parametrize("error", MODEL_ERRORS, ids=lambda e: type(e).__module__ + "." + type(e).__name__)
def test_planner_call_error_is_infrastructure(agent, model, error):
    model.side_effect = error
    with pytest.raises(ModelCallError, match=type(error).__name__) as exc_info:
        agent.act(_obs(), TASK)

    assert exc_info.value.error_type == "infrastructure"
    assert exc_info.value.__cause__ is error
    assert agent.planner.history == []


def test_selector_call_error_is_infrastructure(agent, grounder, model):
    model.return_value = CLICK
    grounder.act.side_effect = anthropic.APIConnectionError(request=REQUEST)
    with pytest.raises(ModelCallError):
        agent.act(_obs(), TASK)
    assert agent.planner.history == []


def test_grounding_service_error_passes_through(agent, grounder, model):
    model.return_value = CLICK
    grounder.act.side_effect = GroundingServiceError("OmniParser call failed")
    with pytest.raises(GroundingServiceError):
        agent.act(_obs(), TASK)
    assert agent.planner.history == []


def test_code_errors_are_not_hidden(agent, model):
    model.side_effect = KeyError("bug")
    with pytest.raises(KeyError):
        agent.act(_obs(), TASK)
