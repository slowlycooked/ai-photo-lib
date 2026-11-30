"""Exact, project-scoped filename search without semantic recall."""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from ...models.photo import Photo
from ...services.folder_service import build_folder_photo_ids_subquery
from .types import SearchCandidate

# A filename query is a single, complete name with an extension. Deliberately
# reject spaces and path separators so descriptions such as "a photo.jpg on the
# beach" remain ordinary semantic searches.
_FILENAME_QUERY_RE = re.compile(r"^[^/\\\s]+\.[A-Za-z0-9]{1,16}$")


def is_exact_filename_query(query: str) -> bool:
    """Return whether *query* is a standalone filename, not a description."""
    value = query.strip()
    return len(value) <= 260 and _FILENAME_QUERY_RE.fullmatch(value) is not None


class FilenameExactRecallService:
    """Match the complete filename, case-insensitively, with no AI dependency."""

    def __init__(self, db: Session, project_id: int) -> None:
        self._db = db
        self._project_id = project_id

    def search(
        self,
        query: str,
        *,
        folder_id: Optional[int] = None,
        folder_scope: str = "subtree",
        constrained_photo_ids: Optional[set[int]] = None,
    ) -> list[SearchCandidate]:
        file_name = query.strip()
        if not is_exact_filename_query(file_name):
            return []

        base_query = self._db.query(Photo.id, Photo.file_name).filter(
            Photo.project_id == self._project_id,
            Photo.deleted_at.is_(None),
            func.lower(Photo.file_name) == file_name.casefold(),
        )
        if folder_id is not None:
            folder_photo_subquery = build_folder_photo_ids_subquery(
                self._db,
                project_id=self._project_id,
                folder_id=folder_id,
                folder_scope=folder_scope,
            )
            if folder_photo_subquery is not None:
                base_query = base_query.filter(Photo.id.in_(folder_photo_subquery))
        if constrained_photo_ids is not None:
            if not constrained_photo_ids:
                return []
            base_query = base_query.filter(Photo.id.in_(constrained_photo_ids))

        rows = base_query.order_by(
            Photo.taken_at.desc().nullslast(),
            Photo.created_at.desc(),
            Photo.id.desc(),
        ).all()
        return [
            SearchCandidate(
                photo_id=int(photo_id),
                keyword_score=1.0,
                evidence_level="A",
                match_source=["filename_exact"],
                keyword_explain={"file_name": [stored_file_name]},
            )
            for photo_id, stored_file_name in rows
        ]
