"""Fallback helpers for query planner failures."""
from __future__ import annotations

from typing import Callable, Optional

from ...query_understanding_service import SearchQueryPlan


def build_fallback_plan(
    *,
    query: str,
    project_id: Optional[int],
    understander: Callable,
    concept_taxonomy: list[dict],
    rule_base_pack_id: str,
    rule_extension_pack_ids: list[str],
    planner_debug: dict,
) -> SearchQueryPlan:
    plan = understander(
        query,
        project_id=project_id,
        concept_taxonomy=concept_taxonomy,
        rule_base_pack_id=rule_base_pack_id,
        rule_extension_pack_ids=rule_extension_pack_ids,
    )
    plan.planner_debug = dict(planner_debug)
    if plan.demoted_place_terms:
        plan.planner_debug["demoted_place_terms"] = list(plan.demoted_place_terms)
    return plan


def build_fallback_plan_v2(
    *,
    query: str,
    project_id: Optional[int],
    understander: Callable,
    rule_base_pack_id: str,
    rule_extension_pack_ids: list[str],
    planner_debug: dict,
) -> SearchQueryPlan:
    """Build a V2 fallback using only deterministic factual parse results."""
    deterministic = understander(
        query,
        project_id=project_id,
        concept_taxonomy=[],
        rule_base_pack_id=rule_base_pack_id,
        rule_extension_pack_ids=rule_extension_pack_ids,
    )
    metadata_filters = dict(deterministic.metadata_filters or {})
    # The legacy normalized_query may already contain taxonomy/synonym
    # expansion. V2 fallback deliberately keeps only raw normalization.
    normalized_query = str(query or "").strip()
    filter_clauses = list(deterministic.filter_clauses or [])
    sort_specs = list(deterministic.sort or [])
    has_dynamic_controls = bool(filter_clauses or sort_specs)
    # Factual tokens ("2017年", "iPhone") are already applied as hard filters;
    # repeating them in the semantic text only dilutes keyword and vector recall.
    fact_free_residual = str(getattr(deterministic, "semantic_residual", "") or "").strip()
    semantic_residual = (
        deterministic.semantic_query_text
        if has_dynamic_controls
        else (fact_free_residual or normalized_query)
    )
    metadata_only = bool(
        metadata_filters.get("metadata_only")
        or (has_dynamic_controls and not semantic_residual)
    )
    metadata_filters["metadata_only"] = metadata_only
    semantic_query_text = (
        ""
        if metadata_only
        else semantic_residual
    )
    preferred_terms = (
        list(deterministic.exact_terms or [])
        if has_dynamic_controls
        else ([semantic_residual] if semantic_residual else [])
    )
    debug = dict(planner_debug)
    debug.update(
        {
            "planner_contract_version": "2",
            "semantic_source": (
                "metadata_only" if metadata_only else "raw_query_fallback"
            ),
            "semantic_queries": (
                [] if metadata_only or not semantic_query_text else [semantic_query_text]
            ),
        }
    )
    if getattr(deterministic, "demoted_place_terms", None):
        debug["demoted_place_terms"] = list(deterministic.demoted_place_terms)

    return SearchQueryPlan(
        original_query=query,
        normalized_query=normalized_query,
        semantic_query_text=semantic_query_text,
        exact_terms=[],
        expanded_terms=preferred_terms,
        broad_terms=[],
        support_terms=[],
        negative_terms=[],
        intent="semantic_photo_search",
        search_mode="hybrid",
        filter_clauses=filter_clauses,
        sort=sort_specs,
        query_constraints={
            "requires_visual_evidence": not metadata_only,
            "allow_weak_only_match": False,
            "allow_vector_only_match": not metadata_only,
            "min_evidence_level": "C",
            "query_core_facets": [],
            "requires_metadata_evidence": bool(metadata_filters),
        },
        metadata_filters=metadata_filters,
        planner_debug=debug,
        planner_contract_version="2",
        lexical_plan={
            "required": [],
            "preferred": preferred_terms,
            "excluded": [],
        },
        semantic_plan={
            "concepts": [],
            "queries": ([] if metadata_only else preferred_terms),
        },
        visual_plan={
            "objects": [],
            "scenes": [],
            "activities": [],
            "attributes": [],
        },
        semantic_residual="" if metadata_only else fact_free_residual,
        demoted_place_terms=list(getattr(deterministic, "demoted_place_terms", []) or []),
    )
