"""Entity and fact grounding for QueryPlan V3.

Binding layer between what the user wants (QueryPlan) and what the library can
prove (GroundedQueryPlan). It never edits the plan or its boolean expression,
never changes a condition's semantic type, and never guesses an entity.
"""
from .contracts import (
    GroundedQueryPlan,
    GroundingResult,
    GroundingStatus,
    ResolvedTemporal,
)
from .service import GroundingService

__all__ = [
    "GroundedQueryPlan",
    "GroundingResult",
    "GroundingService",
    "GroundingStatus",
    "ResolvedTemporal",
]
