"""Engine selection for ``/projects/{id}/search``: ``v2`` (default) or ``v3``.

This module is the only place where the two engines meet. The V2 path is
called exactly as before; V3 gets its settings, planner, caches and session
factory here so that the ``search.v3`` package stays free of lookups.
"""
from __future__ import annotations

import copy
import dataclasses
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ...logging_config import should_include_search_debug_payload
from .v3 import limits
from .v3.cache import EmbeddingCache
from .v3.debug import build_debug
from .v3.engine import V3SearchEngine
from .v3.planner import PRESETS, PROMPT_VERSION, V3QueryPlanner
from .v3.result_builder import build_response
from .v3.settings import (
    DEFAULT_SEARCH_ENGINE_VERSION,
    SEARCH_ENGINE_VERSIONS,
    V3SearchSettings,
    resolve_search_engine_version,
    settings_from_mapping,
)
from .app_service import search_photos
from .result_cache import get_project_search_cache_epoch
from .settings_resolver import SearchSettingsResolver
from .types import EffectiveSearchSettings

CACHE_MAX_SIZE = 512


@dataclass(frozen=True)
class EngineSearchResult:
    """What the router needs: the V2 triple plus optional V3 response fields."""

    total: int
    items: List[Dict[str, Any]]
    debug_payload: Optional[Dict[str, Any]]
    search_version: str = "v2"
    extra: Dict[str, Any] = field(default_factory=dict)


# ── Process-wide runtime: one planner (plan cache) and one embedding cache ──

_RUNTIME_LOCK = threading.Lock()
_RUNTIME: Optional[Dict[str, Any]] = None


def _real_embed(texts, **kwargs):  # noqa: ANN001, ANN003
    # Resolved at call time so a patched client is honoured (tests, upgrades).
    from ...photo_understanding.retrieval import embed_texts
    return embed_texts(texts, **kwargs)


def get_v3_runtime() -> Dict[str, Any]:
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = {
                "planner": V3QueryPlanner(),
                "embedding_cache": EmbeddingCache(_real_embed, ttl_seconds=3600, max_size=8192),
                "result_cache": V3ResultCache(),
                # Sessions for parallel retrieval. None means the application's
                # own ``SessionLocal``; tests inject a factory on their database.
                "session_factory": None,
            }
        return _RUNTIME


def reset_v3_runtime() -> None:
    """Drop the shared planner, embedding and result caches (tests, rollout)."""
    global _RUNTIME
    with _RUNTIME_LOCK:
        _RUNTIME = None


def v3_cache_stats() -> Dict[str, Any]:
    runtime = get_v3_runtime()
    return {
        "plan_cache_size": len(runtime["planner"].cache),
        "embedding_cache": runtime["embedding_cache"].stats(),
        "result_cache": runtime["result_cache"].stats(),
    }


# ── Result cache (keyed by the same project epoch the V2 cache uses) ────────


class V3ResultCache:
    """TTL cache of complete, non-degraded V3 responses."""

    def __init__(self, max_size: int = CACHE_MAX_SIZE, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._max_size = max(1, int(max_size))
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._items: "OrderedDict[tuple, Tuple[float, EngineSearchResult]]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: tuple, ttl_seconds: int) -> Optional[EngineSearchResult]:
        if int(ttl_seconds) <= 0:
            return None
        now = self._monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                self.misses += 1
                return None
            created_at, value = entry
            if now - created_at > int(ttl_seconds):
                del self._items[key]
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return copy.deepcopy(value)

    def put(self, key: tuple, value: EngineSearchResult, ttl_seconds: int) -> None:
        if int(ttl_seconds) <= 0:
            return
        with self._lock:
            self._items[key] = (self._monotonic(), copy.deepcopy(value))
            self._items.move_to_end(key)
            while len(self._items) > self._max_size:
                self._items.popitem(last=False)

    def clear(self) -> int:
        with self._lock:
            removed = len(self._items)
            self._items.clear()
            return removed

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"entries": len(self._items), "hits": self.hits, "misses": self.misses}


# ── Settings ────────────────────────────────────────────────────────────────


def v3_settings_of(effective: EffectiveSearchSettings) -> Tuple[V3SearchSettings, List[str]]:
    return settings_from_mapping(effective.search_v3_settings)


def planner_settings_of(effective: EffectiveSearchSettings) -> Dict[str, Any]:
    return {
        "enabled": effective.query_planner_enabled,
        "endpoint_url": effective.query_planner_endpoint_url,
        "api_key": effective.query_planner_api_key,
        "model_name": effective.query_planner_model_name,
        "temperature": effective.query_planner_temperature,
        "top_p": effective.query_planner_top_p,
        "max_tokens": effective.query_planner_max_tokens,
        "timeout_seconds": effective.query_planner_timeout_seconds,
        "route_profile_id": effective.query_planner_route_profile_id,
        "route_profile_name": effective.query_planner_route_profile_name,
        "route_source": effective.query_planner_route_source,
    }


# ── Entry point ─────────────────────────────────────────────────────────────


def search_with_engine(
    db: Session,
    query: str,
    *,
    project_id: int,
    page: int = 1,
    page_size: int = 50,
    folder_id: Optional[int] = None,
    folder_scope: str = "subtree",
    mode: str = "auto",
    debug: bool = False,
    engine: Optional[str] = None,
    compare: bool = False,
    explicit_mode: bool = False,
    face_count_min: Optional[int] = None,
    face_count_max: Optional[int] = None,
    has_review_pending: Optional[bool] = None,
    has_unnamed_people: Optional[bool] = None,
    self_person_resolver: Optional[Callable[[int], Optional[int]]] = None,
) -> EngineSearchResult:
    """Run the selected engine. ``compare`` adds the other engine's summary.

    ``explicit_mode`` is a caller asking for the keyword-only or vector-only
    legacy search by name; such a request always uses the V2 pipeline.
    """
    effective = SearchSettingsResolver.resolve(db, project_id)
    version = resolve_search_engine_version(
        {"search_engine_version": effective.search_engine_version}, engine
    )
    if version not in SEARCH_ENGINE_VERSIONS:  # pragma: no cover - guarded by resolve
        version = DEFAULT_SEARCH_ENGINE_VERSION
    if explicit_mode and engine is None:
        version = "v2"

    common = dict(
        page=page,
        page_size=page_size,
        project_id=project_id,
        folder_id=folder_id,
        folder_scope=folder_scope,
        face_count_min=face_count_min,
        face_count_max=face_count_max,
        has_review_pending=has_review_pending,
        has_unnamed_people=has_unnamed_people,
    )
    if version == "v2" and not compare:
        total, items, debug_payload = search_photos(db, query, mode=mode, debug=debug, **common)
        return EngineSearchResult(total, items, debug_payload)

    if version == "v2":
        total, items, debug_payload = search_photos(db, query, mode=mode, debug=debug, **common)
        selected = EngineSearchResult(total, items, debug_payload)
        other = _run_v3(db, query, effective, common, debug=debug, self_person_resolver=self_person_resolver)
    else:
        selected = _run_v3(db, query, effective, common, debug=debug, self_person_resolver=self_person_resolver)
        total, items, debug_payload = search_photos(db, query, mode=mode, debug=True, **common)
        other = EngineSearchResult(total, items, debug_payload)

    comparison = _compare(query, selected, other, version)
    payload = dict(selected.debug_payload or {})
    payload["compare"] = comparison
    return dataclasses.replace(selected, debug_payload=payload)


def _compare(query: str, selected: EngineSearchResult, other: EngineSearchResult, version: str) -> Dict[str, Any]:
    """Side-by-side summary; which entry is which engine follows ``version``."""
    v2_result, v3_result = (selected, other) if version == "v2" else (other, selected)
    payload = v3_result.debug_payload or {}
    v3_ids = [int(item["photo_id"]) for item in v3_result.items]
    v2_ids = [int(item["photo_id"]) for item in v2_result.items]
    return {
        "selected": version,
        "query": query,
        "overlap_at_10": len(set(v2_ids[:10]) & set(v3_ids[:10])),
        "v2": {
            "total": v2_result.total,
            "top_ids": v2_ids[:10],
            "top_scores": [item.get("score") for item in v2_result.items[:10]],
        },
        "v3": {
            "total": v3_result.total,
            "matched_count": v3_result.extra.get("matched_count"),
            "partial_match_count": v3_result.extra.get("partial_match_count"),
            "search_status": v3_result.extra.get("search_status"),
            "latency_ms": payload.get("latency_ms") or {},
            "top_ids": v3_ids[:10],
        },
    }


def _run_v3(
    db: Session,
    query: str,
    effective: EffectiveSearchSettings,
    common: Dict[str, Any],
    *,
    debug: bool,
    self_person_resolver: Optional[Callable[[int], Optional[int]]],
) -> EngineSearchResult:
    from ...database import SessionLocal
    from ..project_embedding_settings_service import resolve_embedding_settings_strict

    runtime = get_v3_runtime()
    settings, notes = v3_settings_of(effective)
    runtime["embedding_cache"].set_ttl(settings.embedding_cache_ttl_seconds)
    session_factory = runtime.get("session_factory")
    if session_factory is None:
        from ...database import SessionLocal

        session_factory = SessionLocal
    try:
        embed_cfg = resolve_embedding_settings_strict(db, int(common["project_id"]))
    except Exception:  # noqa: BLE001 - unconfigured embedding is reported by the engine
        embed_cfg = None

    # "Me" differs per user: resolve it once and key the cached result by it.
    self_person_id: Optional[int] = None
    if self_person_resolver is not None:
        try:
            self_person_id = self_person_resolver(int(common["project_id"]))
        except Exception:  # noqa: BLE001 - an unresolved self is reported by grounding
            self_person_id = None
    resolved_self = (lambda _project_id: self_person_id) if self_person_resolver is not None else None

    epoch = get_project_search_cache_epoch(db, int(common["project_id"]))
    cache_key = (
        "v3",
        int(common["project_id"]),
        epoch,
        self_person_id,
        query,
        int(common["page"]),
        int(common["page_size"]),
        common["folder_id"],
        common["folder_scope"],
        settings.fingerprint(),
        limits.SCHEMA_VERSION,
        PROMPT_VERSION,
        effective.query_planner_endpoint_url,
        effective.query_planner_model_name,
        effective.query_planner_route_profile_id,
    )
    ttl = 0 if debug else int(settings.result_cache_ttl_seconds)
    cached = runtime["result_cache"].get(cache_key, ttl)
    if cached is not None:
        return cached

    preset = effective.query_planner_prompt_preset if effective.query_planner_prompt_preset in PRESETS else "full"
    shared = runtime["planner"]
    planner = shared if shared.preset == preset else V3QueryPlanner(preset=preset)
    planner_settings = planner_settings_of(effective)
    reranker = None
    if settings.reranker_mode == "llm_text_verifier":
        from .v3.planner_transport import call_planner_endpoint
        from .v3.reranking import LLMTextVerifier

        reranker = LLMTextVerifier(
            transport=call_planner_endpoint,
            planner_settings=planner_settings,
            allow_relation_match=settings.reranker_allow_relation_match,
        )
    engine = V3SearchEngine(
        db,
        project_id=int(common["project_id"]),
        settings=settings,
        planner=planner,
        planner_settings=planner_settings,
        embed_cfg=embed_cfg,
        self_person_resolver=resolved_self,
        embed_fn=runtime["embedding_cache"],
        legacy_fallback=True,
        session_factory=session_factory,
        reranker=reranker,
    )
    page = max(1, int(common["page"] or 1))
    page_size = max(1, min(int(common["page_size"] or 50), 500))
    outcome = engine.search(
        query,
        folder_id=common["folder_id"],
        folder_scope=common["folder_scope"],
        page_window=((page - 1) * page_size, page_size),
    )
    paged = outcome.execution.stats.exact_total is not None
    debug_payload = None
    if debug:
        ordered_ids = [int(value) for value in outcome.matched_ids + outcome.partial_ids]
        page_ids = ordered_ids if paged else ordered_ids[(page - 1) * page_size : page * page_size]
        debug_payload = build_debug(
            outcome,
            trace_id=uuid.uuid4().hex[:12],
            include_evidence=should_include_search_debug_payload(),
            sample_photo_ids=page_ids,
        )
        if notes:
            debug_payload["settings_notes"] = list(notes)
    response = build_response(db, outcome, page=int(common["page"]), page_size=int(common["page_size"]), debug_payload=debug_payload)
    result = EngineSearchResult(
        total=int(response["total"]),
        items=list(response["items"]),
        debug_payload=debug_payload,
        search_version="v3",
        extra={
            key: response[key]
            for key in (
                "search_version",
                "search_status",
                "matched_count",
                "partial_match_count",
                "counts_exact",
                "partial_count_exact",
                "partial_results",
                "warnings",
                "interpretation",
            )
        },
    )
    if ttl > 0 and not outcome.degraded:
        runtime["result_cache"].put(cache_key, result, ttl)
    return result


__all__ = [
    "EngineSearchResult",
    "V3ResultCache",
    "get_v3_runtime",
    "reset_v3_runtime",
    "search_with_engine",
    "v3_cache_stats",
    "v3_settings_of",
]
