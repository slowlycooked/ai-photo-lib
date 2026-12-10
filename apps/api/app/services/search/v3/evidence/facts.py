"""Deterministic evidence for metadata and entity conditions, from real rows.

Scope of this module: what the database states as fact — capture time, camera,
GPS, media type, image size, face assignments and location columns. Everything
open-ended (concepts, OCR content, relations) is judged by the photo side.

One rule throughout: missing data is ``unknown`` and never ``contradicted``.
A photo without a capture time does not conflict with a time condition, a
photo without a face assignment does not prove that the person is absent, and
a lower bound on the number of faces cannot refute an upper bound asked by the
user.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from .....models.ai import PhotoAIAnalysis
from .....models.face import FaceDetection, Person, PersonFaceAssignment
from .....models.photo import Photo
from .....photo_understanding.contract import LEGACY_SCHEMA_VERSION
from .....photo_understanding.evidence import (
    CONTRADICTED,
    MATCHED,
    UNKNOWN,
    ConditionEvidence,
    EvidenceSource,
    unknown_evidence,
)
from ....people_assignment_constants import SEARCH_RECALL_ASSIGNMENT_STATUSES
from ..contracts import EntityCondition, MetadataCondition, TextCondition
from ..grounding.contracts import GroundedQueryPlan, GroundingStatus, ResolvedTemporal
from ..grounding.geographic import LOCATION_COLUMNS, place_aliases
from ..limits import METADATA_FIELDS

#: Location columns precise enough to say "this photo is somewhere else".
#: ``country_name`` alone is too coarse: a photo geocoded only to its country
#: is not evidence against a city.
SPECIFIC_LOCATION_COLUMNS: Tuple[str, ...] = (
    "admin1",
    "admin2",
    "city",
    "district",
    "formatted_address",
)
CAMERA_COLUMNS: Tuple[str, ...] = ("camera_make", "camera_model")


def normalize_text(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip().lower()


def observed_people_count(analysis: Any) -> Optional[int]:
    """People count the photo analysis actually observed, if it did.

    Only a PhotoUnderstanding V3 payload with ``count_status = observed`` is a
    statement about the photo; ``0`` there is an observed zero.
    """
    if analysis is None:
        return None
    payload = getattr(analysis, "semantic_payload", None)
    if not isinstance(payload, dict):
        return None
    if str(getattr(analysis, "schema_version", None) or LEGACY_SCHEMA_VERSION) == LEGACY_SCHEMA_VERSION:
        return None
    people = payload.get("people")
    if not isinstance(people, dict) or people.get("count_status") != "observed":
        return None
    count = people.get("visible_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return None
    return int(count)


def compare_number(operator: str, value: Any, actual: float) -> Optional[bool]:
    """Numeric comparison; ``None`` when the value does not fit the operator."""
    if operator == "range":
        if isinstance(value, (list, tuple)) and len(value) == 2:
            return float(value[0]) <= actual <= float(value[1])
        return None
    if operator == "in":
        values = value if isinstance(value, (list, tuple)) else []
        return any(float(item) == actual for item in values) if values else None
    try:
        target = float(value)
    except (TypeError, ValueError):
        return None
    if operator == "eq":
        return actual == target
    if operator == "ne":
        return actual != target
    if operator == "gt":
        return actual > target
    if operator == "gte":
        return actual >= target
    if operator == "lt":
        return actual < target
    if operator == "lte":
        return actual <= target
    return None


@dataclass
class FactRows:
    """Everything the fact evidence needs, loaded in a fixed number of queries."""

    photos: Dict[int, Photo] = field(default_factory=dict)
    assignments: Dict[int, List[Dict[str, Any]]] = field(default_factory=dict)
    face_counts: Dict[int, int] = field(default_factory=dict)
    analyses: Dict[int, PhotoAIAnalysis] = field(default_factory=dict)

    def person_ids(self, photo_id: int) -> Set[int]:
        return {int(item["person_id"]) for item in self.assignments.get(photo_id, [])}


class FactEvaluator:
    """Evidence for metadata, entity and file-name text conditions."""

    def __init__(
        self,
        db: Optional[Session],
        *,
        project_id: int,
        grounded: GroundedQueryPlan,
        assignment_statuses: Sequence[str] = SEARCH_RECALL_ASSIGNMENT_STATUSES,
    ) -> None:
        self._db = db
        self._project_id = int(project_id)
        self._grounded = grounded
        plan = grounded.plan
        self._metadata = [item for item in plan.conditions if isinstance(item, MetadataCondition)]
        self._entities = [item for item in plan.conditions if isinstance(item, EntityCondition)]
        self._file_text = [item for item in plan.conditions if isinstance(item, TextCondition)]
        self._statuses = tuple(assignment_statuses)

    # ── Loading ─────────────────────────────────────────────────────────────

    def condition_ids(self) -> List[str]:
        return [item.id for item in (*self._metadata, *self._entities, *self._file_text)]

    def load(self, photo_ids: Sequence[int]) -> FactRows:
        ids = [int(value) for value in dict.fromkeys(photo_ids)]
        rows = FactRows()
        if self._db is None or not ids:
            return rows
        rows.photos = {
            int(photo.id): photo
            for photo in self._db.query(Photo)
            .filter(Photo.project_id == self._project_id, Photo.id.in_(ids))
            .all()
        }
        if self._entities:
            assignment_rows = (
                self._db.query(
                    FaceDetection.photo_id,
                    PersonFaceAssignment.person_id,
                    Person.display_name,
                    PersonFaceAssignment.assignment_status,
                    PersonFaceAssignment.confidence,
                    PersonFaceAssignment.face_detection_id,
                )
                .join(FaceDetection, FaceDetection.id == PersonFaceAssignment.face_detection_id)
                .join(Person, Person.id == PersonFaceAssignment.person_id)
                .filter(
                    PersonFaceAssignment.project_id == self._project_id,
                    FaceDetection.project_id == self._project_id,
                    FaceDetection.photo_id.in_(ids),
                    PersonFaceAssignment.assignment_status.in_(self._statuses),
                )
                .all()
            )
            for photo_id, person_id, display_name, status, confidence, face_id in assignment_rows:
                rows.assignments.setdefault(int(photo_id), []).append(
                    {
                        "person_id": int(person_id),
                        "display_name": str(display_name or ""),
                        "assignment_status": str(status),
                        "confidence": float(confidence) if confidence is not None else None,
                        "face_detection_id": int(face_id),
                    }
                )
        if self._entities or any(item.field in ("people_count", "face_count") for item in self._metadata):
            rows.face_counts = {
                int(photo_id): int(count)
                for photo_id, count in (
                    self._db.query(FaceDetection.photo_id, func.count(FaceDetection.id))
                    .filter(
                        FaceDetection.project_id == self._project_id,
                        FaceDetection.photo_id.in_(ids),
                        FaceDetection.status != "failed",
                    )
                    .group_by(FaceDetection.photo_id)
                    .all()
                )
            }
        if self._needs_people_count():
            rows.analyses = {
                int(row.photo_id): row
                for row in self._db.query(PhotoAIAnalysis)
                .filter(
                    PhotoAIAnalysis.project_id == self._project_id,
                    PhotoAIAnalysis.photo_id.in_(ids),
                    PhotoAIAnalysis.analysis_status == "ready",
                )
                .all()
            }
        return rows

    def _needs_people_count(self) -> bool:
        if any(item.field == "people_count" for item in self._metadata):
            return True
        return any(item.entity_type == "person" for item in self._entities)

    # ── Evaluation ──────────────────────────────────────────────────────────

    def evaluate(self, photo_ids: Sequence[int], rows: Optional[FactRows] = None) -> Dict[int, Dict[str, ConditionEvidence]]:
        """``{photo_id: {condition_id: evidence}}`` for every fact condition."""
        rows = rows if rows is not None else self.load(photo_ids)
        result: Dict[int, Dict[str, ConditionEvidence]] = {}
        for photo_id in dict.fromkeys(int(value) for value in photo_ids):
            photo = rows.photos.get(photo_id)
            conditions: Dict[str, ConditionEvidence] = {}
            if photo is None:
                for condition_id in self.condition_ids():
                    conditions[condition_id] = unknown_evidence(
                        photo_id, condition_id, "photo is not available in this project"
                    )
                result[photo_id] = conditions
                continue
            for condition in self._metadata:
                conditions[condition.id] = self._eval_metadata(condition, photo, photo_id, rows)
            for condition in self._entities:
                conditions[condition.id] = self._eval_entity(condition, photo, photo_id, rows)
            for condition in self._file_text:
                conditions[condition.id] = self._eval_file_name(condition, photo, photo_id)
            result[photo_id] = conditions
        return result

    def file_name_evidence(self, photo_ids: Sequence[int], rows: Optional[FactRows] = None) -> Dict[int, Dict[str, ConditionEvidence]]:
        rows = rows if rows is not None else self.load(photo_ids)
        result: Dict[int, Dict[str, ConditionEvidence]] = {}
        for photo_id in dict.fromkeys(int(value) for value in photo_ids):
            photo = rows.photos.get(photo_id)
            result[photo_id] = {
                condition.id: self._eval_file_name(condition, photo, photo_id) for condition in self._file_text
            }
        return result

    # ── Metadata ────────────────────────────────────────────────────────────

    def _eval_metadata(self, condition: MetadataCondition, photo: Photo, photo_id: int, rows: FactRows) -> ConditionEvidence:
        spec = METADATA_FIELDS.get(condition.field)
        if spec is None:
            return unknown_evidence(photo_id, condition.id, "unsupported metadata field")
        if spec.value_type == "temporal":
            return self._eval_time(condition, photo, photo_id)
        if spec.value_type == "text":
            return self._eval_text_field(condition, photo, photo_id)
        if spec.value_type == "media_type":
            return self._eval_media_type(condition, photo, photo_id)
        if spec.value_type == "boolean":
            return self._eval_has_gps(condition, photo, photo_id)
        if condition.field == "people_count":
            return self._eval_people_count(condition, photo, photo_id, rows)
        return self._eval_number(condition, photo, photo_id)

    def _temporal_span(self, condition_id: str) -> Optional[ResolvedTemporal]:
        result = self._grounded.result_for(condition_id)
        if result is None or result.status != GroundingStatus.RESOLVED:
            return None
        value = result.resolved_value
        if isinstance(value, ResolvedTemporal):
            return value
        if isinstance(value, Mapping):
            return ResolvedTemporal(
                start=_as_datetime(value.get("start")),
                end_exclusive=_as_datetime(value.get("end_exclusive")),
                timezone=str(value.get("timezone") or "Asia/Shanghai"),
                recurring=bool(value.get("recurring")),
                start_month=value.get("start_month"),
                end_month_exclusive=value.get("end_month_exclusive"),
                descriptor=str(value.get("descriptor") or ""),
            )
        return None

    def _eval_time(self, condition: MetadataCondition, photo: Photo, photo_id: int) -> ConditionEvidence:
        taken_at: Optional[datetime] = getattr(photo, "taken_at", None)
        if taken_at is None:
            return unknown_evidence(
                photo_id, condition.id, "photo has no capture time: it is neither inside nor in conflict with the range"
            )
        span = self._temporal_span(condition.id)
        if span is None:
            return unknown_evidence(photo_id, condition.id, "time range could not be resolved")
        holds = time_holds(taken_at, span)
        if holds is None:
            return unknown_evidence(photo_id, condition.id, "time range could not be compared with the capture time")
        source = EvidenceSource(type="photo.taken_at", value=taken_at.isoformat(), detail={"range": span.descriptor})
        if holds:
            return ConditionEvidence(photo_id, condition.id, MATCHED, 1.0, [source], "capture time is inside the requested range")
        return ConditionEvidence(
            photo_id, condition.id, CONTRADICTED, 0.0, [source], "capture time conflicts with the requested range"
        )

    def _eval_text_field(self, condition: MetadataCondition, photo: Photo, photo_id: int) -> ConditionEvidence:
        binding = self._grounded.result_for(condition.id)
        columns = CAMERA_COLUMNS
        if binding is not None and isinstance(binding.resolved_value, Mapping):
            bound = tuple(binding.resolved_value.get("columns") or ())
            if bound and all(name in CAMERA_COLUMNS for name in bound):
                columns = bound
        values = [normalize_text(getattr(photo, name, None)) for name in columns]
        populated = [value for value in values if value]
        sources = [
            EvidenceSource(type=f"photo.{name}", value=str(getattr(photo, name)))
            for name in columns
            if normalize_text(getattr(photo, name, None))
        ]
        if not populated:
            return unknown_evidence(photo_id, condition.id, "photo has no camera information")
        needles = condition.value if isinstance(condition.value, (list, tuple)) else [condition.value]
        needles = [normalize_text(item) for item in needles if normalize_text(item)]
        operator = str(condition.operator or "contains").strip().lower()
        # A stored value "is" the reference when it contains it: the library
        # keeps "iPhone 15 Pro" where the user says "iPhone".
        holds = any(needle in value for needle in needles for value in populated)
        if operator == "ne":
            holds = not holds
        elif operator not in {"contains", "eq", "in"}:
            return unknown_evidence(photo_id, condition.id, f"unsupported text operator {operator!r}")
        return ConditionEvidence(
            photo_id,
            condition.id,
            MATCHED if holds else CONTRADICTED,
            1.0 if holds else 0.0,
            sources,
            "camera matches the requested value"
            if holds
            else ("camera is the excluded value" if operator == "ne" else "camera differs from the requested value"),
        )

    def _eval_media_type(self, condition: MetadataCondition, photo: Photo, photo_id: int) -> ConditionEvidence:
        mime = str(getattr(photo, "mime_type", None) or "").strip().lower()
        if not mime:
            return unknown_evidence(photo_id, condition.id, "photo has no media type")
        kind = "video" if mime.startswith("video/") else "image" if mime.startswith("image/") else ""
        wanted = condition.value if isinstance(condition.value, (list, tuple)) else [condition.value]
        wanted = [str(item).strip().lower() for item in wanted]
        source = EvidenceSource(type="photo.mime_type", value=mime)
        if not kind:
            return unknown_evidence(photo_id, condition.id, "media type is neither image nor video")
        holds = kind in wanted if str(condition.operator or "eq").lower() != "ne" else kind not in wanted
        return ConditionEvidence(
            photo_id,
            condition.id,
            MATCHED if holds else CONTRADICTED,
            1.0 if holds else 0.0,
            [source],
            "media type matches" if holds else "media type differs from the requested one",
        )

    def _eval_has_gps(self, condition: MetadataCondition, photo: Photo, photo_id: int) -> ConditionEvidence:
        # A missing coordinate is the fact "no GPS", not missing knowledge.
        has = getattr(photo, "gps_latitude", None) is not None or getattr(photo, "gps_longitude", None) is not None
        wanted = bool(condition.value)
        source = EvidenceSource(type="photo.gps_latitude", value=str(getattr(photo, "gps_latitude")))
        holds = has == wanted
        return ConditionEvidence(
            photo_id,
            condition.id,
            MATCHED if holds else CONTRADICTED,
            1.0 if holds else 0.0,
            [source],
            "GPS presence matches" if holds else "GPS presence differs from the request",
        )

    def _eval_number(self, condition: MetadataCondition, photo: Photo, photo_id: int) -> ConditionEvidence:
        spec = METADATA_FIELDS[condition.field]
        raw = getattr(photo, spec.column, None)
        if raw is None:
            return unknown_evidence(photo_id, condition.id, f"photo has no {condition.field} value")
        holds = compare_number(str(condition.operator), condition.value, float(raw))
        if holds is None:
            return unknown_evidence(photo_id, condition.id, "value does not fit the operator")
        source = EvidenceSource(type=f"photo.{spec.column}", value=str(raw))
        return ConditionEvidence(
            photo_id,
            condition.id,
            MATCHED if holds else CONTRADICTED,
            1.0 if holds else 0.0,
            [source],
            "value satisfies the condition" if holds else "value conflicts with the condition",
        )

    def _eval_people_count(self, condition: MetadataCondition, photo: Photo, photo_id: int, rows: FactRows) -> ConditionEvidence:
        faces = int(rows.face_counts.get(photo_id, 0))
        observed = observed_people_count(rows.analyses.get(photo_id))
        source = EvidenceSource(type="face_detections", value=str(faces))
        if observed is not None:
            count = max(faces, observed)
            holds = compare_number(str(condition.operator), condition.value, float(count))
            if holds is None:
                return unknown_evidence(photo_id, condition.id, "value does not fit the operator")
            return ConditionEvidence(
                photo_id,
                condition.id,
                MATCHED if holds else CONTRADICTED,
                1.0 if holds else 0.0,
                [source, EvidenceSource(type="analysis.people", value=str(observed))],
                "observed number of people satisfies the condition"
                if holds
                else "observed number of people conflicts with the condition",
            )
        if faces == 0:
            # No face was detected, but the photo may never have been scanned or
            # the faces may not have been found: this is not an observed zero.
            return unknown_evidence(photo_id, condition.id, "no face evidence for this photo")
        operator = str(condition.operator)
        bound = compare_number(operator, condition.value, float(faces))
        if operator in {"gt", "gte"}:
            if bound:
                return ConditionEvidence(photo_id, condition.id, MATCHED, 1.0, [source], "at least this many people are present")
            return unknown_evidence(photo_id, condition.id, "the detected faces do not reach the requested number; more people may be present")
        if operator in {"lt", "lte"}:
            if bound is False:
                return ConditionEvidence(
                    photo_id, condition.id, CONTRADICTED, 0.0, [source], "more people are present than the condition allows"
                )
            return unknown_evidence(photo_id, condition.id, "the total number of people is unknown")
        if operator == "eq":
            target = _number(condition.value)
            if target is not None and faces > target:
                return ConditionEvidence(
                    photo_id, condition.id, CONTRADICTED, 0.0, [source], "more people are present than requested"
                )
            return unknown_evidence(photo_id, condition.id, "the total number of people is unknown")
        if operator == "ne":
            target = _number(condition.value)
            if target is not None and faces > target:
                return ConditionEvidence(photo_id, condition.id, MATCHED, 1.0, [source], "the number of people differs from the excluded value")
            return unknown_evidence(photo_id, condition.id, "the total number of people is unknown")
        return unknown_evidence(photo_id, condition.id, "the total number of people is unknown")

    # ── Entities ────────────────────────────────────────────────────────────

    def _eval_entity(self, condition: EntityCondition, photo: Photo, photo_id: int, rows: FactRows) -> ConditionEvidence:
        if condition.entity_type == "person":
            return self._eval_person(condition, photo_id, rows)
        if condition.entity_type == "place":
            return self._eval_place(condition, photo, photo_id)
        return unknown_evidence(photo_id, condition.id, f"unsupported entity type {condition.entity_type!r}")

    def _eval_person(self, condition: EntityCondition, photo_id: int, rows: FactRows) -> ConditionEvidence:
        binding = self._grounded.result_for(condition.id)
        if binding is None or binding.status != GroundingStatus.RESOLVED:
            reason = binding.reason if binding is not None else "person was not bound"
            return unknown_evidence(photo_id, condition.id, reason or "person was not bound")
        person_id = _person_id(binding.resolved_value)
        if person_id is None:
            return unknown_evidence(photo_id, condition.id, "person binding carries no person id")
        for item in rows.assignments.get(photo_id, []):
            if int(item["person_id"]) == person_id:
                return ConditionEvidence(
                    photo_id,
                    condition.id,
                    MATCHED,
                    1.0,
                    [
                        EvidenceSource(
                            type="face_assignment",
                            value=item["display_name"],
                            detail={
                                "person_id": person_id,
                                "assignment_status": item["assignment_status"],
                                "confidence": item["confidence"],
                                "face_detection_id": item["face_detection_id"],
                            },
                        )
                    ],
                    "a face in this photo is assigned to the person",
                )
        if observed_people_count(rows.analyses.get(photo_id)) == 0:
            return ConditionEvidence(
                photo_id,
                condition.id,
                CONTRADICTED,
                0.0,
                [EvidenceSource(type="analysis.people", value="0")],
                "the photo analysis observed that nobody is in this photo",
            )
        return unknown_evidence(
            photo_id,
            condition.id,
            "no face in this photo is assigned to the person; a missing assignment is not proof that the person is absent",
        )

    def _eval_place(self, condition: EntityCondition, photo: Photo, photo_id: int) -> ConditionEvidence:
        binding = self._grounded.result_for(condition.id)
        aliases: List[str] = []
        if binding is not None and isinstance(binding.resolved_value, Mapping):
            aliases = [str(item) for item in binding.resolved_value.get("aliases") or []]
        needles = [normalize_text(item) for item in (aliases or place_aliases(condition.reference))]
        columns = {name: str(getattr(photo, name, None) or "").strip() for name in LOCATION_COLUMNS}
        for name, value in columns.items():
            if value and any(needle and needle in normalize_text(value) for needle in needles):
                return ConditionEvidence(
                    photo_id,
                    condition.id,
                    MATCHED,
                    1.0,
                    [EvidenceSource(type=f"photo.{name}", value=value)],
                    "photo location names the requested place",
                )
        named = [f"{name}={columns[name]}" for name in SPECIFIC_LOCATION_COLUMNS if columns[name]]
        if named:
            return ConditionEvidence(
                photo_id,
                condition.id,
                CONTRADICTED,
                0.0,
                [EvidenceSource(type="photo.location", value="; ".join(named[:3]))],
                "photo location names a different place",
            )
        return unknown_evidence(photo_id, condition.id, "photo has no precise location data")

    # ── File names ──────────────────────────────────────────────────────────

    def _eval_file_name(self, condition: TextCondition, photo: Optional[Photo], photo_id: int) -> ConditionEvidence:
        if condition.target not in {"any", "file_name"}:
            return unknown_evidence(photo_id, condition.id, "not a file-name condition")
        if photo is None:
            return unknown_evidence(photo_id, condition.id, "photo is not available in this project")
        needle = normalize_text(condition.text)
        name = normalize_text(getattr(photo, "file_name", None))
        if needle and needle in name:
            return ConditionEvidence(
                photo_id,
                condition.id,
                MATCHED,
                1.0,
                [EvidenceSource(type="file_name", value=str(photo.file_name))],
                "file name contains the literal text",
            )
        return unknown_evidence(photo_id, condition.id, "file name does not contain the literal text")


# ── Helpers ─────────────────────────────────────────────────────────────────

def _as_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _person_id(value: Any) -> Optional[int]:
    if isinstance(value, Mapping):
        value = value.get("person_id")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def time_holds(taken_at: datetime, span: ResolvedTemporal) -> Optional[bool]:
    """Is ``taken_at`` inside the span? ``taken_at`` is naive local time.

    Recurring spans (a month or season in any year) have no single range and
    are compared by calendar month; winter wraps over the year boundary.
    """
    if span.recurring:
        start_month, end_month = span.start_month, span.end_month_exclusive
        if not start_month or not end_month:
            return None
        month = taken_at.month
        if start_month < end_month:
            return start_month <= month < end_month
        return month >= start_month or month < end_month
    start = span.start.replace(tzinfo=None) if span.start is not None else None
    end = span.end_exclusive.replace(tzinfo=None) if span.end_exclusive is not None else None
    if start is not None and taken_at < start:
        return False
    if end is not None and taken_at >= end:
        return False
    return True


__all__ = [
    "CAMERA_COLUMNS",
    "FactEvaluator",
    "FactRows",
    "SPECIFIC_LOCATION_COLUMNS",
    "compare_number",
    "normalize_text",
    "observed_people_count",
    "time_holds",
]
