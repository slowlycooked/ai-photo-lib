"""Ranking: eligibility first (the boolean value), relevance second.

The ranking uses generic factors only. A photo can never out-rank its way
past a necessary condition: the group comes from the evidence engine, and
ranking orders the photos *inside* a group.

* AND combines its children with a geometric mean, so one weak necessary
  condition is not hidden by several strong ones.
* OR takes the best branch that actually holds; the other branches are not
  held against the photo.
* NOT is scored on the exclusion's own evidence.
* An unknown condition contributes a small prior, neither 0 nor 1.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .....photo_understanding.evidence import CONTRADICTED, UNKNOWN, ConditionEvidence
from ..contracts import QueryPlanV3, SemanticCondition
from ..evidence.boolean_logic import TriState, leaf_outcomes, node_parts
from ..evidence.evaluator import GROUP_MATCHED, GROUP_PARTIAL, PhotoEvaluation
from ..evidence.facts import FactRows
from ..settings import V3SearchSettings
from .calibration import Calibration

MIN_STRENGTH = 0.01
VECTOR_SOURCE = "text_embedding"


@dataclass(frozen=True)
class NodeScore:
    state: str  # true | false | unknown
    strength: float


@dataclass
class RankingBreakdown:
    photo_id: int
    group: str
    score: float = 0.0
    required_strength: float = 0.0
    semantic_coverage: float = 1.0
    semantic_strength: Optional[float] = None
    weakest_required_semantic: Optional[float] = None
    evidence_reliability: float = 0.0
    preference_score: Optional[float] = None
    positive_leaves: int = 0
    leaf_total: int = 0
    features: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "photo_id": int(self.photo_id),
            "group": self.group,
            "score": round(self.score, 6),
            "required_strength": round(self.required_strength, 6),
            "semantic_coverage": round(self.semantic_coverage, 6),
            "semantic_strength": None if self.semantic_strength is None else round(self.semantic_strength, 6),
            "weakest_required_semantic": None if self.weakest_required_semantic is None else round(self.weakest_required_semantic, 6),
            "evidence_reliability": round(self.evidence_reliability, 6),
            "preference_score": None if self.preference_score is None else round(self.preference_score, 6),
            "positive_leaves": self.positive_leaves,
            "leaf_total": self.leaf_total,
        }


class Ranker:
    def __init__(self, settings: V3SearchSettings) -> None:
        self._settings = settings
        self._weights = settings.weights
        self._calibration = Calibration(
            match_floor=settings.match_similarity,
            uncertain_floor=settings.uncertain_similarity,
            unknown_prior=settings.unknown_prior,
        )

    # ── Public API ──────────────────────────────────────────────────────────

    def rank(self, plan: QueryPlanV3, evaluations: Sequence[PhotoEvaluation]) -> Dict[int, RankingBreakdown]:
        semantic_required = self._semantic_required_ids(plan)
        preference_ids = list(plan.preference_ids())
        breakdowns: Dict[int, RankingBreakdown] = {}
        for evaluation in evaluations:
            evidence = evaluation.evidence
            root = self._score_node(plan.expression, 1, evidence)
            leaves = leaf_outcomes(plan.expression, lambda condition_id: (evidence.get(condition_id).status if condition_id in evidence else None))

            positive_strengths: Dict[str, float] = {}
            weakest: Optional[float] = None
            reliabilities: List[float] = []
            for leaf in leaves:
                item = evidence.get(leaf.condition_id)
                _state, strength, reliability = self._calibration.leaf(item)
                if reliability > 0:
                    reliabilities.append(reliability)
                if leaf.condition_id not in semantic_required:
                    continue
                if leaf.state == TriState.TRUE:
                    positive_strengths[leaf.condition_id] = strength
                    weakest = strength if weakest is None else min(weakest, strength)
                elif leaf.state == TriState.FALSE:
                    weakest = 0.0 if weakest is None else min(weakest, 0.0)
                else:
                    weakest = self._settings.unknown_prior if weakest is None else min(weakest, self._settings.unknown_prior)

            semantic_strength: Optional[float] = None
            if semantic_required:
                values = [positive_strengths[item] for item in semantic_required if item in positive_strengths]
                semantic_strength = sum(values) / len(values) if values else 0.0
            coverage = (
                len([item for item in semantic_required if item in positive_strengths]) / len(semantic_required)
                if semantic_required
                else 1.0
            )
            reliability = sum(reliabilities) / len(reliabilities) if reliabilities else 0.0
            preference_score: Optional[float] = None
            if preference_ids:
                # A preference only adds when there is real evidence for it;
                # an unknown preference is simply not a boost.
                scored = [
                    self._calibration.leaf(evidence[item])[1]
                    for item in preference_ids
                    if item in evidence and str(evidence[item].status or UNKNOWN) not in {UNKNOWN, CONTRADICTED, ""}
                ]
                preference_score = sum(scored) / len(preference_ids) if scored else 0.0

            weakest_term = weakest if semantic_required else root.strength
            score = (
                self._weights.required_strength * root.strength
                + self._weights.weakest_semantic * weakest_term
                + self._weights.evidence_reliability * reliability
                + self._weights.preference * (preference_score or 0.0)
            )
            breakdowns[evaluation.photo_id] = RankingBreakdown(
                photo_id=evaluation.photo_id,
                group=evaluation.group,
                score=max(0.0, min(1.0, score)) if evaluation.group != "excluded" else 0.0,
                required_strength=root.strength,
                semantic_coverage=coverage,
                semantic_strength=semantic_strength,
                weakest_required_semantic=weakest,
                evidence_reliability=reliability,
                preference_score=preference_score,
                positive_leaves=len(evaluation.positive_leaves),
                leaf_total=evaluation.leaf_total,
            )
        return breakdowns

    # ── Expression scoring ──────────────────────────────────────────────────

    def _score_node(self, node: Any, polarity: int, evidence: Mapping[str, ConditionEvidence]) -> NodeScore:
        op, ref, child, children = node_parts(node)
        if op == "ref" and ref is not None:
            state, strength, _reliability = self._calibration.leaf(evidence.get(ref))
            if polarity < 0:
                if state == "true":
                    return NodeScore("false", 0.0)
                if state == "false":
                    return NodeScore("true", 1.0)
                return NodeScore("unknown", self._settings.unknown_prior)
            return NodeScore(state, strength)
        if op == "not" and child is not None:
            return self._score_node(child, -polarity, evidence)
        if op in {"and", "or"}:
            scores = [self._score_node(item, polarity, evidence) for item in children or []]
            return self._combine(op, scores)
        return NodeScore("unknown", self._settings.unknown_prior)

    @staticmethod
    def _combine(op: str, scores: List[NodeScore]) -> NodeScore:
        if not scores:
            return NodeScore("true" if op == "and" else "false", 1.0 if op == "and" else 0.0)
        states = [item.state for item in scores]
        if op == "and":
            if "false" in states:
                return NodeScore("false", 0.0)
            total = sum(math.log(max(MIN_STRENGTH, item.strength)) for item in scores)
            return NodeScore("unknown" if "unknown" in states else "true", math.exp(total / len(scores)))
        if "true" in states:
            return NodeScore("true", max(item.strength for item in scores if item.state == "true"))
        unknown = [item.strength for item in scores if item.state == "unknown"]
        if unknown:
            return NodeScore("unknown", max(unknown))
        return NodeScore("false", 0.0)

    # ── Helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _semantic_required_ids(plan: QueryPlanV3) -> List[str]:
        wanted = []
        for leaf in leaf_outcomes(plan.expression, {}.get):
            condition = plan.condition_by_id().get(leaf.condition_id)
            if leaf.polarity > 0 and isinstance(condition, SemanticCondition) and leaf.condition_id not in wanted:
                wanted.append(leaf.condition_id)
        return wanted


def sort_key(photo_id: int, breakdown: RankingBreakdown, rows: Optional[FactRows], sort_field: str, direction: str) -> Tuple:
    """Deterministic order. Equal scores fall back to the photo id (descending)."""
    reverse = str(direction or "desc").lower() == "desc"
    if sort_field in {"taken_at", "created_at"} and rows is not None:
        photo = rows.photos.get(photo_id)
        value = getattr(photo, sort_field, None) if photo is not None else None
        stamp = value.timestamp() if value is not None else None
        # Photos without the sort attribute always come last, in either direction.
        if stamp is None:
            return (1, 0.0, -photo_id)
        return (0, -stamp if reverse else stamp, -photo_id)
    return (-breakdown.score, -photo_id)


def order_groups(
    plan: QueryPlanV3,
    evaluations: Sequence[PhotoEvaluation],
    breakdowns: Mapping[int, RankingBreakdown],
    rows: Optional[FactRows],
) -> Tuple[List[int], List[int]]:
    sort = getattr(plan, "sort", None)
    field_name = str(getattr(sort, "field", "relevance") or "relevance")
    direction = str(getattr(sort, "direction", "desc") or "desc")
    ordered = sorted(
        evaluations,
        key=lambda item: sort_key(item.photo_id, breakdowns[item.photo_id], rows, field_name, direction),
    )
    matched = [item.photo_id for item in ordered if item.group == GROUP_MATCHED]
    partial = [item.photo_id for item in ordered if item.group == GROUP_PARTIAL]
    return matched, partial


__all__ = ["Ranker", "RankingBreakdown", "order_groups", "sort_key"]
