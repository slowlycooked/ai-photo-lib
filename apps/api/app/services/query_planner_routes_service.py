"""System-level query planner routes: list, probe, switch and side-by-side compare.

A route is a system AI service profile with capability ``query_planner``. The
profile marked as default is the system route that projects follow unless they
configured a planner of their own (see ``resolve_query_planner_settings``).
Switching the route is a data change only: the next search picks it up, no
service restart is involved.
"""
from __future__ import annotations

import dataclasses
import logging
import time
from typing import Any, Optional

import httpx
from sqlalchemy.orm import Session

from ..models.project import Project
from ..models.user import AIServiceProfile
from ..schemas.user import AIServiceProfileUpdate
from .project_query_planner_settings_service import (
    QUERY_PLANNER_PROFILE_CAPABILITY,
    _as_int,
    _as_text,
    planner_prompt_preset_for_profile,
    resolve_route_timeout,
)
from .search.app_service import _build_orchestrator_deps
from .search.orchestrator import SearchOrchestrator
from .search.settings_resolver import SearchSettingsResolver
from .search.types import EffectiveSearchSettings
from .user_service import AIServiceProfileService

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_SECONDS = 2.5

_PLANNER_DEBUG_KEYS = (
    "model",
    "latency_ms",
    "used_fallback",
    "fallback_reason",
    "planner_route",
    "prompt_preset",
    "route_profile",
    "route_source",
    "cache_hit",
    "repair_attempted",
    "truncated",
    "error",
    "route_fallback",
    "v2_dropped_time_ranges",
    "v2_dropped_has_gps",
)
_COMPARABLE_ITEM_KEYS = (
    "photo_id",
    "thumbnail_url",
    "taken_at",
    "score",
    "matched_tags",
    "evidence_level",
)


class PlannerRouteError(RuntimeError):
    """A route request that cannot be carried out; carries an HTTP status."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


class _RouteSettingsResolver:
    """Stand-in settings resolver that pins one planner route for a search."""

    def __init__(self, settings: EffectiveSearchSettings) -> None:
        self._settings = settings

    def resolve(self, db: Session, project_id: int) -> EffectiveSearchSettings:
        return self._settings

    @staticmethod
    def defaults() -> EffectiveSearchSettings:
        return SearchSettingsResolver.defaults()


def models_url_for(endpoint_url: str) -> str:
    """OpenAI-compatible ``/models`` URL of a chat-completions or base endpoint."""
    url = str(endpoint_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    return f"{url}/models"


def probe_planner_route(
    endpoint_url: str,
    model_name: str,
    api_key: str = "",
) -> dict[str, Any]:
    """Cheap liveness check: can the endpoint answer, and does it list the model?"""
    url = models_url_for(endpoint_url)
    if not str(endpoint_url or "").strip():
        return {
            "reachable": False,
            "model_listed": None,
            "probe_latency_ms": None,
            "probe_detail": "未配置 endpoint",
        }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=PROBE_TIMEOUT_SECONDS) as client:
            response = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return {
            "reachable": False,
            "model_listed": None,
            "probe_latency_ms": None,
            "probe_detail": f"无法连接（{exc.__class__.__name__}）",
        }
    latency_ms = int((time.perf_counter() - started) * 1000)
    if response.status_code != 200:
        return {
            "reachable": True,
            "model_listed": None,
            "probe_latency_ms": latency_ms,
            "probe_detail": f"服务在线（HTTP {response.status_code}），无法确认模型",
        }
    try:
        data = response.json()
    except ValueError:
        data = None
    listed_ids = [
        str(item.get("id"))
        for item in ((data or {}).get("data") or [])
        if isinstance(item, dict)
    ]
    model_listed = model_name in listed_ids
    return {
        "reachable": True,
        "model_listed": model_listed,
        "probe_latency_ms": latency_ms,
        "probe_detail": "" if model_listed else f"服务在线，但未找到模型 {model_name}",
    }


def _query_planner_profiles(db: Session, *, enabled_only: bool = False) -> list[AIServiceProfile]:
    query = db.query(AIServiceProfile).filter(
        AIServiceProfile.capability == QUERY_PLANNER_PROFILE_CAPABILITY
    )
    if enabled_only:
        query = query.filter(AIServiceProfile.enabled.is_(True))
    return (
        query.order_by(
            AIServiceProfile.is_default.desc(),
            AIServiceProfile.enabled.desc(),
            AIServiceProfile.name.asc(),
            AIServiceProfile.id.asc(),
        )
        .all()
    )


def list_planner_routes(db: Session, *, probe: bool = True) -> dict[str, Any]:
    """Every planner route with its health, plus the active system route."""
    profile_service = AIServiceProfileService(db)
    routes: list[dict[str, Any]] = []
    active_profile_id: Optional[int] = None
    for row in _query_planner_profiles(db):
        is_active = bool(row.enabled and row.is_default)
        if is_active and active_profile_id is None:
            active_profile_id = int(row.id)
        status: dict[str, Any] = {
            "profile": profile_service._to_response(row, admin=True),
            "is_active": is_active,
            "prompt_preset": planner_prompt_preset_for_profile(row),
            "reachable": None,
            "model_listed": None,
            "probe_latency_ms": None,
            "probe_detail": "已停用，不探测",
        }
        if row.enabled and probe:
            status.update(probe_planner_route(row.endpoint_url, row.model_name, row.api_key or ""))
        elif row.enabled:
            status["probe_detail"] = ""
        routes.append(status)
    return {"active_profile_id": active_profile_id, "routes": routes}


def switch_planner_route(db: Session, profile_id: int) -> dict[str, Any]:
    """Make *profile_id* the system route every following project uses."""
    row = db.query(AIServiceProfile).filter(AIServiceProfile.id == profile_id).first()
    if row is None:
        raise PlannerRouteError("AI 服务不存在", status_code=404)
    if row.capability != QUERY_PLANNER_PROFILE_CAPABILITY:
        raise PlannerRouteError("该 AI 服务不是 Query Planner 路由")
    if not row.enabled:
        raise PlannerRouteError("该路由已停用，请先启用再切换", status_code=409)
    was_active = bool(row.is_default)
    # update_profile applies the one-default-per-capability rule and bumps the
    # search result caches, so results planned by the previous route are not
    # served under the new one.
    AIServiceProfileService(db).update_profile(
        profile_id, AIServiceProfileUpdate(is_default=True)
    )
    logger.info(
        "Query planner route switched. profile_id=%s name=%s was_active=%s",
        profile_id,
        row.name,
        was_active,
    )
    return list_planner_routes(db, probe=True)


def _route_settings(
    base: EffectiveSearchSettings,
    profile: AIServiceProfile,
) -> EffectiveSearchSettings:
    """The project's settings with the planner connection pinned to one route."""
    return dataclasses.replace(
        base,
        query_planner_provider=_as_text(profile.provider, base.query_planner_provider),
        query_planner_endpoint_url=_as_text(profile.endpoint_url),
        query_planner_api_key=_as_text(profile.api_key, ""),
        query_planner_model_name=_as_text(profile.model_name),
        query_planner_timeout_seconds=resolve_route_timeout(
            base.query_planner_timeout_seconds, _as_int(profile.timeout_seconds, 0)
        ),
        query_planner_prompt_preset=planner_prompt_preset_for_profile(profile),
        query_planner_route_profile_id=int(profile.id),
        query_planner_route_profile_name=_as_text(profile.name),
        query_planner_route_source="compare",
        # A comparison run must never be served from, or stored in, the search
        # result cache, and it must measure a fresh planning call instead of
        # reusing a plan cached for a normal search (or caching its own).
        query_planner_plan_cache_bypass=True,
        search_result_cache_ttl_seconds=0,
    )


def _plan_summary(debug_payload: dict) -> dict[str, Any]:
    resolved = debug_payload.get("resolved_constraints") or {}
    return {
        "intent": debug_payload.get("intent"),
        "semantic_query_text": debug_payload.get("semantic_query_text"),
        "metadata_filters": resolved.get("metadata") or debug_payload.get("metadata_filters") or {},
        "term_groups": debug_payload.get("term_groups") or {},
        "query_constraints": debug_payload.get("query_constraints") or {},
        "candidate_counts": debug_payload.get("candidate_counts") or {},
    }


def compare_planner_routes(
    db: Session,
    *,
    project_id: int,
    query: str,
    page_size: int,
) -> dict[str, Any]:
    """Run the same search through every enabled route and return both outcomes.

    Each run goes through the real search pipeline with only the planner
    connection replaced, so what is shown is what a search on that route would
    return. Routes run one after another so their latencies do not disturb each
    other.
    """
    project = (
        db.query(Project)
        .filter(Project.id == project_id, Project.deleted_at.is_(None))
        .first()
    )
    if project is None:
        raise PlannerRouteError("项目不存在", status_code=404)

    profiles = _query_planner_profiles(db, enabled_only=True)
    base = SearchSettingsResolver.resolve(db, project_id)
    results: list[dict[str, Any]] = []
    for profile in profiles:
        settings = _route_settings(base, profile)
        entry: dict[str, Any] = {
            "profile_id": int(profile.id),
            "name": _as_text(profile.name),
            "model_name": settings.query_planner_model_name,
            "is_active": bool(profile.is_default),
            "prompt_preset": settings.query_planner_prompt_preset,
            "ok": False,
            "error": None,
            "total": None,
            "search_ms": None,
            "planner": {},
            "plan": {},
            "photo_ids": [],
            "items": [],
        }
        started = time.perf_counter()
        try:
            deps = dataclasses.replace(
                _build_orchestrator_deps(),
                settings_resolver_cls=_RouteSettingsResolver(settings),
            )
            total, items, debug_payload = SearchOrchestrator(db, deps).search(
                query,
                page=1,
                page_size=page_size,
                project_id=project_id,
                mode="hybrid",
                debug=True,
            )
        except Exception as exc:  # noqa: BLE001 - one route failing must not hide the others
            db.rollback()
            logger.exception(
                "Planner route comparison failed. project_id=%s profile_id=%s",
                project_id,
                profile.id,
            )
            entry["error"] = str(exc)[:300]
            results.append(entry)
            continue

        debug_payload = debug_payload or {}
        planner_debug = debug_payload.get("query_planner") or {}
        rows = [item for item in (items or []) if isinstance(item, dict)]
        entry.update(
            {
                "ok": True,
                "total": int(total or 0),
                "search_ms": int((time.perf_counter() - started) * 1000),
                "planner": {
                    key: planner_debug.get(key)
                    for key in _PLANNER_DEBUG_KEYS
                    if planner_debug.get(key) not in (None, "", {})
                },
                "plan": _plan_summary(debug_payload),
                "photo_ids": [int(item["photo_id"]) for item in rows],
                "items": [
                    {key: item.get(key) for key in _COMPARABLE_ITEM_KEYS}
                    for item in rows
                ],
            }
        )
        results.append(entry)

    return {
        "query": query,
        "project_id": project_id,
        "planner_enabled": bool(base.query_planner_enabled),
        "project_route_profile_id": base.query_planner_route_profile_id,
        **_overlap_summary(results),
        "results": results,
    }


def _overlap_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    """How much the first pages of the routes agree with each other."""
    ok_results = [result for result in results if result["ok"]]
    id_sets = [set(result["photo_ids"]) for result in ok_results]
    overlap: list[dict[str, Any]] = []
    for result, ids in zip(ok_results, id_sets):
        others = [other for other in id_sets if other is not ids]
        shared = len(ids.intersection(*others)) if others else len(ids)
        overlap.append(
            {
                "profile_id": result["profile_id"],
                "shared": shared,
                "unique": len(ids) - shared,
            }
        )
    return {
        "common_to_all": (
            len(set.intersection(*id_sets)) if len(id_sets) >= 2 else 0
        ),
        "same_order": (
            ok_results[0]["photo_ids"] == ok_results[1]["photo_ids"]
            if len(ok_results) >= 2
            else None
        ),
        "overlap": overlap,
    }
