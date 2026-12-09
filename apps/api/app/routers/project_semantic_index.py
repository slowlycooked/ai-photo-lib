from __future__ import annotations

"""Semantic index + Photo Understanding V3 routes (project-scoped).

* ``GET  /projects/{id}/semantic-index/status`` — index coverage (member).
* ``GET/PUT /projects/{id}/semantic-index/understanding-settings`` — per-project
  V3 switch for *new* analyses (manager). Never triggers a re-analysis.
* ``POST /projects/{id}/semantic-index/evidence-preview`` — read-only check of
  per-condition recall + evidence for raw plan conditions (manager).
* ``GET/PUT/DELETE /projects/{id}/photos/{photo_id}/object-bindings`` — human
  confirmation of object↔person bindings (manager).
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..api.deps import require_project, require_project_manager, require_project_photo
from ..database import get_db
from ..models.photo import Photo
from ..models.project import Project
from ..schemas.semantic_index import (
    EvidencePreviewRequest,
    EvidencePreviewResponse,
    ObjectBindingConfirmRequest,
    ObjectBindingListResponse,
    ObjectBindingResponse,
    SemanticIndexStatusResponse,
    UnderstandingSettingsResponse,
    UnderstandingSettingsUpdate,
)
from ..photo_understanding.grounding import GroundingUnavailableError
from ..services.embedding_client import EmbeddingRequestError
from ..services.semantic_index_app_service import (
    PhotoUnderstandingNotAvailableError,
    SemanticIndexAppService,
)

router = APIRouter(prefix="/projects", tags=["projects-semantic-index"])


@router.get(
    "/{project_id}/semantic-index/status",
    response_model=SemanticIndexStatusResponse,
    summary="Semantic index coverage of a project",
)
def get_semantic_index_status(
    project_id: int,
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    return SemanticIndexAppService(db).get_status(project_id)


@router.get(
    "/{project_id}/semantic-index/understanding-settings",
    response_model=UnderstandingSettingsResponse,
    summary="Which photo understanding contract new analyses use",
)
def get_understanding_settings(
    project_id: int,
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    return SemanticIndexAppService(db).get_understanding_settings(project_id)


@router.put(
    "/{project_id}/semantic-index/understanding-settings",
    response_model=UnderstandingSettingsResponse,
    summary="Switch the photo understanding contract for new analyses (no re-analysis)",
)
def update_understanding_settings(
    project_id: int,
    body: UnderstandingSettingsUpdate,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Applies to photos analyzed afterwards; existing analyses are untouched."""
    return SemanticIndexAppService(db).update_understanding_settings(project_id, body)


@router.post(
    "/{project_id}/semantic-index/evidence-preview",
    response_model=EvidencePreviewResponse,
    summary="Preview per-condition recall and evidence (read-only)",
)
def preview_evidence(
    project_id: int,
    body: EvidencePreviewRequest,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    try:
        return SemanticIndexAppService(db).evidence_preview(project_id, body)
    except RuntimeError as exc:
        # Unconfigured embedding settings and embedding transport errors carry
        # an actionable message; never leak endpoints or keys.
        detail = str(exc)
        if isinstance(exc, EmbeddingRequestError):
            raise HTTPException(status_code=502, detail=f"Embedding service error: {detail}") from exc
        raise HTTPException(status_code=422, detail=detail) from exc


@router.get(
    "/{project_id}/photos/{photo_id}/object-bindings",
    response_model=ObjectBindingListResponse,
    summary="Object↔person bindings of a photo",
)
def list_object_bindings(
    project_id: int,
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    return SemanticIndexAppService(db).list_object_bindings(project_id, photo.id)


@router.put(
    "/{project_id}/photos/{photo_id}/object-bindings",
    response_model=ObjectBindingResponse,
    summary="Confirm that a visual object is a detected face (verified binding)",
)
def confirm_object_binding(
    project_id: int,
    photo_id: int,
    body: ObjectBindingConfirmRequest,
    photo: Photo = Depends(require_project_photo),
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    try:
        return SemanticIndexAppService(db).confirm_object_binding(project_id, photo_id, body)
    except (PhotoUnderstandingNotAvailableError, GroundingUnavailableError) as exc:
        # No V3 analysis / unknown object id / face not in this photo.
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete(
    "/{project_id}/photos/{photo_id}/object-bindings/{binding_id}",
    summary="Remove a user-confirmed object↔person binding",
)
def delete_object_binding(
    project_id: int,
    photo_id: int,
    binding_id: int,
    photo: Photo = Depends(require_project_photo),
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    removed = SemanticIndexAppService(db).delete_object_binding(project_id, photo_id, binding_id)
    if not removed:
        raise HTTPException(status_code=404, detail="User-confirmed binding not found")
    return {"deleted": True, "binding_id": binding_id}
