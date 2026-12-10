"""Deterministic V2 → V3 upgrade: derive a condition tree from a V2 plan.

Until the LLM prompt itself emits V3, every V2 contract is upgraded locally
so the evidence engine always receives conditions. The mapping is lossless
enough for P0: every semantic concept, visual facet and lexical tier becomes
one condition, and required conditions are AND-ed.
"""
from __future__ import annotations

from typing import Any, List, Optional

from .plan_v3 import (
    EntityCondition,
    LogicNode,
    MetadataCondition,
    QueryPlanV3,
    RelationCondition,
    SemanticCondition,
    TextCondition,
)

_VISUAL_FACET_MAP = {
    "objects": "object",
    "scenes": "scene",
    "activities": "activity",
    "attributes": "attribute",
}


def _condition_id(kind: str, n: int) -> str:
    return f"c{kind[0]}{n}"


def upgrade_plan_to_v3(query: str, search_plan: Any) -> QueryPlanV3:
    """Build a QueryPlanV3 from a legacy SearchQueryPlan (V2 fields or rules)."""
    conditions: List[Any] = []
    required_refs: List[str] = []
    preferred_refs: List[str] = []

    def semantic_payload() -> Any:
        # V2 LLM path stores typed plans on the dataclass fields below.
        semantic_plan = getattr(search_plan, "semantic_plan", None) or {}
        visual_plan = getattr(search_plan, "visual_plan", None) or {}
        lexical_plan = getattr(search_plan, "lexical_plan", None) or {}
        return semantic_plan, visual_plan, lexical_plan

    semantic_plan, visual_plan, lexical_plan = semantic_payload()

    # 1. semantic concepts
    n = 0
    for concept in (semantic_plan.get("concepts") or [])[:12]:
        n += 1
        cid = _condition_id("sem", n)
        conditions.append(SemanticCondition(
            id=cid, kind="semantic", facet="general", concept=str(concept),
            retrieval_queries=[str(concept), str(query)],
        ))
        required_refs.append(cid)
    for concept in (semantic_plan.get("queries") or [])[:4]:
        n += 1
        cid = _condition_id("sem", n)
        conditions.append(SemanticCondition(
            id=cid, kind="semantic", facet="general", concept=str(concept)[:256],
            retrieval_queries=[str(concept), str(query)], required=False,
        ))
        preferred_refs.append(cid)

    # 2. visual facets
    for field_name, facet in _VISUAL_FACET_MAP.items():
        for value in (visual_plan.get(field_name) or [])[:8]:
            n += 1
            cid = _condition_id("sem", n)
            conditions.append(SemanticCondition(
                id=cid, kind="semantic", facet=facet, concept=str(value),
                retrieval_queries=[str(value), str(query)],
            ))
            required_refs.append(cid)

    # 3. lexical: required terms are text conditions
    n = 0
    for term in (lexical_plan.get("required") or [])[:8]:
        n += 1
        cid = _condition_id("txt", n)
        conditions.append(TextCondition(
            id=cid, kind="text", target="any", text=str(term),
        ))
        required_refs.append(cid)
    for term in (lexical_plan.get("preferred") or [])[:8]:
        n += 1
        cid = _condition_id("txt", n)
        conditions.append(TextCondition(
            id=cid, kind="text", target="any", text=str(term), required=False,
        ))
        preferred_refs.append(cid)

    # 4. entities: unresolved V2 entities become entity conditions
    unresolved = getattr(search_plan, "unresolved_entities", None) or {}
    n = 0
    for person in (unresolved.get("people") or [])[:8]:
        n += 1
        cid = _condition_id("ent", n)
        conditions.append(EntityCondition(
            id=cid, kind="entity", entity_type="person", reference=str(person),
        ))
        required_refs.append(cid)
    for location in (unresolved.get("locations") or [])[:8]:
        n += 1
        cid = _condition_id("ent", n)
        conditions.append(EntityCondition(
            id=cid, kind="entity", entity_type="location", reference=str(location),
        ))
        required_refs.append(cid)

    # 5. metadata: filter clauses
    n = 0
    for clause in (getattr(search_plan, "filter_clauses", None) or [])[:12]:
        if not isinstance(clause, dict):
            continue
        field = str(clause.get("field") or "").strip()
        operator = str(clause.get("operator") or "").strip()
        if not field or not operator:
            continue
        n += 1
        cid = _condition_id("meta", n)
        conditions.append(MetadataCondition(
            id=cid, kind="metadata", field=field,
            operator=operator,  # type: ignore[arg-type]
            value=clause.get("value"),
        ))
        # metadata is enforced by the metadata stage; keep it out of the
        # semantic required tree so it cannot force "unknown" semantics.
        preferred_refs.append(cid)

    required: Optional[LogicNode] = None
    if len(required_refs) == 1:
        required = LogicNode(ref=required_refs[0])
    elif len(required_refs) >= 2:
        required = LogicNode(and_=[LogicNode(ref=r) for r in required_refs])

    preferred: Optional[LogicNode] = None
    if len(preferred_refs) == 1:
        preferred = LogicNode(ref=preferred_refs[0])
    elif len(preferred_refs) >= 2:
        preferred = LogicNode(or_=[LogicNode(ref=r) for r in preferred_refs])

    return QueryPlanV3(
        conditions=conditions,
        required=required,
        preferred=preferred,
        confidence=float(getattr(search_plan, "confidence", 0.8) or 0.8),
        debug_note="upgraded from V2/rule plan (deterministic upgrade_v3)",
    )
