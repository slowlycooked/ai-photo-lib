"""Grounding contracts."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Mapping, Optional

from ..contracts import QueryPlanV3


class GroundingStatus(str, Enum):
    RESOLVED = "resolved"            # bound to concrete data
    AMBIGUOUS = "ambiguous"          # several candidates
    UNRESOLVED = "unresolved"        # nothing to bind to
    UNVERIFIED = "unverified"        # a claim the library cannot confirm yet
    UNKNOWN = "unknown"              # no evidence available at all
    NOT_APPLICABLE = "not_applicable"  # deterministic fact or semantic condition


@dataclass(frozen=True)
class ResolvedTemporal:
    """Half-open ``[start, end_exclusive)`` in the configured timezone.

    A recurring descriptor (a month or season that applies to any year) has no
    single range: ``recurring`` is true and the month window is given instead.
    A missing bound means open-ended.
    """

    start: Optional[datetime]
    end_exclusive: Optional[datetime]
    timezone: str
    recurring: bool = False
    start_month: Optional[int] = None
    end_month_exclusive: Optional[int] = None
    descriptor: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start": self.start.isoformat() if self.start else None,
            "end_exclusive": self.end_exclusive.isoformat() if self.end_exclusive else None,
            "timezone": self.timezone,
            "recurring": self.recurring,
            "start_month": self.start_month,
            "end_month_exclusive": self.end_month_exclusive,
            "descriptor": self.descriptor,
        }


@dataclass(frozen=True)
class GroundingResult:
    condition_id: str
    status: GroundingStatus
    resolved_value: Any = None
    evidence_source: str = ""
    confidence: float = 0.0
    reason: str = ""
    diagnostics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        value = self.resolved_value
        if isinstance(value, ResolvedTemporal):
            value = value.to_dict()
        return {
            "condition_id": self.condition_id,
            "grounding_status": self.status.value,
            "resolved_value": value,
            "evidence_source": self.evidence_source,
            "confidence": self.confidence,
            "reason": self.reason,
            "diagnostics": dict(self.diagnostics),
        }


@dataclass(frozen=True)
class GroundedQueryPlan:
    """The untouched plan plus one grounding result per condition."""

    plan: QueryPlanV3
    results: Mapping[str, GroundingResult]

    def result_for(self, condition_id: str) -> Optional[GroundingResult]:
        return self.results.get(condition_id)

    def by_status(self, *statuses: GroundingStatus) -> list:
        return [result for result in self.results.values() if result.status in statuses]

    def to_debug_list(self) -> list:
        return [self.results[condition.id].to_dict() for condition in self.plan.conditions]
