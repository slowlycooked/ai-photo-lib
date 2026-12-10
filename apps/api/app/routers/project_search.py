from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..api.deps import get_current_user, get_db, require_project, require_project_manager
from ..models.project import Project
from ..schemas.search import SearchResponse
from ..services.search.result_cache import (
    get_project_search_cache_epoch,
    get_search_result_cache_stats,
)
from ..services.search.tag_filter import ALLOWED_TAG_FIELDS, tag_filter_photos
from ..services.search.v3_integration import search_with_engine
from ..services.self_person_service import self_person_resolver

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects-search"])


def _manager_or_none(
    project_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
) -> Optional[Project]:
    """The project when the caller is a manager, else None (no error).

    Used for opt-in features such as ``compare``; tests override this
    dependency directly.
    """
    try:
        return require_project_manager(project_id, db, current_user)
    except HTTPException:
        return None


@router.get("/{project_id}/search/cache-stats")
def project_search_cache_stats(
    project_id: int,
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    stats = get_search_result_cache_stats(project_id=project_id)
    stats["project_id"] = project_id
    stats["cache_epoch"] = get_project_search_cache_epoch(db, project_id)
    from ..services.search.v3_integration import v3_cache_stats

    stats["v3"] = v3_cache_stats()
    return stats


@router.get("/{project_id}/search", response_model=SearchResponse)
def project_search(
    project_id: int,
    q: str = "",
    page: int = 1,
    page_size: int = 50,
    mode: str = Query("auto", pattern="^(auto|keyword|vector|hybrid)$"),
    debug: bool = False,
    folder_id: Optional[int] = None,
    folder_scope: str = "subtree",
    filter: Optional[str] = Query(None, pattern="^(tag)$"),
    tag_field: Optional[str] = None,
    tag_value: Optional[str] = None,
    face_count_min: Optional[int] = Query(default=None, ge=0),
    face_count_max: Optional[int] = Query(default=None, ge=0),
    has_review_pending: Optional[bool] = None,
    has_unnamed_people: Optional[bool] = None,
    engine: Optional[str] = Query(None, pattern="^(v2|v3)$", description="Override the project's search engine for this request"),
    compare: bool = Query(False, description="Also run the other engine and attach a comparison to debug (project manager, debug=true)"),
    project: Project = Depends(require_project),
    manager: Optional[Project] = Depends(_manager_or_none),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Search photos within a specific project.

    When ``filter=tag`` is provided along with ``tag_field`` and ``tag_value``,
    exact tag-array filtering is used instead of keyword/vector search.
    This guarantees the result set matches the counts shown on the tags page.

    The search engine (V2 pipeline or V3 compositional engine) follows the
    project setting; ``engine`` overrides it for one request. An explicitly
    requested ``mode=keyword|vector`` always uses the V2 pipeline.
    """
    if filter == "tag":
        if not tag_field or not tag_value:
            raise HTTPException(
                status_code=422,
                detail="filter=tag requires both tag_field and tag_value",
            )
        if tag_field not in ALLOWED_TAG_FIELDS:
            raise HTTPException(
                status_code=422,
                detail=f"tag_field must be one of: {sorted(ALLOWED_TAG_FIELDS)}",
            )
        total, items, debug_payload = tag_filter_photos(
            db,
            project_id=project_id,
            tag_field=tag_field,
            tag_value=tag_value,
            folder_id=folder_id,
            folder_scope=folder_scope,
            page=page,
            page_size=page_size,
        )
        return SearchResponse(
            query=tag_value,
            total=total,
            page=page,
            page_size=page_size,
            items=items,
            debug=None,
        )

    if compare and manager is None:
        raise HTTPException(status_code=403, detail="Project manager role required for compare")
    if compare and not debug:
        raise HTTPException(status_code=422, detail="compare requires debug=true")

    result = search_with_engine(
        db,
        q,
        project_id=project_id,
        page=page,
        page_size=page_size,
        folder_id=folder_id,
        folder_scope=folder_scope,
        mode=mode,
        debug=debug,
        engine=engine,
        compare=compare,
        explicit_mode=mode in {"keyword", "vector"},
        face_count_min=face_count_min,
        face_count_max=face_count_max,
        has_review_pending=has_review_pending,
        has_unnamed_people=has_unnamed_people,
        self_person_resolver=self_person_resolver(db, current_user.username),
    )
    # V3: split matched vs partial when tristate data is present
    v3_active = any(item.get("plan_tristate") is not None for item in items)
    if v3_active:
        matched_items = [i for i in items if i.get("plan_tristate") != "unknown"]
        partial_items = [i for i in items if i.get("plan_tristate") == "unknown"]
        return SearchResponse(
            query=q,
            total=total,
            page=page,
            page_size=page_size,
            items=matched_items,
            debug=debug_payload,
            search_version="v3",
            matched_count=len(matched_items),
            partial_match_count=len(partial_items),
            partial_results=partial_items if partial_items else None,
        )
    return SearchResponse(
        query=q,
        total=result.total,
        page=page,
        page_size=page_size,
        items=result.items,
        debug=result.debug_payload,
        **result.extra,
    )
