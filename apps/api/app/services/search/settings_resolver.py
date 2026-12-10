"""SearchSettingsResolver — merges project_search_settings / config into EffectiveSearchSettings.

Priority:
  1. project_search_settings row (highest)
  2. project_embedding_settings.search_*_vector_weight columns
  3. config.py search_* defaults (lowest)
"""
from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any, Optional

from sqlalchemy.orm import Session

from ...config import settings as global_settings
from ...models.ai import ProjectAISettings, ProjectEmbeddingSettings, ProjectQueryPlannerSettings
from ...models.user import AIServiceProfile
from ...models.project_search_settings import ProjectSearchSettings
from ..project_query_planner_settings_service import (
    get_project_query_planner_settings,
    resolve_query_planner_settings,
)
from ..query_understanding_rule_packs import DEFAULT_BASE_PACK_ID, normalise_extension_pack_ids
from .types import (
    DEFAULT_SEARCH_RESULT_CACHE_TTL_SECONDS,
    DEFAULT_KEYWORD_FIELD_WEIGHTS,
    DEFAULT_OCR_VECTOR_FIELD_WEIGHTS,
    DEFAULT_VECTOR_FIELD_WEIGHTS,
    EffectiveSearchSettings,
    SearchMode,
)

logger = logging.getLogger(__name__)


def _normalise_concept_taxonomy(raw: object) -> list[dict]:
    """Return a sanitized project concept taxonomy list.

    Each entry keeps only known keys and ensures list-valued properties.
    Unknown or malformed entries are ignored.
    """
    if not isinstance(raw, list):
        return []

    normalized: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        concept = str(item.get("concept") or "").strip()
        if not concept:
            continue
        normalized.append(
            {
                "concept": concept,
                "children": [
                    str(v).strip()
                    for v in (item.get("children") or [])
                    if str(v).strip()
                ],
                "child_negative_contexts": [
                    str(v).strip()
                    for v in (item.get("child_negative_contexts") or [])
                    if str(v).strip()
                ],
                "aliases": [
                    str(v).strip()
                    for v in (item.get("aliases") or [])
                    if str(v).strip()
                ],
                "positive_fields": [
                    str(v).strip()
                    for v in (item.get("positive_fields") or [])
                    if str(v).strip()
                ],
                "negative_terms": [
                    str(v).strip()
                    for v in (item.get("negative_terms") or [])
                    if str(v).strip()
                ],
                "recall_policy": str(item.get("recall_policy") or "").strip(),
                "evidence_policy": str(item.get("evidence_policy") or "").strip(),
            }
        )
    return normalized


class SearchSettingsResolver:
    """Resolve effective search settings for a project."""

    # ── Defaults ──────────────────────────────────────────────────────────────

    @staticmethod
    def defaults() -> EffectiveSearchSettings:
        """Build EffectiveSearchSettings from global config defaults only."""
        return EffectiveSearchSettings(
            default_mode="hybrid",
            keyword_top_k=global_settings.search_keyword_top_k,
            vector_top_k=global_settings.search_vector_top_k,
            rrf_k=global_settings.search_rrf_k,
            keyword_weight=global_settings.search_keyword_weight,
            vector_weight=global_settings.search_vector_weight,
            vector_min_score=global_settings.search_vector_min_score,
            keyword_field_weights=dict(DEFAULT_KEYWORD_FIELD_WEIGHTS),
            vector_field_weights=dict(DEFAULT_VECTOR_FIELD_WEIGHTS),
            ocr_vector_field_weights=dict(DEFAULT_OCR_VECTOR_FIELD_WEIGHTS),
            enable_query_understanding=True,
            enable_structured_filters=True,
            enable_semantic_tag_boost=False,
            search_result_cache_ttl_seconds=DEFAULT_SEARCH_RESULT_CACHE_TTL_SECONDS,
            entity_object_vector_only_min_score=0.62,
            entity_object_tag_min_score=0.62,
            entity_object_caption_min_score=0.58,
            animal_search_min_display_evidence_level="B",
            concept_taxonomy=[],
            legacy_concept_recall_enabled=False,
            query_understanding_base_pack=DEFAULT_BASE_PACK_ID,
            query_understanding_extension_packs=[],
            query_planner_enabled=True,
            query_planner_provider="llama-server",
            query_planner_endpoint_url=global_settings.query_planner_base_url,
            query_planner_api_key="",
            query_planner_model_name=global_settings.query_planner_alias,
            query_planner_temperature=0.0,
            query_planner_top_p=0.8,
            query_planner_max_tokens=512,
            query_planner_timeout_seconds=20,
            query_planner_json_parse_strategy="strict_json_then_extract",
            query_planner_planner_version="llm_query_planner_v2",
            query_planner_prompt_template="",
            query_planner_system_prompt="",
            query_planner_fallback_mode="rule_fallback",
        )

    # ── Main resolver ─────────────────────────────────────────────────────────

    @staticmethod
    def resolve(db: Session, project_id: int) -> EffectiveSearchSettings:
        """Return the effective search settings for *project_id*."""

        # 1. project_search_settings (highest priority)
        row: Optional[ProjectSearchSettings] = (
            db.query(ProjectSearchSettings)
            .filter(ProjectSearchSettings.project_id == project_id)
            .first()
        )
        if row is not None:
            # Read optional search_quality_settings JSONB overrides
            _q: dict = row.search_quality_settings or {}
            query_planner_settings = resolve_query_planner_settings(
                db,
                project_id,
                search_quality_settings=_q,
            )
            return EffectiveSearchSettings(
                default_mode=_safe_mode(row.default_mode),
                keyword_top_k=row.keyword_top_k,
                vector_top_k=row.vector_top_k,
                rrf_k=row.rrf_k,
                keyword_weight=row.keyword_weight,
                vector_weight=row.vector_weight,
                vector_min_score=row.vector_min_score,
                keyword_field_weights=dict(
                    row.keyword_field_weights or DEFAULT_KEYWORD_FIELD_WEIGHTS
                ),
                vector_field_weights=_normalise_vector_weights(
                    row.vector_field_weights or DEFAULT_VECTOR_FIELD_WEIGHTS
                ),
                ocr_vector_field_weights=_normalise_vector_weights(
                    row.ocr_query_vector_field_weights or DEFAULT_OCR_VECTOR_FIELD_WEIGHTS
                ),
                enable_query_understanding=row.enable_query_understanding,
                enable_structured_filters=row.enable_structured_filters,
                enable_semantic_tag_boost=row.enable_semantic_tag_boost,
                search_result_cache_ttl_seconds=max(
                    0,
                    int(
                        row.search_result_cache_ttl_seconds
                        if row.search_result_cache_ttl_seconds is not None
                        else DEFAULT_SEARCH_RESULT_CACHE_TTL_SECONDS
                    ),
                ),
                # Evidence quality overrides from JSONB (fall back to dataclass defaults)
                vector_strict_score=float(_q.get("vector_strict_score", 0.42)),
                min_display_evidence_level=str(_q.get("min_display_evidence_level", "C")),
                enable_evidence_filter=bool(_q.get("enable_evidence_filter", True)),
                enable_negative_penalty=bool(_q.get("enable_negative_penalty", True)),
                evidence_weight=float(_q.get("evidence_weight", 0.02)),
                negative_term_penalty=float(_q.get("negative_term_penalty", 0.01)),
                require_core_facet_match=bool(_q.get("require_core_facet_match", False)),
                allow_vector_only_for_facet_query=bool(_q.get("allow_vector_only_for_facet_query", True)),
                entity_object_vector_only_min_score=float(
                    _q.get("entity_object_vector_only_min_score", 0.62)
                ),
                entity_object_tag_min_score=float(_q.get("entity_object_tag_min_score", 0.62)),
                entity_object_caption_min_score=float(
                    _q.get("entity_object_caption_min_score", 0.58)
                ),
                animal_search_min_display_evidence_level=str(
                    _q.get("animal_search_min_display_evidence_level", "B")
                ),
                concept_taxonomy=_normalise_concept_taxonomy(_q.get("concept_taxonomy")),
                legacy_concept_recall_enabled=bool(
                    _q.get("legacy_concept_recall_enabled", False)
                ),
                query_understanding_base_pack=str(
                    _q.get("query_understanding_base_pack") or DEFAULT_BASE_PACK_ID
                ).strip(),
                query_understanding_extension_packs=list(
                    normalise_extension_pack_ids(
                        _q.get("query_understanding_extension_packs")
                    )
                ),
                query_planner_enabled=bool(query_planner_settings["enabled"]),
                query_planner_provider=str(query_planner_settings["provider"]),
                query_planner_endpoint_url=str(query_planner_settings["endpoint_url"]),
                query_planner_api_key=str(query_planner_settings["api_key"]),
                query_planner_model_name=str(query_planner_settings["model_name"]),
                query_planner_temperature=float(query_planner_settings["temperature"]),
                query_planner_top_p=float(query_planner_settings["top_p"]),
                query_planner_max_tokens=int(query_planner_settings["max_tokens"]),
                query_planner_timeout_seconds=int(query_planner_settings["timeout_seconds"]),
                query_planner_json_parse_strategy=str(query_planner_settings["json_parse_strategy"]),
                query_planner_planner_version=str(query_planner_settings["planner_version"]),
                query_planner_prompt_template=str(query_planner_settings["prompt_template"]),
                query_planner_system_prompt=str(query_planner_settings["system_prompt"]),
                query_planner_fallback_mode=str(query_planner_settings["fallback_mode"]),
                query_planner_prompt_preset=str(query_planner_settings["prompt_preset"]),
                query_planner_route_profile_id=query_planner_settings["route_profile_id"],
                query_planner_route_profile_name=str(query_planner_settings["route_profile_name"]),
                query_planner_route_source=str(query_planner_settings["route_source"]),
                search_engine_version=str(_q.get("search_engine_version") or "v2"),
                search_v3_settings=dict(_q.get("search_v3") or {}),
            )

        # 2. project_embedding_settings (partial fallback — vector weights only)
        embed_row: Optional[ProjectEmbeddingSettings] = (
            db.query(ProjectEmbeddingSettings)
            .filter(ProjectEmbeddingSettings.project_id == project_id)
            .first()
        )
        if embed_row is not None:
            vector_weights: dict[str, float] = _normalise_vector_weights({
                "content_embedding": embed_row.search_content_vector_weight,
                "tag_embedding": embed_row.search_tag_vector_weight,
                "caption_embedding": embed_row.search_caption_vector_weight,
                "ocr_embedding": embed_row.search_ocr_vector_weight,
            })
        else:
            vector_weights = _normalise_vector_weights({
                "content_embedding": global_settings.search_content_vector_weight,
                "tag_embedding": global_settings.search_tag_vector_weight,
                "caption_embedding": global_settings.search_caption_vector_weight,
                "ocr_embedding": global_settings.search_ocr_vector_weight,
            })

        # 3. Global config for everything else
        query_planner_settings = resolve_query_planner_settings(
            db,
            project_id,
            search_quality_settings=None,
        )

        return EffectiveSearchSettings(
            default_mode="hybrid",
            keyword_top_k=global_settings.search_keyword_top_k,
            vector_top_k=global_settings.search_vector_top_k,
            rrf_k=global_settings.search_rrf_k,
            keyword_weight=global_settings.search_keyword_weight,
            vector_weight=global_settings.search_vector_weight,
            vector_min_score=global_settings.search_vector_min_score,
            keyword_field_weights=dict(DEFAULT_KEYWORD_FIELD_WEIGHTS),
            vector_field_weights=vector_weights,
            ocr_vector_field_weights=dict(DEFAULT_OCR_VECTOR_FIELD_WEIGHTS),
            enable_query_understanding=True,
            enable_structured_filters=True,
            enable_semantic_tag_boost=False,
            search_result_cache_ttl_seconds=DEFAULT_SEARCH_RESULT_CACHE_TTL_SECONDS,
            concept_taxonomy=[],
            legacy_concept_recall_enabled=False,
            query_understanding_base_pack=DEFAULT_BASE_PACK_ID,
            query_understanding_extension_packs=[],
            query_planner_enabled=bool(query_planner_settings["enabled"]),
            query_planner_provider=str(query_planner_settings["provider"]),
            query_planner_endpoint_url=str(query_planner_settings["endpoint_url"]),
            query_planner_api_key=str(query_planner_settings["api_key"]),
            query_planner_model_name=str(query_planner_settings["model_name"]),
            query_planner_temperature=float(query_planner_settings["temperature"]),
            query_planner_top_p=float(query_planner_settings["top_p"]),
            query_planner_max_tokens=int(query_planner_settings["max_tokens"]),
            query_planner_timeout_seconds=int(query_planner_settings["timeout_seconds"]),
            query_planner_json_parse_strategy=str(query_planner_settings["json_parse_strategy"]),
            query_planner_planner_version=str(query_planner_settings["planner_version"]),
            query_planner_prompt_template=str(query_planner_settings["prompt_template"]),
            query_planner_system_prompt=str(query_planner_settings["system_prompt"]),
            query_planner_fallback_mode=str(query_planner_settings["fallback_mode"]),
            query_planner_prompt_preset=str(query_planner_settings["prompt_preset"]),
            query_planner_route_profile_id=query_planner_settings["route_profile_id"],
            query_planner_route_profile_name=str(query_planner_settings["route_profile_name"]),
            query_planner_route_source=str(query_planner_settings["route_source"]),
        )

    @staticmethod
    def resolve_effective_with_sources(db: Session, project_id: int) -> dict[str, Any]:
        """Return effective search settings annotated with their winning source."""

        effective = SearchSettingsResolver.resolve(db, project_id)
        values = asdict(effective)

        row: Optional[ProjectSearchSettings] = (
            db.query(ProjectSearchSettings)
            .filter(ProjectSearchSettings.project_id == project_id)
            .first()
        )
        embed_row: Optional[ProjectEmbeddingSettings] = (
            db.query(ProjectEmbeddingSettings)
            .filter(ProjectEmbeddingSettings.project_id == project_id)
            .first()
        )
        planner_row: Optional[ProjectQueryPlannerSettings] = (
            get_project_query_planner_settings(
                db,
                project_id,
            )
        )

        sources = _effective_search_sources(
            row=row,
            embed_row=embed_row,
            planner_row=planner_row,
        )
        _apply_planner_route_sources(sources, effective)

        return {
            "search": {
                key: {
                    "value": value,
                    "source": sources.get(key, "global_config"),
                }
                for key, value in values.items()
            },
            "ai": _effective_ai_sources(db, project_id, planner_effective=effective),
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe_mode(mode: Optional[str]) -> SearchMode:
    if mode in ("keyword", "vector", "hybrid"):
        return mode  # type: ignore[return-value]
    return "hybrid"


def _normalise_vector_weights(weights: dict) -> dict[str, float]:
    """Clamp negatives to 0 and normalise so the total sums to 1.0."""
    cleaned = {k: max(0.0, float(v or 0.0)) for k, v in weights.items()}
    total = sum(cleaned.values())
    if total <= 0:
        return dict(DEFAULT_VECTOR_FIELD_WEIGHTS)
    return {k: v / total for k, v in cleaned.items()}


def _effective_search_sources(
    *,
    row: Optional[ProjectSearchSettings],
    embed_row: Optional[ProjectEmbeddingSettings],
    planner_row: Optional[ProjectQueryPlannerSettings],
) -> dict[str, str]:
    sources: dict[str, str] = {}

    search_row_fields = {
        "default_mode",
        "keyword_top_k",
        "vector_top_k",
        "rrf_k",
        "keyword_weight",
        "vector_weight",
        "vector_min_score",
        "enable_query_understanding",
        "enable_structured_filters",
        "enable_semantic_tag_boost",
        "search_result_cache_ttl_seconds",
    }
    json_weight_fields = {
        "keyword_field_weights": "keyword_field_weights",
        "vector_field_weights": "vector_field_weights",
        "ocr_vector_field_weights": "ocr_query_vector_field_weights",
    }
    quality_fields = {
        "vector_strict_score",
        "min_display_evidence_level",
        "enable_evidence_filter",
        "enable_negative_penalty",
        "evidence_weight",
        "negative_term_penalty",
        "require_core_facet_match",
        "allow_vector_only_for_facet_query",
        "entity_object_vector_only_min_score",
        "entity_object_tag_min_score",
        "entity_object_caption_min_score",
        "animal_search_min_display_evidence_level",
        "concept_taxonomy",
        "legacy_concept_recall_enabled",
        "query_understanding_base_pack",
        "query_understanding_extension_packs",
    }
    query_planner_fields = {
        "query_planner_enabled": "query_planner_enabled",
        "query_planner_provider": "query_planner_provider",
        "query_planner_endpoint_url": "query_planner_endpoint_url",
        "query_planner_api_key": "query_planner_api_key",
        "query_planner_model_name": "query_planner_model_name",
        "query_planner_temperature": "query_planner_temperature",
        "query_planner_top_p": "query_planner_top_p",
        "query_planner_max_tokens": "query_planner_max_tokens",
        "query_planner_timeout_seconds": "query_planner_timeout_seconds",
        "query_planner_json_parse_strategy": "query_planner_json_parse_strategy",
        "query_planner_planner_version": "query_planner_planner_version",
        "query_planner_prompt_template": "query_planner_prompt_template",
        "query_planner_system_prompt": "query_planner_system_prompt",
        "query_planner_fallback_mode": "query_planner_fallback_mode",
        "query_planner_prompt_preset": "query_planner_prompt_preset",
        "query_planner_route_profile_id": "query_planner_route_profile_id",
        "query_planner_route_profile_name": "query_planner_route_profile_name",
        "query_planner_route_source": "query_planner_route_source",
    }

    if row is not None:
        sources.update({field: "project_search_settings" for field in search_row_fields})
        for effective_field, row_field in json_weight_fields.items():
            sources[effective_field] = (
                "project_search_settings"
                if getattr(row, row_field, None)
                else "global_config"
            )

        quality = row.search_quality_settings or {}
        for field in quality_fields:
            sources[field] = (
                "project_search_settings.search_quality_settings"
                if field in quality
                else "global_config"
            )

        if planner_row is None:
            for effective_field, legacy_key in query_planner_fields.items():
                sources[effective_field] = (
                    "project_search_settings.search_quality_settings"
                    if legacy_key in quality
                    else "global_config"
                )
    else:
        vector_source = (
            "project_embedding_settings" if embed_row is not None else "global_config"
        )
        sources["vector_field_weights"] = vector_source

    if planner_row is not None:
        sources.update(
            {
                field: "project_query_planner_settings"
                for field in query_planner_fields
            }
        )
    elif row is None:
        sources.update({field: "global_config" for field in query_planner_fields})

    return sources


ROUTE_SOURCE_LABELS = {
    "project_profile": "ai_service_profiles",
    "system_route": "system_planner_route",
}

_PLANNER_ROUTE_FIELDS = (
    "query_planner_provider",
    "query_planner_endpoint_url",
    "query_planner_api_key",
    "query_planner_model_name",
    "query_planner_prompt_preset",
    "query_planner_route_profile_id",
    "query_planner_route_profile_name",
    "query_planner_route_source",
)


def _apply_planner_route_sources(sources: dict[str, str], effective: EffectiveSearchSettings) -> None:
    """Name the planner route behind the connection fields when one is in effect."""
    source = ROUTE_SOURCE_LABELS.get(effective.query_planner_route_source)
    if source:
        sources.update({field: source for field in _PLANNER_ROUTE_FIELDS})


def _setting(value: Any, source: str) -> dict[str, Any]:
    return {"value": value, "source": source}


def _profile_for(
    db: Session,
    *,
    profile_id: int | None,
    capability: str,
) -> AIServiceProfile | None:
    if profile_id is None:
        return None
    return (
        db.query(AIServiceProfile)
        .filter(
            AIServiceProfile.id == profile_id,
            AIServiceProfile.capability == capability,
            AIServiceProfile.enabled.is_(True),
        )
        .first()
    )


def _effective_ai_sources(
    db: Session,
    project_id: int,
    *,
    planner_effective: EffectiveSearchSettings,
) -> dict[str, dict[str, dict[str, Any]]]:
    vision_row = (
        db.query(ProjectAISettings)
        .filter(ProjectAISettings.project_id == project_id)
        .first()
    )
    embedding_row = (
        db.query(ProjectEmbeddingSettings)
        .filter(ProjectEmbeddingSettings.project_id == project_id)
        .first()
    )

    vision_profile = _profile_for(
        db,
        profile_id=vision_row.ai_service_profile_id if vision_row else None,
        capability="vision",
    )
    embedding_profile = _profile_for(
        db,
        profile_id=embedding_row.ai_service_profile_id if embedding_row else None,
        capability="embedding",
    )

    planner_source = ROUTE_SOURCE_LABELS.get(
        planner_effective.query_planner_route_source,
        "project_query_planner_settings",
    )

    return {
        "vision": {
            "profile_id": _setting(
                vision_row.ai_service_profile_id if vision_row else None,
                "project_ai_settings",
            ),
            "profile_name": _setting(
                vision_profile.name if vision_profile else "",
                "ai_service_profiles" if vision_profile else "project_ai_settings",
            ),
            "provider": _setting(
                vision_profile.provider if vision_profile else (vision_row.provider if vision_row else ""),
                "ai_service_profiles" if vision_profile else "project_ai_settings",
            ),
            "endpoint_url": _setting(
                vision_profile.endpoint_url if vision_profile else (vision_row.endpoint_url if vision_row else ""),
                "ai_service_profiles" if vision_profile else "project_ai_settings",
            ),
            "model_name": _setting(
                vision_profile.model_name if vision_profile else (vision_row.model_name if vision_row else ""),
                "ai_service_profiles" if vision_profile else "project_ai_settings",
            ),
            "temperature": _setting(
                vision_row.temperature if vision_row else global_settings.ai_vision_temperature,
                "project_ai_settings" if vision_row else "global_config",
            ),
            "max_tokens": _setting(
                vision_row.max_tokens if vision_row else global_settings.ai_vision_max_tokens,
                "project_ai_settings" if vision_row else "global_config",
            ),
        },
        "embedding": {
            "profile_id": _setting(
                embedding_row.ai_service_profile_id if embedding_row else None,
                "project_embedding_settings",
            ),
            "profile_name": _setting(
                embedding_profile.name if embedding_profile else "",
                "ai_service_profiles" if embedding_profile else "project_embedding_settings",
            ),
            "provider": _setting(
                embedding_profile.provider if embedding_profile else (embedding_row.provider if embedding_row else "openai-compatible"),
                "ai_service_profiles" if embedding_profile else "project_embedding_settings",
            ),
            "endpoint_url": _setting(
                embedding_profile.endpoint_url if embedding_profile else (
                    embedding_row.endpoint_url if embedding_row else (global_settings.embedding_base_url or global_settings.openai_base_url)
                ),
                "ai_service_profiles" if embedding_profile else (
                    "project_embedding_settings" if embedding_row else "global_config"
                ),
            ),
            "model_name": _setting(
                embedding_profile.model_name if embedding_profile else (
                    embedding_row.model_name if embedding_row else (global_settings.embedding_model or global_settings.openai_model)
                ),
                "ai_service_profiles" if embedding_profile else (
                    "project_embedding_settings" if embedding_row else "global_config"
                ),
            ),
            "embedding_dimension": _setting(
                embedding_row.embedding_dimension if embedding_row else global_settings.embedding_dimension,
                "project_embedding_settings" if embedding_row else "global_config",
            ),
        },
        "query_planner": {
            "profile_id": _setting(
                planner_effective.query_planner_route_profile_id,
                planner_source,
            ),
            "profile_name": _setting(
                planner_effective.query_planner_route_profile_name,
                planner_source,
            ),
            "provider": _setting(planner_effective.query_planner_provider, planner_source),
            "endpoint_url": _setting(
                planner_effective.query_planner_endpoint_url,
                planner_source,
            ),
            "model_name": _setting(planner_effective.query_planner_model_name, planner_source),
            "prompt_preset": _setting(
                planner_effective.query_planner_prompt_preset,
                planner_source,
            ),
            "route_source": _setting(
                planner_effective.query_planner_route_source,
                planner_source,
            ),
            "enabled": _setting(
                planner_effective.query_planner_enabled,
                "project_query_planner_settings",
            ),
        },
    }
