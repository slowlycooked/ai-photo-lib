from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..api.deps import require_project
from ..config import settings
from ..database import get_db
from ..models.project import Project
from ..schemas.tags import TagCategory, TagPageResponse, TagsResponse
from ..services.project_tag_counts_service import (
    TagCountsBackgroundRefresher,
    get_tag_count_state,
    is_never_built,
    is_stale,
    load_top_tag_counts,
    load_tag_counts_page,
    rebuild_project_tag_counts,
)

router = APIRouter(prefix="/projects", tags=["projects-tags"])

TAG_COUNT_LIMIT = 100
TAG_PAGE_SIZE_MAX = 200

# Counts are precomputed (see project_tag_counts_service). Stale projects are
# refreshed from a background thread, at most once per interval per project,
# while the request keeps serving the stored rows.
tag_counts_refresher = TagCountsBackgroundRefresher(
    min_interval_seconds=settings.tag_counts_rebuild_min_interval_seconds,
)


@router.get("/{project_id}/tags", response_model=TagsResponse)
def project_tags(
    project_id: int,
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    """Return per-category tag counts for a project.

    Serves ``project_tag_counts``. A project that has never been built is
    rebuilt inline (one-off, a few seconds on a large library); a stale project
    is rebuilt in the background while the stored rows are returned.
    """
    state = get_tag_count_state(db, project_id)
    if is_never_built(state):
        rebuild_project_tag_counts(db, project_id)
    elif is_stale(state):
        tag_counts_refresher.request_rebuild(project_id)

    groups = load_top_tag_counts(db, project_id, limit=TAG_COUNT_LIMIT)
    return TagsResponse(**groups)


@router.get("/{project_id}/tags/page", response_model=TagPageResponse)
def project_tags_page(
    project_id: int,
    category: TagCategory,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=TAG_PAGE_SIZE_MAX),
    q: Optional[str] = None,
    sort: Literal["count_desc", "tag_asc"] = "count_desc",
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
) -> TagPageResponse:
    """Server-paged tag browser; keeps the legacy aggregate endpoint unchanged."""
    state = get_tag_count_state(db, project_id)
    if is_never_built(state):
        rebuild_project_tag_counts(db, project_id)
    elif is_stale(state):
        tag_counts_refresher.request_rebuild(project_id)

    total, items = load_tag_counts_page(
        db,
        project_id,
        category=category,
        page=page,
        page_size=page_size,
        query=q,
        sort=sort,
    )
    return TagPageResponse(
        category=category,
        total=total,
        page=page,
        page_size=page_size,
        items=items,
    )
