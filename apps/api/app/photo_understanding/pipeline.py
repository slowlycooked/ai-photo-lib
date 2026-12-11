"""Analysis job pipeline for Photo Understanding V3 (Phase 2 / 3 / 8).

One analysis job:

1. call the vision model with the V3 prompt (Standard or Compact),
2. parse the output strictly — a complete, valid payload or an error,
3. persist it under a new ``analysis_revision`` — unless a newer analysis
   landed in the meantime (then this job is reported as superseded and the
   newer result is left untouched).

A failed parse or VLM call never reaches persistence, so the last good
analysis always survives. Human data (people assignments, object↔person
confirmations) lives in other tables and is never written here.
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

from ..models.ai import PhotoAIAnalysis, ProjectAISettings, ProjectPromptTemplate
from ..services.vlm_client import VLMRequestError
from .contract import (
    LEGACY_SCHEMA_VERSION,
    PHOTO_UNDERSTANDING_SCHEMA_VERSION,
    EMBEDDABLE_STATUSES,
    PhotoUnderstandingV3,
)
from .parsing import UnderstandingParseError, parse_photo_understanding
from .prompts import (
    PROMPT_VARIANT_STANDARD,
    TASK_PHOTO_UNDERSTANDING_V3,
    UNDERSTANDING_MIN_MAX_TOKENS,
    build_understanding_retry_user_prompt,
    build_understanding_system_prompt,
    build_understanding_user_prompt,
    resolve_prompt_variant,
    resolve_understanding_prompt_version,
    resolve_understanding_token_budget,
)

logger = logging.getLogger(__name__)

#: Values accepted for ``project_ai_settings.understanding_schema_version``.
UNDERSTANDING_SCHEMA_VERSIONS = (LEGACY_SCHEMA_VERSION, PHOTO_UNDERSTANDING_SCHEMA_VERSION)
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".mts")


class StaleAnalysisError(RuntimeError):
    """A newer analysis replaced the one this job started from."""


@dataclass(frozen=True)
class UnderstandingMode:
    """Which analysis contract a project uses for new photos."""

    schema_version: str
    variant: str = PROMPT_VARIANT_STANDARD
    template: Optional[ProjectPromptTemplate] = None

    @property
    def is_v3(self) -> bool:
        return self.schema_version == PHOTO_UNDERSTANDING_SCHEMA_VERSION


def resolve_understanding_mode(db: Session, project_id: int) -> UnderstandingMode:
    """Read the project's V3 switches. Anything unknown falls back to legacy."""
    row = db.query(ProjectAISettings).filter(ProjectAISettings.project_id == project_id).first()
    schema_version = str(getattr(row, "understanding_schema_version", None) or LEGACY_SCHEMA_VERSION)
    if schema_version != PHOTO_UNDERSTANDING_SCHEMA_VERSION:
        if schema_version != LEGACY_SCHEMA_VERSION:
            logger.warning(
                "Unknown understanding_schema_version '%s' for project_id=%s; using the legacy prompt.",
                schema_version,
                project_id,
            )
        return UnderstandingMode(schema_version=LEGACY_SCHEMA_VERSION)
    try:
        variant = resolve_prompt_variant(getattr(row, "understanding_prompt_variant", None))
    except ValueError:
        variant = PROMPT_VARIANT_STANDARD
    template = (
        db.query(ProjectPromptTemplate)
        .filter(
            ProjectPromptTemplate.project_id == project_id,
            ProjectPromptTemplate.task_type == TASK_PHOTO_UNDERSTANDING_V3,
            ProjectPromptTemplate.is_active.is_(True),
        )
        .order_by(ProjectPromptTemplate.version.desc(), ProjectPromptTemplate.id.desc())
        .first()
    )
    return UnderstandingMode(schema_version=PHOTO_UNDERSTANDING_SCHEMA_VERSION, variant=variant, template=template)


def read_analysis_revision(db: Session, project_id: int, photo_id: int) -> int:
    row = (
        db.query(PhotoAIAnalysis.analysis_revision)
        .filter(
            PhotoAIAnalysis.project_id == project_id,
            PhotoAIAnalysis.photo_id == photo_id,
        )
        .first()
    )
    return int(row[0] or 0) if row is not None else 0


def compute_input_image_hash(image_path: str, photo: Any) -> Optional[str]:
    """Identify the image actually analyzed.

    Images: the content hash of the (thumbnail) file sent to the model. Videos
    are sampled from the original, so the photo's file identity is used.
    """
    path = Path(str(image_path or ""))
    if path.suffix.lower() in VIDEO_SUFFIXES:
        file_hash = getattr(photo, "file_hash", None)
        if file_hash:
            return f"video:{file_hash}"
        size = getattr(photo, "file_size", None)
        mtime_ns = getattr(photo, "file_mtime_ns", None)
        return f"video:{size}:{mtime_ns}" if size or mtime_ns else None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


@dataclass(frozen=True)
class UnderstandingOutcome:
    schema_version: str
    payload: PhotoUnderstandingV3
    prompt_version: str
    template_id: Optional[int]
    raw_text: str
    input_image_hash: Optional[str]
    duration_ms: int
    parse_attempts: int
    input_hash_ms: int = 0
    parse_ms: int = 0
    vlm_request_ms: int = 0
    vlm_attempt_metrics: tuple[dict[str, Any], ...] = ()
    parse_attempt_codes: tuple[str, ...] = ()

    @property
    def output_chars(self) -> int:
        return len(self.raw_text)


def understand_photo(
    *,
    analyze_image_fn: Callable[..., str],
    image_path: str,
    photo: Any,
    provider: Optional[str],
    endpoint_url: Optional[str],
    model_name: Optional[str],
    system_text: str,
    user_text: str,
    temperature: Optional[float],
    top_p: Optional[float],
    max_tokens: int,
    max_retry_tokens: Optional[int] = None,
    max_parse_retries: int = 1,
    max_total_vlm_attempts: Optional[int] = None,
    variant: str,
    template_id: Optional[int] = None,
    template_version: Optional[int] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> UnderstandingOutcome:
    """Call the vision model and parse strictly with a bounded repair retry."""
    started = time.monotonic()
    initial_max_tokens = int(max_tokens)
    retry_max_tokens = (
        initial_max_tokens
        if max_retry_tokens is None
        else max(initial_max_tokens, int(max_retry_tokens))
    )
    total_attempts = max_total_vlm_attempts or (max_parse_retries + 1)
    total_attempts = max(1, min(int(total_attempts), max_parse_retries + 1))
    input_hash_started = time.perf_counter()
    input_hash = compute_input_image_hash(image_path, photo)
    input_hash_ms = int((time.perf_counter() - input_hash_started) * 1000)
    attempts = 0
    parse_ms_total = 0
    raw_text = ""
    last_error: Optional[UnderstandingParseError] = None
    attempt_metrics: list[dict[str, Any]] = []
    parse_attempt_codes: list[str] = []
    prompt_text = user_text
    for _attempt in range(total_attempts):
        current_max_tokens = (
            initial_max_tokens
            if attempts == 0 or last_error is None or last_error.code != "json_truncated"
            else retry_max_tokens
        )
        attempts += 1
        request_metrics: dict[str, Any] = {}
        raw_text = analyze_image_fn(
            image_path,
            provider=provider,
            endpoint_url=endpoint_url,
            model_name=model_name,
            prompt_text=prompt_text,
            system_text=system_text,
            temperature=temperature,
            top_p=top_p,
            max_tokens=current_max_tokens,
            should_cancel=should_cancel,
            metrics=request_metrics,
        )
        attempt_metrics.append(
            {
                "attempt": attempts,
                "max_tokens": current_max_tokens,
                **request_metrics,
            }
        )
        parse_started = time.perf_counter()
        try:
            payload = parse_photo_understanding(raw_text)
        except UnderstandingParseError as exc:
            parse_ms_total += int((time.perf_counter() - parse_started) * 1000)
            last_error = exc
            parse_attempt_codes.append(exc.code)
            logger.warning(
                "PhotoUnderstanding output invalid (attempt %d, code=%s): %s", attempts, exc.code, exc
            )
            prompt_text = build_understanding_retry_user_prompt(error_summary=str(exc))
            continue
        parse_ms_total += int((time.perf_counter() - parse_started) * 1000)
        return UnderstandingOutcome(
            schema_version=PHOTO_UNDERSTANDING_SCHEMA_VERSION,
            payload=payload,
            prompt_version=resolve_understanding_prompt_version(
                variant, template_id=template_id, template_version=template_version
            ),
            template_id=template_id,
            raw_text=raw_text,
            input_image_hash=input_hash,
            duration_ms=int((time.monotonic() - started) * 1000),
            parse_attempts=attempts,
            input_hash_ms=input_hash_ms,
            parse_ms=parse_ms_total,
            vlm_request_ms=sum(
                int(item.get("request_ms") or 0) for item in attempt_metrics
            ),
            vlm_attempt_metrics=tuple(attempt_metrics),
            parse_attempt_codes=tuple(parse_attempt_codes),
        )
    assert last_error is not None
    # The code travels in the message too: ai_jobs stores only the text.
    code = f"understanding_{last_error.code}"
    error = VLMRequestError(
        f"{code}: vision model did not return a valid PhotoUnderstanding V3 payload; {last_error}",
        retryable=True,
        code=code,
    )
    error.vlm_attempt_metrics = tuple(attempt_metrics)
    error.parse_ms = parse_ms_total
    error.parse_attempt_codes = tuple(parse_attempt_codes)
    error.input_hash_ms = input_hash_ms
    raise error


def _payload_items(payload: Dict[str, Any], name: str) -> List[Dict[str, Any]]:
    values = payload.get(name) if isinstance(payload, dict) else None
    return [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []


def _concepts(items: List[Dict[str, Any]]) -> List[str]:
    result: List[str] = []
    for item in items:
        status = str(item.get("status") or "observed")
        if status not in EMBEDDABLE_STATUSES:
            continue
        concept = str(item.get("concept") or "").strip()
        if concept and concept not in result:
            result.append(concept)
    return result


def derive_legacy_fields(payload: PhotoUnderstandingV3) -> Dict[str, Any]:
    """Project a V3 payload onto the legacy display columns.

    These columns stay what the tag browser and the V2 keyword search read;
    for a V3 analysis they are a *derived view* of ``semantic_payload``.
    """
    data = payload.to_storage_payload()
    scenes = _concepts(_payload_items(data, "scenes"))
    objects = _concepts(_payload_items(data, "objects"))
    activities = _concepts(_payload_items(data, "activities"))
    quality_tags = [str(tag) for tag in ((data.get("quality") or {}).get("tags") or []) if str(tag).strip()]
    location_clues = _concepts(_payload_items(data, "location_clues"))
    ocr_items = [
        str(item.get("text") or "")
        for item in ((data.get("ocr") or {}).get("items") or [])
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    visual = _concepts(_payload_items(data, "visual_attributes"))
    atmosphere = _concepts(_payload_items(data, "atmosphere"))
    semantic_concepts: List[str] = []
    for concept in (*scenes, *objects, *activities, *visual, *atmosphere, *location_clues):
        if concept not in semantic_concepts:
            semantic_concepts.append(concept)

    confidences = []
    for name in ("scenes", "objects", "activities", "relations", "visual_attributes", "atmosphere", "location_clues"):
        for item in _payload_items(data, name):
            value = item.get("confidence")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                confidences.append(float(value))
            for attribute in item.get("attributes") or []:
                if isinstance(attribute, dict) and isinstance(attribute.get("confidence"), (int, float)):
                    confidences.append(float(attribute["confidence"]))

    # Unknown people count stays NULL; 0 is only written when it was observed.
    people = data.get("people") or {}
    visible_count = people.get("visible_count")
    people_count = int(visible_count) if people.get("count_status") == "observed" and visible_count is not None else None

    return {
        "caption": str(data.get("caption") or ""),
        "ocr_text": "\n".join(ocr_items),
        "scene_tags": scenes,
        "object_tags": objects,
        "activity_tags": activities,
        "quality_tags": quality_tags,
        "location_clues": location_clues,
        "semantic_concepts": semantic_concepts,
        "people_count": people_count,
        # Auxiliary only: the model's self-reported mean confidence.
        "confidence": (sum(confidences) / len(confidences)) if confidences else None,
    }


def persist_understanding_analysis(
    db: Session,
    *,
    project_id: int,
    photo_id: int,
    outcome: UnderstandingOutcome,
    base_revision: int,
    photo: Any,
    model_name: Optional[str],
    location_merger: Optional[Callable[[List[str], Any], List[str]]] = None,
    keyword_merger: Optional[Callable[[List[str], List[str]], List[str]]] = None,
) -> PhotoAIAnalysis:
    """Upsert the V3 analysis in place, guarded by the revision read at job start."""
    current_revision = read_analysis_revision(db, project_id, photo_id)
    if current_revision != int(base_revision):
        raise StaleAnalysisError(
            f"photo_id={photo_id}: analysis revision moved from {base_revision} to {current_revision} "
            "while this job was running; the newer analysis is kept."
        )
    fields = derive_legacy_fields(outcome.payload)
    location_clues = fields["location_clues"]
    if location_merger is not None:
        location_clues = location_merger(location_clues, photo)
    search_keywords = list(fields["scene_tags"])
    for name in ("object_tags", "activity_tags", "quality_tags"):
        search_keywords = _extend_unique(search_keywords, fields[name])
    search_keywords = _extend_unique(search_keywords, location_clues)
    if keyword_merger is not None:
        search_keywords = keyword_merger(search_keywords, location_clues)

    payload = outcome.payload.to_storage_payload()
    raw_result = dict(payload)
    raw_result["semantic_concepts"] = fields["semantic_concepts"]
    raw_result["search_keywords"] = search_keywords
    now = datetime.now(timezone.utc)

    row = (
        db.query(PhotoAIAnalysis)
        .filter(
            PhotoAIAnalysis.project_id == project_id,
            PhotoAIAnalysis.photo_id == photo_id,
        )
        .first()
    )
    values = {
        "model_name": model_name,
        "caption": fields["caption"],
        "ocr_text": fields["ocr_text"],
        "scene_tags": fields["scene_tags"],
        "object_tags": fields["object_tags"],
        "activity_tags": fields["activity_tags"],
        "quality_tags": fields["quality_tags"],
        "location_clues": location_clues,
        "search_keywords": search_keywords,
        "semantic_concepts": fields["semantic_concepts"],
        "people_count": fields["people_count"],
        "confidence": fields["confidence"],
        "raw_result": raw_result,
        "schema_version": PHOTO_UNDERSTANDING_SCHEMA_VERSION,
        "analysis_revision": int(base_revision) + 1,
        "semantic_payload": payload,
        "prompt_version": outcome.prompt_version,
        "input_image_hash": outcome.input_image_hash,
        "source_file_hash": getattr(photo, "file_hash", None),
        "analysis_status": "ready",
        "analysis_completeness": outcome.payload.completeness(),
        "updated_at": now,
    }
    if row is None:
        row = PhotoAIAnalysis(project_id=project_id, photo_id=photo_id, created_at=now, **values)
        db.add(row)
    else:
        for name, value in values.items():
            setattr(row, name, value)
    db.flush()
    return row


def _extend_unique(target: List[str], values: List[str]) -> List[str]:
    merged = list(target)
    for value in values:
        text = str(value).strip()
        if text and text not in merged:
            merged.append(text)
    return merged
