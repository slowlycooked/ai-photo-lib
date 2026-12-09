"""Result grouping: which candidates are complete, partial or excluded.

The group follows the boolean value of the whole expression. An UNKNOWN
expression only yields a partial match when the photo also carries positive
evidence for what the query asks — never because everything is unknown.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .....photo_understanding.evidence import (
    MATCHED,
    ConditionEvidence,
    unknown_evidence,
)
from ..contracts import QueryPlanV3
from .boolean_logic import LeafOutcome, TriState, evaluate_expression, leaf_outcomes

GROUP_MATCHED = "matched"
GROUP_PARTIAL = "partial_match"
GROUP_EXCLUDED = "excluded"
RESULT_GROUPS: Sequence[str] = (GROUP_MATCHED, GROUP_PARTIAL, GROUP_EXCLUDED)

REASON_FALSE = "a required condition is contradicted"
REASON_NO_POSITIVE_EVIDENCE = "no positive evidence for any required condition"
REASON_INSUFFICIENT_COVERAGE = "positive evidence below the partial-match coverage floor"


@dataclass(frozen=True)
class PartialMatchPolicy:
    """Minimum positive evidence a partial match must carry."""

    min_positive_leaves: int = 1
    min_leaf_coverage: float = 0.0  # positive leaves / all required leaves

    def admits(self, positive: int, total: int) -> bool:
        if positive < max(1, int(self.min_positive_leaves)):
            return False
        if total <= 0:
            return positive > 0
        return (positive / total) >= min(1.0, max(0.0, float(self.min_leaf_coverage))) - 1e-9


@dataclass
class PhotoEvaluation:
    photo_id: int
    evidence: Dict[str, ConditionEvidence]
    value: TriState
    group: str
    positive_leaves: List[str] = field(default_factory=list)
    against_leaves: List[str] = field(default_factory=list)
    unknown_leaves: List[str] = field(default_factory=list)
    leaf_total: int = 0
    matched_preferences: List[str] = field(default_factory=list)
    preference_total: int = 0
    reason: str = ""

    @property
    def is_matched(self) -> bool:
        return self.group == GROUP_MATCHED

    @property
    def is_partial(self) -> bool:
        return self.group == GROUP_PARTIAL

    def unknown_required(self) -> List[str]:
        return list(self.unknown_leaves)

    def to_debug_dict(self) -> Dict[str, Any]:
        return {
            "photo_id": int(self.photo_id),
            "value": self.value.value,
            "group": self.group,
            "positive": list(self.positive_leaves),
            "against": list(self.against_leaves),
            "unknown": list(self.unknown_leaves),
            "reason": self.reason,
        }


def _expression(plan: Any) -> Any:
    return getattr(plan, "expression", None) if not isinstance(plan, Mapping) else plan.get("expression")


def _preference_ids(plan: Any) -> List[str]:
    if isinstance(plan, Mapping):
        return [str(item.get("ref")) for item in plan.get("preferences") or [] if isinstance(item, dict)]
    getter = getattr(plan, "preference_ids", None)
    return list(getter()) if callable(getter) else []


def evaluate_photo(
    photo_id: int,
    plan: Any,
    evidence: Mapping[str, ConditionEvidence],
    policy: Optional[PartialMatchPolicy] = None,
) -> PhotoEvaluation:
    """Group one photo. Missing evidence is UNKNOWN, never FALSE."""
    policy = policy or PartialMatchPolicy()
    status_of = lambda condition_id: (  # noqa: E731 - local lookup
        evidence[condition_id].status if condition_id in evidence else None
    )
    leaves: List[LeafOutcome] = leaf_outcomes(_expression(plan), status_of)
    value = evaluate_expression(_expression(plan), status_of)

    positive = [leaf.condition_id for leaf in leaves if leaf.positive]
    against = [leaf.condition_id for leaf in leaves if leaf.against]
    unknown = [leaf.condition_id for leaf in leaves if leaf.state == TriState.UNKNOWN]
    complete: Dict[str, ConditionEvidence] = {
        leaf.condition_id: evidence.get(
            leaf.condition_id, unknown_evidence(photo_id, leaf.condition_id, "condition was not evaluated")
        )
        for leaf in leaves
    }
    for condition_id, item in evidence.items():
        complete.setdefault(condition_id, item)

    preferences = _preference_ids(plan)
    matched_preferences = [
        condition_id
        for condition_id in preferences
        if condition_id in evidence and evidence[condition_id].status == MATCHED
    ]

    if value == TriState.TRUE:
        group, reason = GROUP_MATCHED, ""
    elif value == TriState.FALSE:
        group, reason = GROUP_EXCLUDED, REASON_FALSE
    elif not policy.admits(len(positive), len(leaves)):
        group = GROUP_EXCLUDED
        reason = REASON_NO_POSITIVE_EVIDENCE if not positive else REASON_INSUFFICIENT_COVERAGE
    else:
        group, reason = GROUP_PARTIAL, ""

    return PhotoEvaluation(
        photo_id=int(photo_id),
        evidence=complete,
        value=value,
        group=group,
        positive_leaves=positive,
        against_leaves=against,
        unknown_leaves=unknown,
        leaf_total=len(leaves),
        matched_preferences=matched_preferences,
        preference_total=len(preferences),
        reason=reason,
    )


def evaluate_candidates(
    plan: Any,
    evidence_by_photo: Mapping[int, Mapping[str, ConditionEvidence]],
    policy: Optional[PartialMatchPolicy] = None,
) -> List[PhotoEvaluation]:
    return [
        evaluate_photo(photo_id, plan, evidence or {}, policy)
        for photo_id, evidence in evidence_by_photo.items()
    ]


def by_group(evaluations: Iterable[PhotoEvaluation], group: str) -> List[PhotoEvaluation]:
    return [item for item in evaluations if item.group == group]


def summarize_evaluations(evaluations: Sequence[PhotoEvaluation]) -> Dict[str, Any]:
    """Counts for the trace: groups, unknown conditions, exclusion reasons."""
    unknown_conditions: Counter = Counter()
    for item in evaluations:
        if item.group == GROUP_EXCLUDED and not item.positive_leaves:
            continue  # nothing was found for this photo at all; not a per-condition problem
        for condition_id in item.unknown_leaves:
            unknown_conditions[condition_id] += 1
    return {
        "matched": sum(1 for item in evaluations if item.group == GROUP_MATCHED),
        "partial_match": sum(1 for item in evaluations if item.group == GROUP_PARTIAL),
        "excluded": sum(1 for item in evaluations if item.group == GROUP_EXCLUDED),
        "evaluated": len(evaluations),
        "unknown_conditions": dict(unknown_conditions),
        "excluded_reasons": dict(Counter(item.reason for item in evaluations if item.group == GROUP_EXCLUDED)),
    }


__all__ = [
    "GROUP_EXCLUDED",
    "GROUP_MATCHED",
    "GROUP_PARTIAL",
    "RESULT_GROUPS",
    "PartialMatchPolicy",
    "PhotoEvaluation",
    "by_group",
    "evaluate_candidates",
    "evaluate_photo",
    "summarize_evaluations",
]
