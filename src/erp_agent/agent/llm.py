"""Model calls: Gemini on Vertex AI here, other providers via openadapt-evals ``vlm_call``.

Settings (``.env``):
    GOOGLE_APPLICATION_CREDENTIALS  path to the service account key (JSON), needed for Google
    GOOGLE_CLOUD_PROJECT            optional, defaults to ``project_id`` from the key
    GOOGLE_CLOUD_LOCATION           optional, defaults to ``global``
    LLM_BUDGET_USD                  optional: refuse further calls once the tracked cost reaches it

Every Gemini call is appended to ``data/llm_usage.jsonl``, with its latency; a call that failed
after all attempts is logged with ``error`` and no tokens. Totals: ``python -m erp_agent.agent.llm``.

Gemini calls are retried (``GEMINI_ATTEMPTS``) on a timeout of the attempt or a transient HTTP
error: on Standard PayGo a request sometimes waits in Google's queue for minutes. Retrying is
safe, a model call doesn't change the environment.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from openadapt_evals.cost_tracker import API_PRICING, get_cost_tracker
from openadapt_evals.vlm import vlm_call

logger = logging.getLogger(__name__)

_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
USAGE_LOG = Path(__file__).resolve().parents[3] / "data" / "llm_usage.jsonl"

# USD per 1M tokens, Standard tier, global endpoint: https://cloud.google.com/model-garden/pricing
GEMINI_PRICING = {
    "gemini-4-neon": {"input": 3.00, "output": 15.00},
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50},
    "gemini-4-argon": {"input": 4.00, "output": 20.00},
    "gemini-4-carbon": {"input": 4.00, "output": 20.00},
    "gemini-3.8-flash": {"input": 0.75, "output": 3.75},
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
}
API_PRICING.update(GEMINI_PRICING)


GEMINI_ATTEMPTS = 3
GEMINI_RETRY_DELAY_S = 2.0
GEMINI_RETRY_HTTP_CODES = [408, 429, 500, 502, 503, 504]


class BudgetExceeded(RuntimeError):
    """The tracked cost reached ``LLM_BUDGET_USD``."""


def call_model(
    prompt: str,
    *,
    images: list[bytes] | None = None,
    system: str = "",
    model: str,
    provider: str = "anthropic",
    max_tokens: int = 1024,
    temperature: float = 0.1,
    timeout: int = 60,
    cost_label: str = "",
    thinking_level: str | None = None,
    thinking_budget: int | None = None,
    media_resolution: str | None = None,
) -> str:
    """Like ``vlm_call``, plus ``provider="google"``.

    Args:
        temperature: Not sent to Google: Gemini 4 ignores it, so every Gemini model keeps its default.
        timeout: Seconds. For Google, the limit of one attempt (up to ``GEMINI_ATTEMPTS``).
        thinking_level: Google only, e.g. ``"low"``.
        thinking_budget: Google only, for older Gemini models (2.5).
        media_resolution: Google only, ``"low"``, ``"medium"`` or ``"high"``.
    """
    google_only = {
        "thinking_level": thinking_level,
        "thinking_budget": thinking_budget,
        "media_resolution": media_resolution,
    }
    if provider != "google" and any(v is not None for v in google_only.values()):
        raise ValueError(f"{', '.join(k for k, v in google_only.items() if v is not None)}: google only")

    _check_budget()
    if provider == "google":
        return _call_gemini(
            prompt, images=images, system=system, model=model, max_tokens=max_tokens,
            timeout=timeout, cost_label=cost_label, **google_only,
        )
    return vlm_call(
        prompt, images=images, system=system, model=model, provider=provider,
        max_tokens=max_tokens, temperature=temperature, timeout=timeout, cost_label=cost_label,
    )


def _check_budget() -> None:
    budget = os.environ.get("LLM_BUDGET_USD")
    if not budget:
        return
    spent = get_cost_tracker().summary()["total_cost_usd"]
    if spent >= float(budget):
        raise BudgetExceeded(f"tracked cost ${spent:.4f} reached LLM_BUDGET_USD=${float(budget):.2f}")


def _call_gemini(
    prompt: str,
    *,
    images: list[bytes] | None,
    system: str,
    model: str,
    max_tokens: int,
    timeout: int,
    cost_label: str,
    thinking_level: str | None,
    thinking_budget: int | None,
    media_resolution: str | None,
) -> str:
    from google.genai import types

    parts = [types.Part.from_text(text=prompt)]
    parts += [types.Part.from_bytes(data=img, mime_type="image/png") for img in images or []]

    thinking = None
    if thinking_level is not None or thinking_budget is not None:
        thinking = types.ThinkingConfig(
            thinking_level=thinking_level.upper() if thinking_level else None,
            thinking_budget=thinking_budget,
        )
    config = types.GenerateContentConfig(
        system_instruction=system or None,
        max_output_tokens=max_tokens,
        thinking_config=thinking,
        media_resolution=f"MEDIA_RESOLUTION_{media_resolution.upper()}" if media_resolution else None,
        http_options=types.HttpOptions(
            timeout=timeout * 1000,
            retry_options=types.HttpRetryOptions(
                attempts=GEMINI_ATTEMPTS,
                initial_delay=GEMINI_RETRY_DELAY_S,
                max_delay=30.0,
                http_status_codes=GEMINI_RETRY_HTTP_CODES,
            ),
        ),
    )

    _warn_if_unpriced(model)
    start = time.monotonic()
    try:
        resp = _gemini_client().models.generate_content(model=model, contents=parts, config=config)
    except Exception as e:
        _log_usage(
            model, cost_label, thinking_level, 0, 0, 0, 0.0,
            latency_s=time.monotonic() - start, error=f"{type(e).__name__}: {e}"[:300],
        )
        raise
    latency_s = time.monotonic() - start  # all attempts together

    finish = resp.candidates[0].finish_reason if resp.candidates else None
    usage = resp.usage_metadata
    if usage:
        input_tokens = usage.prompt_token_count or 0
        thinking_tokens = usage.thoughts_token_count or 0
        # thinking is billed as output
        output_tokens = (usage.candidates_token_count or 0) + thinking_tokens
        cost = get_cost_tracker().track_api_call(model, input_tokens, output_tokens, label=cost_label)
        _log_usage(
            model, cost_label, thinking_level, input_tokens, output_tokens, thinking_tokens, cost,
            latency_s=latency_s, finish_reason=finish.name if finish else None,
        )

    if finish != types.FinishReason.STOP:
        logger.warning("Gemini %s finished with %s (max_tokens=%d)", model, finish, max_tokens)
    return resp.text or ""


def _log_usage(
    model: str, label: str, thinking_level: str | None,
    input_tokens: int, output_tokens: int, thinking_tokens: int, cost: float,
    *, latency_s: float | None = None, finish_reason: str | None = None, error: str | None = None,
) -> None:
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "model": model,
        "label": label,
        "thinking_level": thinking_level,  # null: the model's default
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_tokens": thinking_tokens,
        "cost_usd": round(cost, 6),
        "latency_s": round(latency_s, 2) if latency_s is not None else None,
        "finish_reason": finish_reason,  # "MAX_TOKENS": the response was cut off
    }
    if error:
        record["error"] = error
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with USAGE_LOG.open("a") as f:
        f.write(json.dumps(record) + "\n")


def usage_totals() -> dict[tuple[str, str], dict[str, float]]:
    """Calls, tokens and cost per (model, thinking level) from ``USAGE_LOG``.

    The level is ``"default"`` when it wasn't set (also in records from before it was logged).
    Failed calls (``error``) are counted separately as ``failed`` and add no tokens.
    """
    totals: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    if USAGE_LOG.exists():
        for line in USAGE_LOG.read_text().splitlines():
            r = json.loads(line)
            t = totals[r["model"], r.get("thinking_level") or "default"]
            if r.get("error"):
                t["failed"] += 1
                continue
            t["calls"] += 1
            for k in ("input_tokens", "output_tokens", "thinking_tokens", "cost_usd"):
                t[k] += r[k]
    return totals


@functools.cache
def _gemini_client():
    from google import genai
    from google.oauth2 import service_account

    key = os.path.expanduser(os.environ["GOOGLE_APPLICATION_CREDENTIALS"])
    credentials = service_account.Credentials.from_service_account_file(key, scopes=_SCOPES)
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        with open(key) as f:
            project = json.load(f)["project_id"]
    location = os.environ.get("GOOGLE_CLOUD_LOCATION", "global")
    return genai.Client(vertexai=True, project=project, location=location, credentials=credentials)


@functools.cache
def _warn_if_unpriced(model: str) -> None:
    if not any(key in model or model in key for key in API_PRICING):
        logger.warning("No price for %s in API_PRICING: the cost tracker assumes $3 / $15 per 1M tokens", model)


if __name__ == "__main__":
    totals = usage_totals()
    for (model, level), t in totals.items():
        print(
            f"{model} thinking={level}: {t['calls']:.0f} calls, {t['input_tokens']:.0f} in, "
            f"{t['output_tokens']:.0f} out ({t['thinking_tokens']:.0f} thinking), ${t['cost_usd']:.4f}"
            + (f", {t['failed']:.0f} failed" if t["failed"] else "")
        )
    print(f"total: ${sum(t['cost_usd'] for t in totals.values()):.4f}")
