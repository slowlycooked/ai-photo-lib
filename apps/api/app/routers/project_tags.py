from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..api.deps import require_project
from ..config import settings
from ..database import get_db
from ..models.project import Project
from ..schemas.tags import TagsResponse
from ..services.project_tag_counts_service import (
    TagCountsBackgroundRefresher,
    get_tag_count_state,
    is_never_built,
    is_stale,
    load_top_tag_counts,
    rebuild_project_tag_counts,
)

router = APIRouter(prefix="/projects", tags=["projects-tags"])

TAG_COUNT_LIMIT = 100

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
