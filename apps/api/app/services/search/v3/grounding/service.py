"""Grounding service: one grounding result per plan condition."""
from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Dict, Optional

from sqlalchemy.orm import Session

from ..contracts import EntityCondition, MetadataCondition, QueryPlanV3, TemporalSpec
from ..limits import METADATA_FIELDS
from .contracts import GroundedQueryPlan, GroundingResult, GroundingStatus
from .geographic import library_location_evidence
from .person import SelfPersonResolver, find_named_persons, is_self_reference, resolve_self_person
from .temporal import resolve_temporal

DEFAULT_TIMEZONE = "Asia/Shanghai"


class GroundingService:
    """Bind entity and time conditions to real data without touching the plan."""

    def __init__(
        self,
        db: Optional[Session] = None,
        *,
        project_id: Optional[int] = None,
        self_person_resolver: Optional[SelfPersonResolver] = None,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> None:
        self._db = db
        self._project_id = project_id
        self._self_resolver = self_person_resolver
        self._timezone = timezone

    @property
    def timezone(self) -> str:
        return self._timezone

    def ground(self, plan: QueryPlanV3, *, now: datetime) -> GroundedQueryPlan:
        results: Dict[str, GroundingResult] = {}
        for condition in plan.conditions:
            if isinstance(condition, EntityCondition):
                results[condition.id] = self._ground_entity(condition)
            elif isinstance(condition, MetadataCondition):
                results[condition.id] = self._ground_metadata(condition, now)
            else:
                results[condition.id] = GroundingResult(
                    condition.id,
                    GroundingStatus.NOT_APPLICABLE,
                    reason="evaluated by the evidence engine",
                )
        return GroundedQueryPlan(plan, results)

    # ── Entity conditions ───────────────────────────────────────────────────
    def _ground_entity(self, condition: EntityCondition) -> GroundingResult:
        reference = condition.reference.strip()
        if condition.entity_type == "person":
            return self._ground_person(condition.id, reference)
        if condition.entity_type == "place":
            return self._ground_place(condition.id, reference)
        return GroundingResult(
            condition.id, GroundingStatus.UNKNOWN, reason=f"unsupported entity type {condition.entity_type!r}"
        )

    def _ground_person(self, condition_id: str, reference: str) -> GroundingResult:
        if is_self_reference(reference):
            resolution = resolve_self_person(self._project_id, self._self_resolver)
            if resolution.person_id is None:
                return GroundingResult(
                    condition_id,
                    GroundingStatus.UNRESOLVED,
                    resolved_value={"reference": reference},
                    confidence=0.0,
                    reason=resolution.reason,
                )
            return GroundingResult(
                condition_id,
                GroundingStatus.RESOLVED,
                resolved_value={"person_id": resolution.person_id, "reference": reference},
                evidence_source="self_person_binding",
                confidence=1.0,
                reason=resolution.reason,
            )
        if self._db is None or self._project_id is None:
            return GroundingResult(
                condition_id,
                GroundingStatus.UNRESOLVED,
                resolved_value={"reference": reference},
                reason="no_database",
            )
        candidates = find_named_persons(self._db, self._project_id, reference)
        payload = [dataclasses.asdict(candidate) for candidate in candidates]
        if not candidates:
            return GroundingResult(
                condition_id,
                GroundingStatus.UNRESOLVED,
                resolved_value={"reference": reference},
                confidence=0.0,
                reason="no_named_person",
                diagnostics={"candidates": []},
            )
        if len(candidates) == 1:
            return GroundingResult(
                condition_id,
                GroundingStatus.RESOLVED,
                resolved_value={"person_id": candidates[0].person_id, "reference": reference},
                evidence_source="persons.display_name",
                confidence=0.99,
                reason="unique_named_person",
                diagnostics={"candidates": payload},
            )
        return GroundingResult(
            condition_id,
            GroundingStatus.AMBIGUOUS,
            resolved_value={"reference": reference},
            evidence_source="persons.display_name",
            confidence=0.5,
            reason="ambiguous_person_name",
            diagnostics={"candidates": payload},
        )

    def _ground_place(self, condition_id: str, reference: str) -> GroundingResult:
        evidence = library_location_evidence(self._db, self._project_id, reference)
        if evidence is None:
            return GroundingResult(
                condition_id,
                GroundingStatus.UNKNOWN,
                resolved_value={"reference": reference},
                confidence=0.0,
                reason="no_database",
            )
        value = dict(evidence, reference=reference)
        if evidence["matched_photo_count"] > 0:
            return GroundingResult(
                condition_id,
                GroundingStatus.RESOLVED,
                resolved_value=value,
                evidence_source="photo_location_fields",
                confidence=0.8,
                reason="library_location_evidence",
            )
        # No location evidence is not proof that the place is absent: location
        # columns are often empty. The condition stays required and unverified.
        return GroundingResult(
            condition_id,
            GroundingStatus.UNVERIFIED,
            resolved_value=value,
            evidence_source="photo_location_fields",
            confidence=0.3,
            reason="no_library_location_evidence",
        )

    # ── Metadata conditions ─────────────────────────────────────────────────
    def _ground_metadata(self, condition: MetadataCondition, now: datetime) -> GroundingResult:
        spec = METADATA_FIELDS.get(condition.field)
        if spec is None or spec.value_type != "temporal":
            return GroundingResult(
                condition.id, GroundingStatus.NOT_APPLICABLE, reason="deterministic_fact"
            )
        if not isinstance(condition.value, dict):
            return GroundingResult(
                condition.id, GroundingStatus.UNRESOLVED, reason="invalid_temporal_value"
            )
        temporal = TemporalSpec.model_validate(condition.value)
        resolved = resolve_temporal(
            temporal, str(condition.operator or "in"), now=now, timezone=self._timezone
        )
        if isinstance(resolved, str):
            return GroundingResult(condition.id, GroundingStatus.UNRESOLVED, reason=resolved)
        return GroundingResult(
            condition.id,
            GroundingStatus.RESOLVED,
            resolved_value=resolved,
            evidence_source="calendar",
            confidence=1.0 if not resolved.recurring else 0.9,
            reason="calendar_arithmetic",
        )
