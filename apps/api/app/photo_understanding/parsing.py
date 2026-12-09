"""Strict parsing of a PhotoUnderstanding V3 model output.

Only a *complete* JSON object that validates against the contract is accepted.
There is no partial-JSON recovery, no plain-text keyword extraction and no
default-filled payload: an output that is not a valid V3 analysis is an error,
so a failed re-analysis can never replace the last good one.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from .contract import (
    ContractViolation,
    PhotoUnderstandingV3,
    reject_non_visual_claims,
)


class UnderstandingParseError(ValueError):
    """A model output is not a complete, valid PhotoUnderstanding V3 payload."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        first_newline = stripped.find("\n")
        if first_newline != -1:
            stripped = stripped[first_newline + 1 :]
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def _complete_json_objects(text: str) -> List[dict]:
    """Yield every complete, balanced JSON object embedded in *text*.

    A truncated object never has a balancing brace, so it is never returned.
    """
    results: List[dict] = []
    index = 0
    length = len(text)
    while index < length:
        start = text.find("{", index)
        if start == -1:
            break
        depth = 0
        in_string = False
        escaped = False
        end = -1
        for position in range(start, length):
            char = text[position]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = position
                    break
        if end == -1:
            break
        fragment = text[start : end + 1]
        try:
            data = json.loads(fragment)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            results.append(data)
        index = end + 1
    return results


def _summarize(exc: ValidationError) -> str:
    parts: List[str] = []
    for error in exc.errors()[:5]:
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        parts.append(f"{location}: {error.get('msg')}")
    return "; ".join(parts)


def parse_photo_understanding(raw_text: str) -> PhotoUnderstandingV3:
    """Parse and validate one complete V3 payload. Never falls back."""
    if not raw_text or not raw_text.strip():
        raise UnderstandingParseError("Model returned empty output.", code="empty_output")

    text = raw_text.strip().lstrip("\ufeff")
    data: Optional[Dict[str, Any]] = None

    try:
        direct = json.loads(text)
        if isinstance(direct, dict):
            data = direct
    except json.JSONDecodeError:
        pass

    if data is None:
        stripped = _strip_code_fences(text)
        try:
            unfenced = json.loads(stripped)
            if isinstance(unfenced, dict):
                data = unfenced
        except json.JSONDecodeError:
            pass

    if data is None:
        candidates = _complete_json_objects(text)
        if len(candidates) > 1:
            raise UnderstandingParseError(
                f"Model returned {len(candidates)} JSON objects; exactly one complete object is required.",
                code="multiple_json_objects",
            )
        if candidates:
            data = candidates[0]

    if data is None:
        code = "json_truncated" if "{" in text else "json_not_found"
        raise UnderstandingParseError(
            f"Model output is not a complete JSON object (first 200 chars: {text[:200]!r}).",
            code=code,
        )

    try:
        reject_non_visual_claims(data)
    except ContractViolation as exc:
        raise UnderstandingParseError(str(exc), code=exc.code) from exc

    try:
        return PhotoUnderstandingV3.model_validate(data)
    except ValidationError as exc:
        summary = _summarize(exc)
        raise UnderstandingParseError(
            f"Model output does not satisfy PhotoUnderstanding V3: {summary}",
            code="schema_invalid",
        ) from exc


def describe_output(raw_text: str) -> Dict[str, Any]:
    """Size/shape facts recorded on the job for output-length monitoring."""
    text = raw_text or ""
    return {
        "output_chars": len(text),
        "starts_with_brace": text.lstrip().startswith("{"),
    }
