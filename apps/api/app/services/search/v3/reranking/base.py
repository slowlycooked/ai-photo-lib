"""Optional reranking: a second, narrower look at a few top candidates.

Reranking is off by default (``none``) and the engine works without it. A
reranker may only refine conditions whose evidence is still *unknown*; it can
never override structured facts or turn a contradiction into a match.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping

from ..contracts import QueryPlanV3
from ..evidence import PartialMatchPolicy, PhotoEvaluation
from ..grounding.contracts import GroundedQueryPlan

RERANKER_NONE = "none"


@dataclass
class RerankOutcome:
    evaluations: List[PhotoEvaluation]
    info: Dict[str, Any] = field(default_factory=dict)


class Reranker:
    """Base: does nothing and says so."""

    name = RERANKER_NONE

    def refine(
        self,
        *,
        plan: QueryPlanV3,
        grounded: GroundedQueryPlan,
        evaluations: List[PhotoEvaluation],
        policy: PartialMatchPolicy,
        texts_by_photo: Mapping[int, str],
    ) -> RerankOutcome:
        return RerankOutcome(list(evaluations), {"mode": self.name, "candidates": 0, "upgraded": 0})


__all__ = ["RERANKER_NONE", "RerankOutcome", "Reranker"]
