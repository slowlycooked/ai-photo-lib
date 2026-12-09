"""Object ↔ person grounding (experimental).

A visual object (``o1``…) described by the vision model only becomes a *person*
through a face detection that face recognition already assigned to somebody.
A face box by itself does not prove who owns a body, a piece of clothing or an
activity, so automatic grounding is at most ``probable``; only a human
confirmation produces a ``verified`` binding.

Automatic rules (never order-, name- or co-occurrence-based):

* ``region_contains_face`` — the person object carries a region and exactly
  one detected face has its centre inside that region.
* ``single_face_single_person_object`` — the whole photo has one detected face
  and the payload has one person object.

Anything else (several faces without regions, no face scan, …) yields no
binding and therefore *unknown* evidence downstream.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import (
    BINDING_CREATED_BY_AUTO,
    BINDING_CREATED_BY_USER,
    BINDING_METHOD_REGION,
    BINDING_METHOD_SINGLE,
    BINDING_METHOD_USER,
    BINDING_STATUS_PROBABLE,
    BINDING_STATUS_STALE,
    BINDING_STATUS_VERIFIED,
)
from .contract import LEGACY_SCHEMA_VERSION, is_person_object, person_objects

logger = logging.getLogger(__name__)

#: Face detections that represent a face actually present in the image.
USABLE_FACE_STATUSES: Tuple[str, ...] = ("embedded", "too_small_for_recognition", "pending")


class GroundingUnavailableError(RuntimeError):
    """Grounding prerequisites are missing (no V3 analysis, no such object…)."""


@dataclass(frozen=True)
class FaceBox:
    """A detected face in normalized image coordinates (0..1)."""

    face_detection_id: int
    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> Tuple[float, float]:
        return (self.x + self.width / 2.0, self.y + self.height / 2.0)


@dataclass(frozen=True)
class DerivedBinding:
    """An automatically derived object ↔ face link (never verified)."""

    object_id: str
    face_detection_id: int
    method: str
    status: str
    reason: str


def _get(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _region_of(person: Any) -> Optional[Tuple[float, float, float, float]]:
    region = _get(person, "region")
    if not isinstance(region, dict):
        return None
    try:
        x = float(region.get("x"))
        y = float(region.get("y"))
        width = float(region.get("width"))
        height = float(region.get("height"))
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return (x, y, width, height)


def _center_inside(face: FaceBox, region: Tuple[float, float, float, float]) -> bool:
    x, y, width, height = region
    center_x, center_y = face.center
    return x <= center_x <= x + width and y <= center_y <= y + height


def derive_object_person_bindings(payload: Any, faces: Sequence[FaceBox]) -> List[DerivedBinding]:
    """Derive probable object ↔ face links. Empty when nothing is unambiguous."""
    persons = [person for person in person_objects(payload) if _get(person, "id")]
    if not faces or not persons:
        return []

    derived: List[DerivedBinding] = []
    seen_objects: set = set()
    seen_faces: set = set()
    for person in persons:
        region = _region_of(person)
        if region is None:
            continue
        inside = [face for face in faces if _center_inside(face, region)]
        object_id = str(_get(person, "id"))
        if len(inside) == 1 and object_id not in seen_objects and inside[0].face_detection_id not in seen_faces:
            derived.append(
                DerivedBinding(
                    object_id=object_id,
                    face_detection_id=inside[0].face_detection_id,
                    method=BINDING_METHOD_REGION,
                    status=BINDING_STATUS_PROBABLE,
                    reason="exactly one face centre lies inside the object region",
                )
            )
            seen_objects.add(object_id)
            seen_faces.add(inside[0].face_detection_id)

    if not derived and len(faces) == 1 and len(persons) == 1:
        derived.append(
            DerivedBinding(
                object_id=str(_get(persons[0], "id")),
                face_detection_id=faces[0].face_detection_id,
                method=BINDING_METHOD_SINGLE,
                status=BINDING_STATUS_PROBABLE,
                reason="the photo has exactly one face and exactly one person object",
            )
        )
    return derived


# ── Database side ────────────────────────────────────────────────────────────


def _payload_of(analysis: Any) -> Optional[dict]:
    if analysis is None:
        return None
    schema_version = str(getattr(analysis, "schema_version", None) or LEGACY_SCHEMA_VERSION)
    payload = getattr(analysis, "semantic_payload", None)
    return payload if (payload and schema_version != LEGACY_SCHEMA_VERSION) else None


def normalized_face_boxes(
    db: Any,
    *,
    project_id: int,
    photo_id: int,
    photo: Any = None,
) -> Optional[List[FaceBox]]:
    """Face boxes of a photo in normalized coordinates, or ``None`` if unknown.

    Boxes are stored in the pixel space of the image the scan used (the
    ``face_work_image`` derivative, else the original), so the width/height of
    that space is required to normalize them.
    """
    from ..models.derivative import PhotoDerivative
    from ..models.face import FaceDetection

    width = height = None
    derivative = (
        db.query(PhotoDerivative)
        .filter(
            PhotoDerivative.project_id == project_id,
            PhotoDerivative.photo_id == photo_id,
            PhotoDerivative.kind == "face_work_image",
        )
        .order_by(PhotoDerivative.updated_at.desc())
        .first()
    )
    if derivative is not None and derivative.width and derivative.height:
        width, height = int(derivative.width), int(derivative.height)
    elif getattr(photo, "width", None) and getattr(photo, "height", None):
        width, height = int(photo.width), int(photo.height)
    if not width or not height:
        return None

    detections = (
        db.query(FaceDetection)
        .filter(
            FaceDetection.project_id == project_id,
            FaceDetection.photo_id == photo_id,
            FaceDetection.status.in_(USABLE_FACE_STATUSES),
        )
        .order_by(FaceDetection.id.asc())
        .all()
    )
    return [
        FaceBox(
            face_detection_id=int(detection.id),
            x=float(detection.bbox_x) / width,
            y=float(detection.bbox_y) / height,
            width=float(detection.bbox_w) / width,
            height=float(detection.bbox_h) / height,
        )
        for detection in detections
    ]


@dataclass
class RefreshResult:
    created: int = 0
    removed: int = 0
    user_bindings_kept: int = 0
    user_bindings_stale: int = 0
    faces_seen: int = 0


def refresh_auto_bindings(
    db: Any,
    *,
    project_id: int,
    photo_id: int,
    analysis: Any,
    photo: Any = None,
) -> RefreshResult:
    """Recompute automatic bindings of a photo; never touch user-confirmed rows.

    User rows belong to the analysis revision they were confirmed on. After a
    re-analysis the local object ids may denote something else, so a user row
    is ``verified`` only while its revision matches and its object still
    exists; otherwise it is kept for audit as ``stale``.
    """
    from ..models.semantic_index import PhotoObjectPersonBinding

    result = RefreshResult()
    revision = int(getattr(analysis, "analysis_revision", 0) or 0) if analysis is not None else 0
    payload = _payload_of(analysis)
    current_object_ids = {str(_get(item, "id")) for item in person_objects(payload) if _get(item, "id")}

    removed = (
        db.query(PhotoObjectPersonBinding)
        .filter(
            PhotoObjectPersonBinding.project_id == project_id,
            PhotoObjectPersonBinding.photo_id == photo_id,
            PhotoObjectPersonBinding.created_by == BINDING_CREATED_BY_AUTO,
        )
        .delete(synchronize_session=False)
        or 0
    )
    result.removed = int(removed)

    for row in (
        db.query(PhotoObjectPersonBinding)
        .filter(
            PhotoObjectPersonBinding.project_id == project_id,
            PhotoObjectPersonBinding.photo_id == photo_id,
            PhotoObjectPersonBinding.created_by == BINDING_CREATED_BY_USER,
        )
        .all()
    ):
        still_valid = (
            payload is not None
            and int(row.analysis_revision or 0) == revision
            and row.object_id in current_object_ids
        )
        if still_valid:
            if row.binding_status != BINDING_STATUS_VERIFIED:
                row.binding_status = BINDING_STATUS_VERIFIED
                row.updated_at = datetime.now(timezone.utc)
            result.user_bindings_kept += 1
        else:
            if row.binding_status != BINDING_STATUS_STALE:
                row.binding_status = BINDING_STATUS_STALE
                row.updated_at = datetime.now(timezone.utc)
            result.user_bindings_stale += 1

    if payload is None or analysis is None:
        return result

    faces = normalized_face_boxes(db, project_id=project_id, photo_id=photo_id, photo=photo)
    if faces is None:
        return result
    result.faces_seen = len(faces)
    now = datetime.now(timezone.utc)
    for binding in derive_object_person_bindings(payload, faces):
        db.add(
            PhotoObjectPersonBinding(
                project_id=project_id,
                photo_id=photo_id,
                analysis_revision=revision,
                object_id=binding.object_id,
                face_detection_id=binding.face_detection_id,
                binding_method=binding.method,
                binding_status=binding.status,
                created_by=BINDING_CREATED_BY_AUTO,
                updated_at=now,
            )
        )
        result.created += 1
    db.flush()
    return result


def confirm_binding(
    db: Any,
    *,
    project_id: int,
    photo_id: int,
    analysis: Any,
    object_id: str,
    face_detection_id: int,
) -> Any:
    """Create/replace the user-confirmed (verified) binding of an object."""
    from ..models.face import FaceDetection
    from ..models.semantic_index import PhotoObjectPersonBinding

    payload = _payload_of(analysis)
    if payload is None:
        raise GroundingUnavailableError(
            "Object↔person confirmation needs a PhotoUnderstanding V3 analysis of this photo."
        )
    person_ids = {str(_get(item, "id")) for item in person_objects(payload)}
    if object_id not in person_ids:
        raise GroundingUnavailableError(f"'{object_id}' is not a person object of the current analysis.")
    face = (
        db.query(FaceDetection)
        .filter(
            FaceDetection.id == int(face_detection_id),
            FaceDetection.project_id == project_id,
            FaceDetection.photo_id == photo_id,
        )
        .first()
    )
    if face is None:
        raise GroundingUnavailableError("Face detection not found in this project/photo.")

    row = (
        db.query(PhotoObjectPersonBinding)
        .filter(
            PhotoObjectPersonBinding.project_id == project_id,
            PhotoObjectPersonBinding.photo_id == photo_id,
            PhotoObjectPersonBinding.object_id == object_id,
            PhotoObjectPersonBinding.face_detection_id == int(face_detection_id),
            PhotoObjectPersonBinding.created_by == BINDING_CREATED_BY_USER,
        )
        .first()
    )
    now = datetime.now(timezone.utc)
    if row is None:
        row = PhotoObjectPersonBinding(
            project_id=project_id,
            photo_id=photo_id,
            object_id=object_id,
            face_detection_id=int(face_detection_id),
            created_by=BINDING_CREATED_BY_USER,
        )
        db.add(row)
    row.analysis_revision = int(getattr(analysis, "analysis_revision", 0) or 0)
    row.binding_method = BINDING_METHOD_USER
    row.binding_status = BINDING_STATUS_VERIFIED
    row.updated_at = now
    db.flush()
    return row


def list_bindings(db: Any, *, project_id: int, photo_id: int) -> List[Any]:
    from ..models.semantic_index import PhotoObjectPersonBinding

    return (
        db.query(PhotoObjectPersonBinding)
        .filter(
            PhotoObjectPersonBinding.project_id == project_id,
            PhotoObjectPersonBinding.photo_id == photo_id,
        )
        .order_by(
            PhotoObjectPersonBinding.created_by.desc(),
            PhotoObjectPersonBinding.object_id.asc(),
            PhotoObjectPersonBinding.face_detection_id.asc(),
        )
        .all()
    )


def delete_user_binding(db: Any, *, project_id: int, photo_id: int, binding_id: int) -> bool:
    from ..models.semantic_index import PhotoObjectPersonBinding

    row = (
        db.query(PhotoObjectPersonBinding)
        .filter(
            PhotoObjectPersonBinding.id == int(binding_id),
            PhotoObjectPersonBinding.project_id == project_id,
            PhotoObjectPersonBinding.photo_id == photo_id,
            PhotoObjectPersonBinding.created_by == BINDING_CREATED_BY_USER,
        )
        .first()
    )
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


# ── Evidence-side resolution ─────────────────────────────────────────────────

#: Identity evidence strengths taken from people_assignment_constants.
_VERIFIED_IDENTITY_STATUSES: Tuple[str, ...] = ("human_confirmed", "human_corrected")
_PROBABLE_IDENTITY_STATUSES: Tuple[str, ...] = ("auto_assigned",)

LEVEL_VERIFIED = "verified"
LEVEL_PROBABLE = "probable"
LEVEL_NONE = "none"


@dataclass(frozen=True)
class PersonObject:
    """A visual object linked to a person through a face."""

    person_id: int
    face_detection_id: int
    object_id: str
    binding_status: str
    assignment_status: str

    @property
    def level(self) -> str:
        if self.binding_status == BINDING_STATUS_VERIFIED and self.assignment_status in _VERIFIED_IDENTITY_STATUSES:
            return LEVEL_VERIFIED
        return LEVEL_PROBABLE


def resolve_person_objects(
    db: Any,
    *,
    project_id: int,
    photo_id: int,
    analysis: Any,
    person_ids: Optional[Iterable[int]] = None,
) -> Dict[int, List[PersonObject]]:
    """Objects of a photo that are linked to real persons, per person id.

    A link counts only when the binding refers to the current analysis revision
    and the object still exists in the payload; the person identity comes from
    ``person_face_assignments`` (human-confirmed = verified, auto = probable).
    """
    from ..models.face import PersonFaceAssignment
    from ..models.semantic_index import PhotoObjectPersonBinding

    payload = _payload_of(analysis)
    if payload is None:
        return {}
    revision = int(getattr(analysis, "analysis_revision", 0) or 0)
    object_ids = {str(_get(item, "id")) for item in person_objects(payload)}
    bindings = [
        row
        for row in list_bindings(db, project_id=project_id, photo_id=photo_id)
        if int(row.analysis_revision or 0) == revision
        and row.object_id in object_ids
        and row.binding_status in (BINDING_STATUS_VERIFIED, BINDING_STATUS_PROBABLE)
    ]
    if not bindings:
        return {}
    wanted = set(int(person_id) for person_id in person_ids) if person_ids is not None else None
    assignments = (
        db.query(PersonFaceAssignment)
        .filter(
            PersonFaceAssignment.project_id == project_id,
            PersonFaceAssignment.face_detection_id.in_([row.face_detection_id for row in bindings]),
            PersonFaceAssignment.assignment_status.in_(_VERIFIED_IDENTITY_STATUSES + _PROBABLE_IDENTITY_STATUSES),
        )
        .all()
    )
    assignment_by_face: Dict[int, List[PersonFaceAssignment]] = {}
    for assignment in assignments:
        if wanted is None or int(assignment.person_id) in wanted:
            assignment_by_face.setdefault(int(assignment.face_detection_id), []).append(assignment)

    result: Dict[int, List[PersonObject]] = {}
    for row in bindings:
        for assignment in assignment_by_face.get(int(row.face_detection_id), []):
            person_id = int(assignment.person_id)
            candidates = result.setdefault(person_id, [])
            candidate = PersonObject(
                person_id=person_id,
                face_detection_id=int(row.face_detection_id),
                object_id=str(row.object_id),
                binding_status=str(row.binding_status),
                assignment_status=str(assignment.assignment_status),
            )
            # The same object/face pair may carry an automatic and a confirmed
            # row: keep the strongest link, never two.
            existing = [item for item in candidates if item.object_id == candidate.object_id]
            if existing:
                if candidate.level == LEVEL_VERIFIED and existing[0].level != LEVEL_VERIFIED:
                    candidates[candidates.index(existing[0])] = candidate
                continue
            candidates.append(candidate)
    return result
