"""Shape a V3 outcome for the search API.

The item shape stays compatible with the V2 response so existing clients keep
working; V3 adds the result group, a per-item condition summary and the query
interpretation. Items are ordered *matched first, then partial*, so a page
never repeats or skips a candidate and an old client still sees everything.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from ....models.ai import PhotoAIAnalysis
from ....models.face import FaceDetection
from ....models.photo import Photo
from .contracts import EntityCondition, SemanticCondition
from .contracts import QueryPlanV3
from .evidence import GROUP_MATCHED, GROUP_PARTIAL, PhotoEvaluation
from .evidence.boolean_logic import TriState, leaf_outcomes
from .evidence.evaluator import by_group

SEARCH_VERSION = "v3"
#: V2 clients fold or hide results by evidence level; these two values keep
#: every V3 result visible. They carry no V2 meaning.
COMPAT_EVIDENCE_LEVEL = {GROUP_MATCHED: "A", GROUP_PARTIAL: "B"}


def paginate(ordered_ids: Sequence[int], page: int, page_size: int) -> Tuple[int, List[int]]:
    total = len(ordered_ids)
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 50), 500))
    start = (page - 1) * page_size
    return total, list(ordered_ids[start : start + page_size])


def _load_rows(db: Session, project_id: int, ids: Sequence[int]) -> Tuple[Dict[int, Any], Dict[int, int]]:
    if not ids:
        return {}, {}
    rows = (
        db.query(Photo, PhotoAIAnalysis)
        .outerjoin(
            PhotoAIAnalysis,
            (PhotoAIAnalysis.photo_id == Photo.id) & (PhotoAIAnalysis.project_id == Photo.project_id),
        )
        .filter(Photo.id.in_([int(value) for value in ids]), Photo.project_id == project_id, Photo.deleted_at.is_(None))
        .all()
    )
    by_id = {int(photo.id): (photo, analysis) for photo, analysis in rows}
    face_counts = {
        int(photo_id): int(count)
        for photo_id, count in (
            db.query(FaceDetection.photo_id, func.count(FaceDetection.id))
            .filter(
                FaceDetection.project_id == project_id,
                FaceDetection.photo_id.in_([int(value) for value in ids]),
                FaceDetection.status != "failed",
            )
            .group_by(FaceDetection.photo_id)
            .all()
        )
    }
    return by_id, face_counts


def _condition_summary(evaluation: PhotoEvaluation, plan: QueryPlanV3) -> Dict[str, Any]:
    status_of = lambda condition_id: (  # noqa: E731
        evaluation.evidence[condition_id].status if condition_id in evaluation.evidence else None
    )
    matched, unknown, conflict = [], [], []
    for leaf in leaf_outcomes(plan.expression, status_of):
        if leaf.state == TriState.TRUE:
            matched.append(leaf.condition_id)
        elif leaf.state == TriState.FALSE:
            conflict.append(leaf.condition_id)
        else:
            unknown.append(leaf.condition_id)
    for condition_id in evaluation.matched_preferences:
        if condition_id not in matched:
            matched.append(condition_id)
    return {"matched": matched, "unknown": unknown, "conflict": conflict}


def _matched_labels(evaluation: PhotoEvaluation, plan: QueryPlanV3, grounded: Any) -> List[Dict[str, Any]]:
    """Concepts and entities of this photo that satisfy a condition."""
    labels: List[Dict[str, Any]] = []
    for condition in plan.conditions:
        evidence = evaluation.evidence.get(condition.id)
        if evidence is None or evidence.status != "matched":
            continue
        wanted = condition.id in evaluation.positive_leaves or condition.id in evaluation.matched_preferences
        if not wanted:
            continue
        if isinstance(condition, SemanticCondition):
            labels.append({"id": condition.id, "text": condition.concept, "kind": "semantic", "facet": condition.facet})
        elif isinstance(condition, EntityCondition):
            # the bound name (from the face assignment) reads better than the reference
            names = [source.value for source in evidence.sources if source.value]
            labels.append({"id": condition.id, "text": names[0] if names else condition.reference, "kind": condition.entity_type})
    return labels


def _matched_people(evaluation: PhotoEvaluation, plan: QueryPlanV3) -> List[Dict[str, Any]]:
    people: List[Dict[str, Any]] = []
    seen: Set[int] = set()
    for condition in plan.conditions:
        if not isinstance(condition, EntityCondition) or condition.entity_type != "person":
            continue
        evidence = evaluation.evidence.get(condition.id)
        if evidence is None or evidence.status != "matched":
            continue
        for source in evidence.sources:
            detail = dict(source.detail or {})
            person_id = detail.get("person_id")
            if person_id is None or int(person_id) in seen:
                continue
            seen.add(int(person_id))
            people.append(
                {
                    "person_id": int(person_id),
                    "display_name": source.value or "",
                    "assignment_status": detail.get("assignment_status"),
                    "confidence": detail.get("confidence"),
                    "face_detection_id": detail.get("face_detection_id"),
                }
            )
    return people


def build_items(
    db: Session,
    outcome: Any,
    ids: Sequence[int],
    *,
    debug: bool = False,
) -> List[Dict[str, Any]]:
    project_id = outcome.project_id
    plan = outcome.plan
    by_id, face_counts = _load_rows(db, project_id, ids)
    evaluations = {item.photo_id: item for item in outcome.evaluations}
    items: List[Dict[str, Any]] = []
    for photo_id in ids:
        pair = by_id.get(int(photo_id))
        evaluation = evaluations.get(int(photo_id))
        breakdown = outcome.breakdowns.get(int(photo_id))
        if pair is None or evaluation is None:
            continue
        photo, analysis = pair
        version = int(photo.updated_at.timestamp()) if photo.updated_at else 0
        item: Dict[str, Any] = {
            "photo_id": photo.id,
            "file_name": photo.file_name,
            "thumbnail_url": f"/api/projects/{project_id}/photos/{photo.id}/thumbnail?v={version}",
            "updated_at": photo.updated_at,
            "taken_at": photo.taken_at,
            "width": photo.width,
            "height": photo.height,
            "caption": analysis.caption if analysis else None,
            "matched_tags": [label["text"] for label in _matched_labels(evaluation, plan, outcome.grounded)],
            "score": round(float(breakdown.score if breakdown else 0.0), 6),
            "camera_make": photo.camera_make,
            "camera_model": photo.camera_model,
            "lens_model": photo.lens_model,
            "focal_length": photo.focal_length,
            "aperture": photo.aperture,
            "exposure_time": photo.exposure_time,
            "iso": photo.iso,
            "gps_latitude": photo.gps_latitude,
            "gps_longitude": photo.gps_longitude,
            "country_name": photo.country_name,
            "admin1": photo.admin1,
            "admin2": photo.admin2,
            "city": photo.city,
            "district": photo.district,
            "formatted_address": photo.formatted_address,
            "face_count": face_counts.get(photo.id, 0),
            "evidence_level": COMPAT_EVIDENCE_LEVEL.get(evaluation.group, "B"),
            "matched_people": _matched_people(evaluation, plan),
            # V3 fields
            "search_version": SEARCH_VERSION,
            "match_group": evaluation.group,
            "conditions": _condition_summary(evaluation, plan),
            "matched_conditions": _matched_labels(evaluation, plan, outcome.grounded),
        }
        if debug:
            item["evidence"] = {
                condition_id: record.to_dict() for condition_id, record in evaluation.evidence.items()
            }
            item["rank_breakdown"] = breakdown.to_dict() if breakdown else None
            item["evaluation_reason"] = evaluation.reason
        items.append(item)
    return items


def build_response(
    db: Session,
    outcome: Any,
    *,
    page: int = 1,
    page_size: int = 50,
    debug_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ordered = list(outcome.matched_ids) + list(outcome.partial_ids)
    exact_total = outcome.execution.stats.exact_total
    if exact_total is not None:
        # R11: SQL counted the whole answer and the engine read this page only.
        total, page_ids = int(exact_total), ordered
    else:
        total, page_ids = paginate(ordered, page, page_size)
    items = build_items(db, outcome, page_ids, debug=debug_payload is not None)
    return {
        "query": outcome.query,
        "total": total,
        "page": max(1, int(page or 1)),
        "page_size": max(1, min(int(page_size or 50), 500)),
        "items": items,
        "search_version": SEARCH_VERSION,
        "search_status": outcome.search_status,
        "matched_count": int(exact_total) if exact_total is not None else len(outcome.matched_ids),
        "partial_match_count": len(outcome.partial_ids),
        "counts_exact": bool(outcome.counts_exact),
        "partial_count_exact": False,
        "partial_results": [item for item in items if item["match_group"] == GROUP_PARTIAL],
        "warnings": list(outcome.warnings),
        "interpretation": outcome.interpretation,
        "debug": debug_payload,
    }


def group_counts(outcome: Any) -> Dict[str, int]:
    evaluations = list(outcome.evaluations)
    return {
        "matched": len(by_group(evaluations, GROUP_MATCHED)),
        "partial_match": len(by_group(evaluations, GROUP_PARTIAL)),
    }


__all__ = [
    "SEARCH_VERSION",
    "build_items",
    "build_response",
    "group_counts",
    "paginate",
]
