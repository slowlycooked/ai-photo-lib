"""OpenAI-compatible planner call that also reports token usage and timing.

Self-contained on purpose: importing the V2 ``query_planner`` package would
eagerly load its rule-based fallback chain, which V3 must not depend on.

The 400-compatibility ladder (json_schema -> json_object -> no response_format)
mirrors the behaviour local llama.cpp servers need when they reject a schema.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

import httpx


class PlannerTransportError(RuntimeError):
    """The planner call failed for a reason other than timeout/unreachable."""


class PlannerTimeoutError(PlannerTransportError):
    """The call exceeded its timeout."""


class PlannerUnreachableError(PlannerTransportError):
    """The endpoint could not be reached."""


class PlannerOutputTruncated(PlannerTransportError):
    """The model stopped at max_tokens, so its JSON is incomplete by construction."""

    def __init__(self, raw_text: str, max_tokens: int) -> None:
        super().__init__(f"planner output truncated at {max_tokens} tokens")
        self.raw_text = raw_text
        self.max_tokens = max_tokens


@dataclass(frozen=True)
class PlannerTransportResult:
    text: str
    latency_ms: int = 0
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    finish_reason: str = ""
    response_mode: str = ""
    http_status: int = 0


TransportCallable = Callable[..., PlannerTransportResult]


def normalize_chat_url(endpoint_url: str) -> str:
    text = str(endpoint_url or "").strip().rstrip("/")
    if not text:
        return ""
    if text.endswith("/chat/completions"):
        return text
    if text.endswith("/completions"):
        return text[: -len("/completions")] + "/chat/completions"
    return text + "/chat/completions"


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def call_planner_endpoint(
    *,
    endpoint_url: str,
    api_key: str,
    model_name: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.0,
    top_p: float = 0.8,
    max_tokens: int = 1536,
    timeout_seconds: float = 20,
    json_schema: Optional[Dict[str, Any]] = None,
    http_client: Optional[httpx.Client] = None,
) -> PlannerTransportResult:
    """Call an OpenAI-compatible chat completions endpoint once (plus compat retries)."""
    url = normalize_chat_url(endpoint_url)
    if not url:
        raise PlannerTransportError("Missing planner endpoint URL")
    if not str(model_name or "").strip():
        raise PlannerTransportError("Missing planner model name")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    def payload_for(mode: str) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": float(temperature),
            "top_p": float(top_p),
            "max_tokens": int(max_tokens),
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if mode == "json_schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "query_plan_v3", "strict": True, "schema": json_schema},
            }
        elif mode == "json_object":
            payload["response_format"] = {"type": "json_object"}
        return payload

    modes = ["json_schema", "json_object", "plain"] if json_schema is not None else ["json_object", "plain"]
    started = time.monotonic()
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout_seconds)

    def send(payload: Dict[str, Any]) -> httpx.Response:
        try:
            return client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise PlannerTimeoutError(f"planner request timed out after {timeout_seconds:.1f}s") from exc
        except httpx.TransportError as exc:
            raise PlannerUnreachableError(f"planner endpoint unreachable: {exc}") from exc
        except httpx.RequestError as exc:
            raise PlannerTransportError(f"planner request failed: {exc}") from exc

    try:
        mode_index = 0
        response = send(payload_for(modes[0]))
        # A server that does not understand the requested response_format
        # answers 400 mentioning it; step down the ladder once per level.
        while (
            response.status_code == 400
            and mode_index + 1 < len(modes)
            and "response_format" in response.text.lower()
        ):
            mode_index += 1
            response = send(payload_for(modes[mode_index]))
        latency_ms = int((time.monotonic() - started) * 1000)
        if response.status_code >= 400:
            raise PlannerTransportError(
                f"planner HTTP {response.status_code}: {response.text[:600]}"
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise PlannerTransportError("planner response is not valid JSON") from exc
    finally:
        if owns_client:
            client.close()

    choices = data.get("choices") if isinstance(data, dict) else None
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    text = str(message.get("content") or "")
    if not text.strip():
        raise PlannerTransportError("planner returned empty content")
    finish_reason = str(first.get("finish_reason") or "").strip().lower()
    if finish_reason in {"length", "max_tokens"}:
        raise PlannerOutputTruncated(text, int(max_tokens))
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return PlannerTransportResult(
        text=text,
        latency_ms=latency_ms,
        prompt_tokens=_as_int(usage.get("prompt_tokens")),
        completion_tokens=_as_int(usage.get("completion_tokens")),
        finish_reason=finish_reason,
        response_mode=modes[mode_index],
        http_status=response.status_code,
    )
