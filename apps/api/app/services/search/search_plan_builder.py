"""Build search execution plans from query understanding and runtime inputs."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from ...models.photo import Photo
from ..query_understanding_service import understand_query
from .metadata_recall import MetadataRecallService, location_fields_contain
from .people_query_resolver import PeopleQueryResolution, resolve_people_query
from .query_understanding import resolve_search_query_plan
from .settings_resolver import SearchSettingsResolver
from .types import EffectiveSearchSettings, SearchMode

_METADATA_ONLY_BLOCKED_INTENTS: frozenset[str] = frozenset({
    "animal_search",
    "people_search",
    "group_photo_search",
    "food_search",
    "weather_search",
    "activity_search",
})

logger = logging.getLogger(__name__)

_TEMPORAL_METADATA_KEYS: tuple[str, ...] = (
    "year",
    "month",
    "months",
    "season",
    "date_from",
    "date_to",
)


def _is_dynamic_location_candidate(query: str) -> bool:
    value = str(query or "").strip()
    if not value:
        return False
    if any(ch.isdigit() for ch in value):
        return False
    if any(ch in value for ch in (" ", "\n", "\t")):
        return False
    return 2 <= len(value) <= 12


def _resolve_dynamic_location_terms(
    db: Session,
    *,
    project_id: Optional[int],
    query: str,
) -> list[str]:
    if project_id is None or not _is_dynamic_location_candidate(query):
        return []

    place = query.strip()
    hit = (
        db.query(Photo.id)
        .filter(
            Photo.project_id == project_id,
            Photo.deleted_at.is_(None),
            location_fields_contain(place),
        )
        .first()
    )
    return [place] if hit is not None else []


def _place_term_has_evidence(db: Session, *, project_id: int, term: str) -> bool:
    """Return True when a non-deleted project photo has *term* in its location fields."""
    return MetadataRecallService(db, project_id).place_term_exists(term)


def _with_place_term_evidence_gate(understander, *, db, project_id, evidence_resolver):
    """Let the rule parser drop place terms the library has no location evidence for."""
    cache: dict[str, bool] = {}

    def has_evidence(term: str) -> bool:
        if term not in cache:
            try:
                cache[term] = bool(evidence_resolver(db, project_id=project_id, term=term))
            except Exception:  # evidence lookup must never break query planning
                logger.warning("place term evidence lookup failed term=%r", term, exc_info=True)
                cache[term] = True
        return cache[term]

    def gated_understander(query, **kwargs):
        return understander(query, place_term_has_evidence=has_evidence, **kwargs)

    return gated_understander


def _unverified_llm_locations(search_query_plan: object) -> list[str]:
    """Location names the mapper did not accept as facts (see ``_split_llm_locations``)."""
    debug = getattr(search_query_plan, "planner_debug", None) or {}
    return [
        str(term or "").strip()
        for term in (debug.get("unverified_locations") or [])
        if str(term or "").strip()
    ]


def _should_force_location_metadata_filters(search_query_plan: object, metadata_filters: dict) -> bool:
    place_terms = metadata_filters.get("place_terms") or []
    if not place_terms:
        return False
    intent = str(getattr(search_query_plan, "intent", "") or "")
    return bool(metadata_filters.get("metadata_only")) or intent == "metadata_location_search"


def _collect_unresolved_locations(search_query_plan: object) -> list[str]:
    """Location names the planner could not resolve into structured filters."""
    unresolved = getattr(search_query_plan, "unresolved_entities", None) or {}
    locations = [
        str(term or "").strip()
        for term in (unresolved.get("locations") or [])
        if str(term or "").strip()
    ]
    if locations:
        return locations
    debug = getattr(search_query_plan, "planner_debug", None) or {}
    debug_unresolved = debug.get("unresolved") or {}
    return [
        str(term or "").strip()
        for term in (debug_unresolved.get("locations") or [])
        if str(term or "").strip()
    ]


def _strip_resolved_location_terms(search_query_plan, terms: list[str]) -> None:
    """Remove DB-resolved location words from every semantic layer of the plan.

    A resolved location becomes a factual constraint; keeping it in the
    lexical/semantic/vector layers would search for the place name as visual
    content instead of constraining by it.
    """
    lowered = {str(term).strip().lower() for term in terms}

    def keep(values) -> list:
        return [
            value
            for value in (values or [])
            if str(value or "").strip().lower() not in lowered
        ]

    search_query_plan.exact_terms = keep(search_query_plan.exact_terms)
    search_query_plan.expanded_terms = keep(search_query_plan.expanded_terms)
    search_query_plan.support_terms = keep(search_query_plan.support_terms)
    search_query_plan.broad_terms = keep(search_query_plan.broad_terms)
    search_query_plan.matched_keys = keep(search_query_plan.matched_keys)
    search_query_plan.semantic_tags = keep(
        getattr(search_query_plan, "semantic_tags", None) or []
    )
    search_query_plan.concept_terms = keep(
        getattr(search_query_plan, "concept_terms", None) or []
    )

    lexical_plan = dict(getattr(search_query_plan, "lexical_plan", None) or {})
    lexical_plan["required"] = keep(lexical_plan.get("required"))
    lexical_plan["preferred"] = keep(lexical_plan.get("preferred"))
    search_query_plan.lexical_plan = lexical_plan

    semantic_plan = dict(getattr(search_query_plan, "semantic_plan", None) or {})
    semantic_plan["queries"] = keep(semantic_plan.get("queries"))
    semantic_plan["concepts"] = keep(semantic_plan.get("concepts"))
    search_query_plan.semantic_plan = semantic_plan

    visual_plan = dict(getattr(search_query_plan, "visual_plan", None) or {})
    for key in ("objects", "scenes", "activities", "attributes"):
        visual_plan[key] = keep(visual_plan.get(key))
    search_query_plan.visual_plan = visual_plan

    residual_queries = [
        str(item).strip()
        for item in (semantic_plan.get("queries") or [])
        if str(item).strip()
    ]
    search_query_plan.semantic_query_text = " ".join(residual_queries)


def _plan_has_semantic_residual(search_query_plan) -> bool:
    semantic_plan = getattr(search_query_plan, "semantic_plan", None) or {}
    visual_plan = getattr(search_query_plan, "visual_plan", None) or {}
    return bool(
        search_query_plan.exact_terms
        or search_query_plan.expanded_terms
        or search_query_plan.support_terms
        or search_query_plan.broad_terms
        or (search_query_plan.semantic_query_text or "").strip()
        or semantic_plan.get("queries")
        or semantic_plan.get("concepts")
        or visual_plan.get("objects")
        or visual_plan.get("scenes")
        or visual_plan.get("activities")
        or visual_plan.get("attributes")
    )


@dataclass(frozen=True)
class SearchPlan:
    effective_settings: EffectiveSearchSettings
    query_plan: object
    search_query_plan: object
    people_resolution: PeopleQueryResolution
    people_query_plan: dict
    effective_mode: SearchMode
    metadata_filters: dict
    metadata_filter_active: bool
    metadata_only_requested: bool
    metadata_only_allowed: bool
    metadata_filter_skipped_reason: str


def build_search_plan(
    db: Session,
    *,
    query: str,
    mode: SearchMode,
    project_id: Optional[int],
    face_filter_active: bool,
    settings_resolver_cls=SearchSettingsResolver,
    query_plan_resolver=resolve_search_query_plan,
    understander=understand_query,
    people_query_resolver=resolve_people_query,
    people_resolution_cls=PeopleQueryResolution,
    dynamic_location_resolver=_resolve_dynamic_location_terms,
    place_term_evidence_resolver=_place_term_has_evidence,
) -> SearchPlan:
    """Build the search plan used by recall/fusion stages."""
    if project_id is not None:
        effective_settings = settings_resolver_cls.resolve(db, project_id)
    else:
        effective_settings = settings_resolver_cls.defaults()

    # Only the built-in rule parser knows about candidate place terms; custom
    # understanders keep full control of their own metadata filters.
    gate_understander = understander
    if project_id is not None and understander is understand_query:
        gate_understander = _with_place_term_evidence_gate(
            understander,
            db=db,
            project_id=project_id,
            evidence_resolver=place_term_evidence_resolver,
        )

    query_plan = query_plan_resolver(
        query,
        project_id=project_id,
        settings=effective_settings,
        understander=gate_understander,
    )

    if project_id is not None:
        people_resolution = people_query_resolver(
            db,
            project_id=project_id,
            query=query,
            query_plan=query_plan,
        )
    else:
        people_resolution = people_resolution_cls(
            query=query,
            residual_query=query,
            people_filter_mode="none",
            matched_people=[],
        )

    people_query_plan: dict = {
        "query": query,
        "residual_query": people_resolution.residual_query,
        "is_people_only": people_resolution.is_people_only,
        "matched_people": [
            {
                "person_id": p.person_id,
                "display_name": p.display_name,
                "normalized_name": p.normalized_name,
                "matched_term": p.matched_term,
            }
            for p in people_resolution.matched_people
        ],
    }

    search_query_plan = query_plan
    uses_v2_contract = (
        str(getattr(query_plan, "planner_contract_version", "1")) == "2"
    )
    if (
        not uses_v2_contract
        and people_resolution.has_people
        and people_resolution.residual_query.strip()
    ):
        search_query_plan = query_plan_resolver(
            people_resolution.residual_query,
            project_id=project_id,
            settings=effective_settings,
            understander=gate_understander,
        )
        people_query_plan["semantic_query"] = people_resolution.residual_query
        people_query_plan["semantic_query_plan"] = {
            "intent": search_query_plan.intent,
            "normalized_query": search_query_plan.normalized_query,
            "semantic_query_text": search_query_plan.semantic_query_text,
            "exact_terms": search_query_plan.exact_terms,
            "expanded_terms": search_query_plan.expanded_terms,
            "broad_terms": search_query_plan.broad_terms,
            "support_terms": search_query_plan.support_terms,
        }
    elif uses_v2_contract and people_resolution.residual_query.strip():
        people_query_plan["semantic_query"] = people_resolution.residual_query

    if mode == "auto":
        if search_query_plan.intent == "ocr_text_search":
            effective_mode: SearchMode = "keyword"
        else:
            effective_mode = effective_settings.default_mode
    else:
        effective_mode = mode  # type: ignore[assignment]

    dynamic_location_terms = []
    dynamic_location_source = ""
    if (
        getattr(search_query_plan, "intent", "") == "semantic_photo_search"
        and not (search_query_plan.metadata_filters or {}).get("place_terms")
    ):
        if bool((getattr(search_query_plan, "planner_debug", None) or {}).get("used_fallback")):
            dynamic_location_terms = dynamic_location_resolver(
                db,
                project_id=project_id,
                query=query,
            )
            dynamic_location_source = "rule_fallback"
        elif uses_v2_contract:
            # V2 planner left location names in unresolved: try to ground each
            # one against the library's reverse-geocoded location columns so a
            # place query (e.g. "台湾") becomes a structural location filter
            # instead of a low-precision semantic similarity search.
            unresolved_locations = _collect_unresolved_locations(search_query_plan)
            # Names only the model believes are places (see the planner output
            # mapper). The library's location data decides: used when it knows
            # them, ignored otherwise, so an unsupported guess neither empties
            # nor narrows the search.
            unverified_locations = _unverified_llm_locations(search_query_plan)
            if unresolved_locations or unverified_locations:
                for location_term in dict.fromkeys(
                    unresolved_locations + unverified_locations
                ):
                    if dynamic_location_resolver(
                        db,
                        project_id=project_id,
                        query=location_term,
                    ):
                        dynamic_location_terms.append(location_term)
                dynamic_location_source = "planner_unresolved_locations"
                if not dynamic_location_terms and unresolved_locations:
                    # Location intent without library evidence: pure-vector
                    # matches are location-blind noise (e.g. Japan photos for
                    # a Taiwan query), so require at least keyword evidence.
                    constraints = dict(search_query_plan.query_constraints or {})
                    constraints["min_evidence_level"] = "B"
                    constraints["allow_vector_only_match"] = False
                    search_query_plan.query_constraints = constraints

    if dynamic_location_terms:
        _strip_resolved_location_terms(search_query_plan, dynamic_location_terms)
        has_semantic_residual = _plan_has_semantic_residual(search_query_plan)
        metadata_filters_seed = dict(search_query_plan.metadata_filters or {})
        metadata_filters_seed["place_terms"] = list(
            dict.fromkeys(
                list(metadata_filters_seed.get("place_terms") or [])
                + dynamic_location_terms
            )
        )
        matched_terms = list(metadata_filters_seed.get("matched_metadata_terms") or [])
        metadata_filters_seed["matched_metadata_terms"] = list(
            dict.fromkeys(matched_terms + dynamic_location_terms)
        )
        if has_semantic_residual:
            # Compound query (e.g. "台湾 夜市"): constrain recall to the
            # location pool while keeping the semantic residual.
            metadata_filters_seed["metadata_only"] = False
            constraints = dict(search_query_plan.query_constraints or {})
            constraints["requires_metadata_evidence"] = True
            search_query_plan.query_constraints = constraints
        else:
            metadata_filters_seed["metadata_only"] = True
            search_query_plan.intent = "metadata_location_search"
            search_query_plan.semantic_query_text = ""
            search_query_plan.exact_terms = list(dynamic_location_terms)
            search_query_plan.expanded_terms = []
            search_query_plan.support_terms = []
            search_query_plan.broad_terms = []
            constraints = dict(search_query_plan.query_constraints or {})
            constraints["requires_visual_evidence"] = False
            constraints["allow_weak_only_match"] = False
            constraints["requires_metadata_evidence"] = True
            constraints["allow_vector_only_match"] = False
            constraints["min_metadata_match"] = "exact_or_contains"
            constraints["min_evidence_level"] = "A"
            search_query_plan.query_constraints = constraints
        search_query_plan.metadata_filters = metadata_filters_seed
        planner_debug = dict(getattr(search_query_plan, "planner_debug", None) or {})
        planner_debug["dynamic_location_resolution"] = {
            "source": dynamic_location_source,
            "terms": list(dynamic_location_terms),
        }
        search_query_plan.planner_debug = planner_debug

    metadata_filters = dict(search_query_plan.metadata_filters or {})
    force_temporal_metadata_filters = any(
        metadata_filters.get(key) not in (None, "", [], {})
        for key in _TEMPORAL_METADATA_KEYS
    )
    force_location_metadata_filters = (
        _should_force_location_metadata_filters(search_query_plan, metadata_filters)
        and search_query_plan.intent not in _METADATA_ONLY_BLOCKED_INTENTS
    )
    force_v2_metadata_filters = uses_v2_contract and bool(metadata_filters)

    if (
        (not effective_settings.enable_structured_filters)
        and (not force_temporal_metadata_filters)
        and (not force_location_metadata_filters)
        and (not force_v2_metadata_filters)
    ):
        metadata_filters = {}

    metadata_only_requested = bool(metadata_filters.get("metadata_only")) and not face_filter_active
    metadata_only_allowed = search_query_plan.intent not in _METADATA_ONLY_BLOCKED_INTENTS
    metadata_filter_skipped_reason = "not_skipped"
    if (
        not effective_settings.enable_structured_filters
        and not force_temporal_metadata_filters
        and not force_location_metadata_filters
        and not force_v2_metadata_filters
    ):
        metadata_filter_skipped_reason = "structured_filters_disabled"
    elif not effective_settings.enable_structured_filters and force_temporal_metadata_filters:
        metadata_filter_skipped_reason = "forced_temporal_metadata"
    elif not effective_settings.enable_structured_filters and force_location_metadata_filters:
        metadata_filter_skipped_reason = "forced_location_metadata"
    elif not effective_settings.enable_structured_filters and force_v2_metadata_filters:
        metadata_filter_skipped_reason = "forced_v2_metadata"
    elif search_query_plan.intent in _METADATA_ONLY_BLOCKED_INTENTS:
        metadata_filter_skipped_reason = "strong_semantic_intent"
    elif not metadata_filters:
        metadata_filter_skipped_reason = "no_metadata_filters"
    elif dynamic_location_terms:
        metadata_filter_skipped_reason = "dynamic_location_metadata"

    if metadata_only_requested and not metadata_only_allowed:
        metadata_filters = dict(metadata_filters)
        metadata_filters["metadata_only"] = False

    metadata_filter_active = bool(
        metadata_filters.get("year")
        or metadata_filters.get("month")
        or metadata_filters.get("months")
        or metadata_filters.get("date_from")
        or (metadata_filters.get("has_gps") is not None)
        or metadata_filters.get("camera_make")
        or metadata_filters.get("camera_model")
        or (metadata_filters.get("iso_min") is not None)
        or (metadata_filters.get("iso_max") is not None)
        or metadata_filters.get("place_terms")
    )

    return SearchPlan(
        effective_settings=effective_settings,
        query_plan=query_plan,
        search_query_plan=search_query_plan,
        people_resolution=people_resolution,
        people_query_plan=people_query_plan,
        effective_mode=effective_mode,
        metadata_filters=metadata_filters,
        metadata_filter_active=metadata_filter_active,
        metadata_only_requested=metadata_only_requested,
        metadata_only_allowed=metadata_only_allowed,
        metadata_filter_skipped_reason=metadata_filter_skipped_reason,
    )
