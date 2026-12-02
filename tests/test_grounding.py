"""Tests for OmniParserGrounder (OmniParser detection + VLM element selection)."""

from __future__ import annotations

import base64
import io
import json
from unittest.mock import MagicMock, patch

import pytest
import requests

pytest.importorskip("openadapt_grounding")

from openadapt_grounding.types import Element
from PIL import Image

from openadapt_evals.adapters.base import BenchmarkObservation, BenchmarkTask
from erp_agent.agent.grounding import GroundingServiceError, OmniParserGrounder, to_pixels


def _png_bytes(size=(100, 50)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, format="PNG")
    return buf.getvalue()


ELEMENTS = [
    Element(bounds=(0.0, 0.0, 0.2, 0.1), text="File", element_type="text"),
    Element(bounds=(0.5, 0.5, 0.2, 0.2), text="Save", element_type="icon"),
]
SOM_B64 = base64.b64encode(_png_bytes()).decode()


@pytest.fixture
def client():
    with patch(
        "openadapt_grounding.parsers.omniparser.OmniParserClient"
    ) as client_cls:
        instance = MagicMock()
        instance.parse_with_metadata.return_value = {
            "elements": ELEMENTS,
            "som_image_base64": SOM_B64,
        }
        client_cls.return_value = instance
        yield instance


@pytest.fixture
def obs():
    return BenchmarkObservation(screenshot=_png_bytes(), viewport=(100, 50))


def _task(instruction="Click the Save button"):
    return BenchmarkTask(task_id="t1", instruction=instruction, domain="desktop")


def test_clicks_center_of_selected_element(client, obs):
    grounder = OmniParserGrounder("http://localhost:8000")
    with patch("openadapt_evals.vlm.vlm_call", return_value="1") as vlm:
        action = grounder.act(obs, _task())

    assert action.type == "click"
    # Center (0.6, 0.6) of a 100x50 screenshot, as integer pixels.
    assert (action.x, action.y) == (60, 30)
    assert action.raw_action["element_index"] == 1
    assert action.raw_action["element_text"] == "Save"
    # The annotated SOM image is sent to the selector, not the raw screenshot.
    assert vlm.call_args.kwargs["images"] == [base64.b64decode(SOM_B64)]


@pytest.mark.parametrize(
    "x, y, expected",
    [
        (0.0, 0.0, (0, 0)),
        (0.5, 0.5, (640, 400)),
        (0.9999, 0.9999, (1279, 799)),
        (1.0, 1.0, (1279, 799)),   # right/bottom edge is clamped onto the screen
        (-0.1, 1.2, (0, 799)),
    ],
)
def test_to_pixels(x, y, expected):
    assert to_pixels(x, y, (1280, 800)) == expected


def test_retries_once_on_invalid_reply(client, obs):
    grounder = OmniParserGrounder("http://localhost:8000")
    with patch("openadapt_evals.vlm.vlm_call", side_effect=["the save icon", "0"]) as vlm:
        action = grounder.act(obs, _task())

    assert vlm.call_count == 2
    assert "was not a valid index" in vlm.call_args.args[0]
    assert action.raw_action["element_index"] == 0


@pytest.mark.parametrize("replies", [["-1"], ["7", "9"], ["no", "idea"]])
def test_no_match_returns_wait(client, obs, replies):
    grounder = OmniParserGrounder("http://localhost:8000")
    with patch("openadapt_evals.vlm.vlm_call", side_effect=replies):
        action = grounder.act(obs, _task())

    assert action.type == "wait"
    assert action.raw_action["grounding_failed"] == "no_matching_element"


@pytest.mark.parametrize("error", [requests.ConnectionError("down"), requests.Timeout("slow"), requests.HTTPError("500")])
def test_omniparser_error_is_infrastructure(client, obs, error):
    client.parse_with_metadata.side_effect = error
    grounder = OmniParserGrounder("http://localhost:8000")
    with pytest.raises(GroundingServiceError, match="OmniParser call failed") as exc_info:
        grounder.act(obs, _task())

    assert exc_info.value.error_type == "infrastructure"


def test_code_errors_are_not_hidden(client, obs):
    client.parse_with_metadata.side_effect = KeyError("bug")
    grounder = OmniParserGrounder("http://localhost:8000")
    with pytest.raises(KeyError):
        grounder.act(obs, _task())


def test_no_screenshot_is_infrastructure(client):
    grounder = OmniParserGrounder("http://localhost:8000")
    with pytest.raises(GroundingServiceError, match="no screenshot"):
        grounder.act(BenchmarkObservation(screenshot=None), _task())


def test_no_elements_returns_wait(client, obs):
    client.parse_with_metadata.return_value = {"elements": [], "som_image_base64": None}
    grounder = OmniParserGrounder("http://localhost:8000")
    action = grounder.act(obs, _task())

    assert action.raw_action["grounding_failed"] == "no_elements"


def test_cache_dir_saves_som_and_elements(client, obs, tmp_path):
    grounder = OmniParserGrounder("http://localhost:8000", cache_dir=str(tmp_path))
    with patch("openadapt_evals.vlm.vlm_call", return_value="1"):
        grounder.act(obs, _task())

    pngs = list(tmp_path.glob("*.png"))
    jsons = list(tmp_path.glob("*.json"))
    assert len(pngs) == 1 and len(jsons) == 1
    records = json.loads(jsons[0].read_text())
    assert [r["text"] for r in records] == ["File", "Save"]
