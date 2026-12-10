"""Ranking and planner metrics. Pure functions; hand-checked in the tests.

Grouping convention: a result set has a ``matched`` group (every necessary
condition satisfied) and a ``partial_match`` group. Quality metrics are
computed on ``matched`` alone, and separately on ``matched + partial_match``
in that order; both numbers are reported, never blended.

Relevance labels: 3 complete and highly relevant, 2 complete but less
relevant, 1 partially relevant, 0 irrelevant or in conflict with a necessary
condition.
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, Mapping, Optional, Sequence


def rate(numerator: float, denominator: float) -> Optional[float]:
    """Ratio, or None when undefined (reported as NOT RUN, never as 0)."""
    if denominator <= 0:
        return None
    return numerator / denominator


def precision_at_k(ranked_ids: Sequence[str], relevant_ids: Iterable[str], k: int) -> Optional[float]:
    relevant = set(relevant_ids)
    top = list(ranked_ids)[: max(k, 0)]
    return rate(sum(1 for item in top if item in relevant), len(top))


def recall_at_k(ranked_ids: Sequence[str], relevant_ids: Iterable[str], k: int) -> Optional[float]:
    relevant = set(relevant_ids)
    top = set(list(ranked_ids)[: max(k, 0)])
    return rate(len(top & relevant), len(relevant))


def ndcg_at_k(ranked_ids: Sequence[str], relevance: Mapping[str, int], k: int) -> Optional[float]:
    """NDCG with linear gain (the grade) and log2 discount."""
    top = list(ranked_ids)[: max(k, 0)]
    ideal = sorted(relevance.values(), reverse=True)[: max(k, 0)]
    if not top or not ideal or ideal[0] <= 0:
        return None
    dcg = sum(relevance.get(item, 0) / math.log2(index + 2) for index, item in enumerate(top))
    idcg = sum(grade / math.log2(index + 2) for index, grade in enumerate(ideal))
    return dcg / idcg if idcg > 0 else None


def mrr(ranked_ids: Sequence[str], relevant_ids: Iterable[str]) -> Optional[float]:
    """Reciprocal rank of the first relevant item (0 when none is ranked)."""
    relevant = set(relevant_ids)
    if not relevant:
        return None
    for index, item in enumerate(ranked_ids):
        if item in relevant:
            return 1.0 / (index + 1)
    return 0.0


def candidate_recall_at_k(candidate_ids: Sequence[str], relevant_ids: Iterable[str], k: int) -> Optional[float]:
    """Share of relevant photos that entered the candidate set (retrieval only).

    A photo missing from the candidate set can never be ranked; this measures
    retrieval, not ranking.
    """
    relevant = set(relevant_ids)
    top = set(list(candidate_ids)[: max(k, 0)])
    return rate(len(top & relevant), len(relevant))


def required_condition_violation_rate(
    matched_ids: Sequence[str], violations: Mapping[str, Sequence[str]]
) -> Optional[float]:
    """Share of *matched* photos that violate at least one necessary condition.

    The target is 0: a photo with a violated necessary condition must never be
    presented as a complete match.
    """
    if not matched_ids:
        return None
    violated = sum(1 for photo_id in matched_ids if violations.get(photo_id))
    return rate(violated, len(matched_ids))


def zero_result_rate(result_counts: Sequence[int]) -> Optional[float]:
    if not result_counts:
        return None
    return rate(sum(1 for count in result_counts if count == 0), len(result_counts))


def schema_valid_rate(valid_flags: Sequence[bool]) -> Optional[float]:
    if not valid_flags:
        return None
    return rate(sum(1 for flag in valid_flags if flag), len(valid_flags))


def percentile(values: Sequence[float], pct: float) -> Optional[float]:
    """Percentile with linear interpolation (same convention as numpy)."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * (max(0.0, min(100.0, pct)) / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def mean(values: Sequence[float]) -> Optional[float]:
    values = list(values)
    return rate(sum(values), len(values))
