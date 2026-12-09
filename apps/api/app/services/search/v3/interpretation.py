"""Query interpretation: what the engine understood, in the plan's own terms.

The output is structural (ids, kinds, grounding statuses, reason codes).
Turning it into sentences is the UI's job; no natural-language vocabulary
lives here.
"""
from __future__ import annotations

from typing import Any, Dict, List

from .contracts import EntityCondition, MetadataCondition, QueryPlanV3, RelationCondition, SemanticCondition, TextCondition
from .evidence.boolean_logic import expression_text, leaf_outcomes
from .grounding.contracts import GroundedQueryPlan, GroundingStatus

BOUND_STATUSES = (GroundingStatus.RESOLVED, GroundingStatus.NOT_APPLICABLE)


def condition_text(condition: Any, grounding: Any) -> str:
    """The user-facing text of one condition, taken from the plan or binding."""
    if isinstance(condition, MetadataCondition):
        value = grounding.resolved_value if grounding is not None else None
        descriptor = getattr(value, "descriptor", None)
        if descriptor:
            return str(descriptor)
        raw = condition.value
        if isinstance(raw, dict):
            for key in ("year", "season", "month", "day", "days", "months"):
                if raw.get(key) is not None:
                    return str(raw[key])
            return condition.field
        return str(raw)
    if isinstance(condition, EntityCondition):
        return condition.reference
    if isinstance(condition, SemanticCondition):
        return condition.concept
    if isinstance(condition, TextCondition):
        return condition.text
    if isinstance(condition, RelationCondition):
        return condition.description or condition.predicate
    return condition.id


def build_interpretation(plan: QueryPlanV3, grounded: GroundedQueryPlan) -> Dict[str, Any]:
    leaves = leaf_outcomes(plan.expression, {}.get)
    polarity_of = {leaf.condition_id: leaf.polarity for leaf in leaves}
    required = set(plan.required_condition_ids())
    preferences = set(plan.preference_ids())
    conditions: List[Dict[str, Any]] = []
    unbound: List[Dict[str, Any]] = []
    for condition in plan.conditions:
        grounding = grounded.result_for(condition.id)
        status = grounding.status if grounding is not None else GroundingStatus.UNKNOWN
        entry: Dict[str, Any] = {
            "id": condition.id,
            "kind": getattr(condition, "kind", ""),
            "text": condition_text(condition, grounding),
            "source_text": getattr(condition, "source_text", "") or "",
            "grounding_status": status.value if hasattr(status, "value") else str(status),
        }
        if isinstance(condition, SemanticCondition):
            entry["facet"] = condition.facet
        if isinstance(condition, EntityCondition):
            entry["entity_type"] = condition.entity_type
        if isinstance(condition, RelationCondition):
            entry["predicate"] = condition.predicate
        if isinstance(condition, MetadataCondition):
            entry["field"] = condition.field
            entry["operator"] = condition.operator
        if condition.id in required:
            entry["requirement"] = "required" if polarity_of.get(condition.id, 1) > 0 else "excluded"
        elif condition.id in preferences:
            entry["requirement"] = "preference"
        else:
            entry["requirement"] = "unused"
        if status not in BOUND_STATUSES and grounding is not None:
            entry["code"] = grounding.reason or status.value
            if isinstance(condition, EntityCondition):
                unbound.append(
                    {
                        "condition_id": condition.id,
                        "entity_type": condition.entity_type,
                        "reference": condition.reference,
                        "code": grounding.reason or status.value,
                    }
                )
        conditions.append(entry)
    return {
        "conditions": conditions,
        "logic": expression_text(plan.expression),
        "required_condition_ids": list(plan.required_condition_ids()),
        "preference_ids": list(plan.preference_ids()),
        "unbound": unbound,
    }


__all__ = ["build_interpretation", "condition_text"]
