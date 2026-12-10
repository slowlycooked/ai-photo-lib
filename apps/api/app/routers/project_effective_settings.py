from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..api.deps import get_db, require_project_manager
from ..models.project import Project
from ..schemas.project_effective_settings import ProjectEffectiveSettingsResponse
from ..services.ai_model_snapshot_service import build_project_effective_settings

router = APIRouter(prefix="/projects", tags=["project-effective-settings"])


@router.get(
    "/{project_id}/settings/effective",
    response_model=ProjectEffectiveSettingsResponse,
)
def get_effective_project_settings(
    project_id: int,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
) -> ProjectEffectiveSettingsResponse:
    """Return the read-only AI model snapshot of a project with per-value sources.

    Nothing is written and no service is probed. Project managers and admins
    only: the snapshot names the endpoints and parameters of the project's
    model services. Credentials are never part of the response.
    """
    return ProjectEffectiveSettingsResponse.model_validate(
        build_project_effective_settings(db, project)
    )
