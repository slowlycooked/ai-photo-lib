"""LLM-first QueryPlan V3 planner.

One logical planning call per query. The primary route, the baseline route
and the single repair attempt share one total time budget, so a dead route
never stacks several full-length timeouts.

Failure never falls back to the V2 rule engine. It yields an explicitly
*degraded* plan: the raw query as one semantic condition, marked degraded,
claiming nothing verified.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
from zoneinfo import ZoneInfo

from . import limits, plan_validator
from .contracts import QueryPlanV3, SemanticCondition, query_plan_v3_json_schema
from .planner_prompt import (
    PRESETS,
    PROMPT_VERSION,
    build_repair_prompts,
    build_system_prompt,
    build_user_prompt,
)
from .planner_transport import (
    PlannerOutputTruncated,
    PlannerTimeoutError,
    PlannerTransportError,
    PlannerTransportResult,
    PlannerUnreachableError,
    TransportCallable,
    call_planner_endpoint,
    normalize_chat_url,
)

#: V3 decides its own output budget; the V2 default of 512 truncates plans.
DEFAULT_MAX_TOKENS = 1536
DEFAULT_TIMEOUT_SECONDS = 20
#: Strict JSON Schema is opt-in. Measured on the local llama.cpp server
#: (2026-12-09, Qwen3-8B): the schema-to-grammar conversion dropped the
#: ``kind`` discriminator from every condition and left ``retrieval_queries``
#: unbounded, so the model repeated list items until max_tokens (1536 tokens,
#: 40 s). The same prompts finish in about 10 s with ``json_object`` mode.
DEFAULT_SEND_JSON_SCHEMA = False
#: Total planner budget = ``timeout_seconds``. An attempt shorter than this is
#: not worth starting.
MIN_ATTEMPT_SECONDS = 1.0
CACHE_TTL_SECONDS = 600.0
CACHE_MAX_SIZE = 256


class FailureReason(str, Enum):
    PLANNER_TIMEOUT = "planner_timeout"
    PLANNER_UNAVAILABLE = "planner_unavailable"
    SCHEMA_VALIDATION_FAILED = "schema_validation_failed"
    OUTPUT_TRUNCATED = "output_truncated"
    UNSUPPORTED_QUERY = "unsupported_query"
    PLANNER_DISABLED = "planner_disabled"


@dataclass(frozen=True)
class PlannerTarget:
    """One planner endpoint. ``api_key`` is never included in debug output."""

    endpoint_url: str
    api_key: str = ""
    model_name: str = ""
    route_used: str = "primary"  # primary | baseline
    route_profile_id: Optional[int] = None
    route_profile_name: str = ""
    route_source: str = ""

    def same_endpoint(self, other: "PlannerTarget") -> bool:
        return (
            normalize_chat_url(self.endpoint_url) == normalize_chat_url(other.endpoint_url)
            and self.model_name.strip() == other.model_name.strip()
        )


def _optional_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def target_from_settings(settings: Mapping[str, Any]) -> PlannerTarget:
    """Build the primary target from ``resolve_query_planner_settings`` output."""
    return PlannerTarget(
        endpoint_url=str(settings.get("endpoint_url") or "").strip(),
        api_key=str(settings.get("api_key") or ""),
        model_name=str(settings.get("model_name") or "").strip(),
        route_profile_id=_optional_int(settings.get("route_profile_id")),
        route_profile_name=str(settings.get("route_profile_name") or ""),
        route_source=str(settings.get("route_source") or ""),
    )


def resolve_baseline_target(settings: Mapping[str, Any]) -> Optional[PlannerTarget]:
    """The global .env planner, when it is a different endpoint than the primary.

    Mirrors the V2 behaviour: a dead route is retried once on the baseline
    planner before degrading.
    """
    from ....config import settings as global_settings

    url = str(getattr(global_settings, "query_planner_base_url", "") or "").strip()
    model = str(getattr(global_settings, "query_planner_alias", "") or "").strip()
    if not url or not model:
        return None
    baseline = PlannerTarget(
        endpoint_url=url,
        api_key=str(getattr(global_settings, "openai_api_key", "") or settings.get("api_key") or ""),
        model_name=model,
        route_used="baseline",
        route_source="baseline",
    )
    if baseline.same_endpoint(target_from_settings(settings)):
        return None
    return baseline


@dataclass
class PlannerDiagnostics:
    """Everything needed to explain one planning call. No secrets."""

    status: str = "success"  # success | degraded
    reason: Optional[str] = None
    route_used: str = "none"  # none | primary | baseline
    model: str = ""
    prompt_version: str = PROMPT_VERSION
    preset: str = "full"
    invocation_count: int = 0
    repair_count: int = 0
    cache_hit: bool = False
    latency_ms: int = 0
    truncated: bool = False
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    finish_reason: str = ""
    error: str = ""
    issues: List[Dict[str, Any]] = field(default_factory=list)
    normalizations: List[str] = field(default_factory=list)
    route_profile_id: Optional[int] = None
    route_profile_name: str = ""
    route_source: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = dataclasses.asdict(self)
        data["reason"] = self.reason.value if isinstance(self.reason, FailureReason) else self.reason
        return data


@dataclass
class PlannerOutcome:
    plan: QueryPlanV3
    degraded: bool
    diagnostics: PlannerDiagnostics

    @property
    def reason(self) -> Optional[str]:
        return self.diagnostics.reason.value if self.diagnostics.reason else None


class PlanCache:
    """Bounded TTL cache of validated plans. Grounding results never enter it."""

    def __init__(
        self,
        *,
        max_size: int = CACHE_MAX_SIZE,
        ttl_seconds: float = CACHE_TTL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_size = max_size
        self._ttl = ttl_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, Tuple[float, QueryPlanV3, Tuple[str, ...]]]" = OrderedDict()

    def get(self, key: str) -> Optional[Tuple[QueryPlanV3, Tuple[str, ...]]]:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires_at, plan, notes = item
            if self._monotonic() >= expires_at:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return plan, notes

    def put(self, key: str, plan: QueryPlanV3, normalizations: Tuple[str, ...] = ()) -> None:
        with self._lock:
            self._items[key] = (self._monotonic() + self._ttl, plan, normalizations)
            self._items.move_to_end(key)
            while len(self._items) > self._max_size:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def build_cache_key(
    *,
    project_id: Optional[int],
    query: str,
    target: PlannerTarget,
    preset: str,
    send_json_schema: bool,
    local_date: str,
    timezone: str,
) -> str:
    """Plan-cache key (plan 三.14.1). Relative time dies with the local date."""
    payload = json.dumps(
        [
            limits.SCHEMA_VERSION,
            PROMPT_VERSION,
            project_id,
            query,
            target.model_name.strip(),
            normalize_chat_url(target.endpoint_url),
            target.route_profile_id,
            target.route_profile_name,
            preset,
            bool(send_json_schema),
            local_date,
            timezone,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """First balanced JSON object in *text*; prose and code fences tolerated."""
    if not text:
        return None
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    try:
        data = json.loads(stripped)
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    for start, char in enumerate(text):
        if char != "{":
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            current = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
            elif current == '"':
                in_string = True
            elif current == "{":
                depth += 1
            elif current == "}":
                depth -= 1
                if depth == 0:
                    try:
                        data = json.loads(text[start : index + 1])
                    except ValueError:
                        break
                    if isinstance(data, dict):
                        return data
                    break
    return None


def build_degraded_plan(query: str, reason: FailureReason) -> QueryPlanV3:
    """Explicitly degraded plan: the raw query as one unverified semantic condition."""
    concept = query.strip()[: limits.MAX_CONCEPT_LENGTH] or "empty query"
    condition = SemanticCondition(id="c1", facet="general", concept=concept, source_text=query.strip())
    return QueryPlanV3(
        original_query=query.strip()[: limits.MAX_TEXT_LENGTH * 5],
        conditions=[condition],
        expression={"op": "and", "children": [{"ref": "c1"}]},
    )


def _issue_summary(issues: List[plan_validator.PlanIssue], limit: int = 5) -> str:
    return "; ".join(f"{issue.code}: {issue.message}" for issue in issues[:limit])


class V3QueryPlanner:
    """Plans one query into a QueryPlan V3, or into an explicit degraded plan."""

    def __init__(
        self,
        *,
        transport: TransportCallable = call_planner_endpoint,
        cache: Optional[PlanCache] = None,
        preset: str = "full",
        max_tokens: int = DEFAULT_MAX_TOKENS,
        send_json_schema: bool = DEFAULT_SEND_JSON_SCHEMA,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if preset not in PRESETS:
            raise ValueError(f"unknown planner prompt preset {preset!r}")
        self._transport = transport
        self._cache = cache if cache is not None else PlanCache(monotonic=monotonic)
        self._preset = preset
        self._max_tokens = int(max_tokens)
        self._send_json_schema = bool(send_json_schema)
        self._monotonic = monotonic

    @property
    def cache(self) -> PlanCache:
        return self._cache

    @property
    def preset(self) -> str:
        return self._preset

    def plan(
        self,
        query: str,
        *,
        settings: Mapping[str, Any],
        now: datetime,
        timezone: str = "Asia/Shanghai",
        project_id: Optional[int] = None,
        baseline_target: Optional[PlannerTarget] = None,
    ) -> PlannerOutcome:
        """Plan *query*. ``settings`` is ``resolve_query_planner_settings`` output."""
        query = str(query or "").strip()
        zone = ZoneInfo(timezone)
        if now.tzinfo is None:
            now = now.replace(tzinfo=zone)
        local_now = now.astimezone(zone)
        started = self._monotonic()

        primary = target_from_settings(settings)
        enabled = bool(settings.get("enabled", True))
        diagnostics = PlannerDiagnostics(
            preset=self._preset,
            route_profile_id=primary.route_profile_id,
            route_profile_name=primary.route_profile_name,
            route_source=primary.route_source,
        )
        if not query:
            return self._degraded(
                query, diagnostics, FailureReason.UNSUPPORTED_QUERY, started, error="empty query"
            )
        if not enabled or not primary.endpoint_url or not primary.model_name:
            return self._degraded(
                query,
                diagnostics,
                FailureReason.PLANNER_DISABLED,
                started,
                error="planner disabled or not configured",
            )

        cache_key = build_cache_key(
            project_id=project_id,
            query=query,
            target=primary,
            preset=self._preset,
            send_json_schema=self._send_json_schema,
            local_date=local_now.date().isoformat(),
            timezone=timezone,
        )
        cached = self._cache.get(cache_key)
        if cached is not None:
            plan, notes = cached
            diagnostics.cache_hit = True
            diagnostics.normalizations = list(notes)
            diagnostics.route_used = "primary"
            diagnostics.model = primary.model_name
            diagnostics.latency_ms = int((self._monotonic() - started) * 1000)
            return PlannerOutcome(plan, False, diagnostics)

        targets = [primary]
        if baseline_target is not None and enabled and not primary.same_endpoint(baseline_target):
            targets.append(dataclasses.replace(baseline_target, route_used="baseline"))

        budget = max(float(settings.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS), MIN_ATTEMPT_SECONDS)
        deadline = started + budget
        last_reason = FailureReason.PLANNER_UNAVAILABLE
        last_error = "no planner route was attempted"
        last_issues: List[Dict[str, Any]] = []

        for target in targets:
            remaining = deadline - self._monotonic()
            if remaining < MIN_ATTEMPT_SECONDS:
                last_reason, last_error = FailureReason.PLANNER_TIMEOUT, "planner time budget exhausted"
                break
            diagnostics.route_used = target.route_used
            diagnostics.model = target.model_name
            diagnostics.route_profile_id = target.route_profile_id
            diagnostics.route_profile_name = target.route_profile_name
            diagnostics.route_source = target.route_source
            diagnostics.invocation_count += 1
            try:
                attempt = self._invoke(target, query, local_now, timezone, settings, remaining)
            except PlannerOutputTruncated as exc:
                diagnostics.truncated = True
                last_reason, last_error = FailureReason.OUTPUT_TRUNCATED, str(exc)
                break
            except PlannerTimeoutError as exc:
                last_reason, last_error = FailureReason.PLANNER_TIMEOUT, str(exc)
                break
            except PlannerTransportError as exc:  # includes unreachable
                last_reason, last_error = FailureReason.PLANNER_UNAVAILABLE, str(exc)
                continue

            self._absorb(diagnostics, attempt)
            result = self._parse(attempt.text)
            last_issues = [issue.to_dict() for issue in result.issues]
            if result.ok:
                return self._success(cache_key, result, diagnostics, started)
            if result.over_limit:
                last_reason = FailureReason.UNSUPPORTED_QUERY
                last_error = _issue_summary(result.issues)
                break

            if diagnostics.repair_count >= 1:
                last_reason, last_error = FailureReason.SCHEMA_VALIDATION_FAILED, _issue_summary(result.issues)
                continue
            remaining = deadline - self._monotonic()
            if remaining < MIN_ATTEMPT_SECONDS:
                last_reason, last_error = FailureReason.PLANNER_TIMEOUT, "planner time budget exhausted"
                break
            diagnostics.repair_count = 1
            diagnostics.invocation_count += 1
            try:
                repaired = self._invoke(
                    target, query, local_now, timezone, settings, remaining, repair_for=(attempt.text, result.issues)
                )
            except PlannerOutputTruncated as exc:
                diagnostics.truncated = True
                last_reason, last_error = FailureReason.OUTPUT_TRUNCATED, str(exc)
                break
            except PlannerTimeoutError as exc:
                last_reason, last_error = FailureReason.PLANNER_TIMEOUT, str(exc)
                break
            except PlannerTransportError as exc:
                last_reason, last_error = FailureReason.PLANNER_UNAVAILABLE, str(exc)
                continue
            self._absorb(diagnostics, repaired)
            repaired_result = self._parse(repaired.text)
            last_issues = [issue.to_dict() for issue in repaired_result.issues]
            if repaired_result.ok:
                return self._success(cache_key, repaired_result, diagnostics, started)
            if repaired_result.over_limit:
                last_reason, last_error = FailureReason.UNSUPPORTED_QUERY, _issue_summary(repaired_result.issues)
                break
            last_reason = FailureReason.SCHEMA_VALIDATION_FAILED
            last_error = _issue_summary(repaired_result.issues)

        return self._degraded(
            query, diagnostics, last_reason, started, error=last_error, issues=last_issues
        )

    # ── Internals ───────────────────────────────────────────────────────────
    def _invoke(
        self,
        target: PlannerTarget,
        query: str,
        local_now: datetime,
        timezone: str,
        settings: Mapping[str, Any],
        timeout_seconds: float,
        *,
        repair_for: Optional[Tuple[str, List[plan_validator.PlanIssue]]] = None,
    ) -> PlannerTransportResult:
        if repair_for is None:
            system_prompt = build_system_prompt(self._preset)
            user_prompt = build_user_prompt(query, now=local_now, timezone=timezone)
        else:
            raw_text, issues = repair_for
            system_prompt, user_prompt = build_repair_prompts(
                query, raw_text, [issue.to_dict() for issue in issues]
            )
        transport_result = self._transport(
            endpoint_url=target.endpoint_url,
            api_key=target.api_key,
            model_name=target.model_name,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=float(settings.get("temperature", 0.0) or 0.0),
            top_p=float(settings.get("top_p", 0.8) or 0.8),
            max_tokens=self._max_tokens,
            timeout_seconds=max(timeout_seconds, MIN_ATTEMPT_SECONDS),
            json_schema=query_plan_v3_json_schema() if self._send_json_schema and repair_for is None else None,
        )
        return transport_result

    @staticmethod
    def _parse(text: str) -> plan_validator.PlanValidationResult:
        data = extract_json_object(text)
        if data is None:
            return plan_validator.PlanValidationResult(
                None,
                [plan_validator.PlanIssue("invalid_json", "output does not contain a JSON object")],
            )
        return plan_validator.parse_query_plan(data)

    @staticmethod
    def _absorb(diagnostics: PlannerDiagnostics, attempt: PlannerTransportResult) -> None:
        diagnostics.prompt_tokens = attempt.prompt_tokens
        diagnostics.completion_tokens = attempt.completion_tokens
        diagnostics.finish_reason = attempt.finish_reason

    def _success(
        self,
        cache_key: str,
        result: plan_validator.PlanValidationResult,
        diagnostics: PlannerDiagnostics,
        started: float,
    ) -> PlannerOutcome:
        assert result.plan is not None
        notes = tuple(result.normalizations)
        diagnostics.normalizations = list(notes)
        diagnostics.latency_ms = int((self._monotonic() - started) * 1000)
        self._cache.put(cache_key, result.plan, notes)
        return PlannerOutcome(result.plan, False, diagnostics)

    def _degraded(
        self,
        query: str,
        diagnostics: PlannerDiagnostics,
        reason: FailureReason,
        started: float,
        error: str = "",
        issues: Optional[List[Dict[str, Any]]] = None,
    ) -> PlannerOutcome:
        diagnostics.status = "degraded"
        diagnostics.reason = reason
        diagnostics.error = error
        if issues:
            diagnostics.issues = list(issues)
        diagnostics.latency_ms = int((self._monotonic() - started) * 1000)
        return PlannerOutcome(build_degraded_plan(query, reason), True, diagnostics)
