"""Lexical recall: literal text in OCR and file names.

The retriever only produces candidates. Whether the text is really there is
decided per candidate by the evidence engine (OCR on the photo side, file
names by the fact evaluator).
"""
from __future__ import annotations

from typing import List, Optional, Sequence

from sqlalchemy.sql import Select
from sqlalchemy.orm import Session

from .....models.ai import PhotoAIAnalysis
from .....models.photo import Photo
from .....photo_understanding.retrieval import RetrievalHit
from ..contracts import TextCondition
from ..grounding.geographic import escape_like


def lexical_targets(condition: TextCondition) -> Sequence[str]:
    """Which indexes a text condition reads. ``any`` reads both."""
    if condition.target == "file_name":
        return ("file_name",)
    if condition.target == "ocr":
        return ("ocr_text",)
    return ("ocr_text", "file_name")


def lexical_recall(
    db: Session,
    *,
    project_id: int,
    condition: TextCondition,
    limit: int,
    allowed_photo_ids: Optional[Sequence[int]] = None,
    folder_subquery: Optional[Select] = None,
) -> List[RetrievalHit]:
    """Photos whose stored text contains the literal.

    An empty literal retrieves nothing. LIKE wildcards in the literal are
    escaped so the text is matched literally. Without a scope the OCR query
    stays on the analysis table alone (project isolation is its own column).
    """
    needle = str(condition.text or "").strip()
    if not needle or limit <= 0:
        return []
    pattern = f"%{escape_like(needle)}%"
    scoped = allowed_photo_ids is not None or folder_subquery is not None
    photo_scope = [Photo.project_id == int(project_id), Photo.deleted_at.is_(None)]
    if allowed_photo_ids is not None:
        if not allowed_photo_ids:
            return []
        photo_scope.append(Photo.id.in_([int(value) for value in allowed_photo_ids]))
    if folder_subquery is not None:
        photo_scope.append(Photo.id.in_(folder_subquery))

    hits: List[RetrievalHit] = []
    targets = lexical_targets(condition)
    if "file_name" in targets:
        rows = (
            db.query(Photo.id)
            .filter(*photo_scope, Photo.file_name.ilike(pattern, escape="\\"))
            .order_by(Photo.id.desc())
            .limit(int(limit))
            .all()
        )
        for rank, (photo_id,) in enumerate(rows, start=1):
            hits.append(
                RetrievalHit(int(photo_id), condition.id, "file_name", None, rank, {"text": needle})
            )
    if "ocr_text" in targets:
        contains = PhotoAIAnalysis.ocr_text.ilike(pattern, escape="\\")
        if scoped:
            query = (
                db.query(PhotoAIAnalysis.photo_id)
                .join(
                    Photo,
                    (Photo.id == PhotoAIAnalysis.photo_id)
                    & (Photo.project_id == PhotoAIAnalysis.project_id),
                )
                .filter(*photo_scope, contains)
            )
        else:
            query = db.query(PhotoAIAnalysis.photo_id).filter(
                PhotoAIAnalysis.project_id == int(project_id), contains
            )
        rows = query.order_by(PhotoAIAnalysis.photo_id.desc()).limit(int(limit)).all()
        for rank, (photo_id,) in enumerate(rows, start=1):
            hits.append(
                RetrievalHit(int(photo_id), condition.id, "ocr_text", None, rank, {"text": needle})
            )
    return hits


__all__ = ["lexical_recall", "lexical_targets"]
