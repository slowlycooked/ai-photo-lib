from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..api.deps import require_project, require_project_manager
from ..database import get_db
from ..models.project import Project
from ..schemas.pipeline import (
    BackfillCampaignCreateRequest,
    BackfillCampaignListResponse,
    BackfillCampaignResponse,
    BackfillCampaignStatusResponse,
    PipelineMetricsResponse,
    PipelineStatusResponse,
    SemanticIndexReconcileRequest,
    SemanticIndexReconcileResponse,
    SemanticIndexStatusResponse,
    WorkerConfigurationResponse,
)
from ..services.backfill_campaign_service import (
    BackfillCampaignDisabledError,
    BackfillCampaignNotFoundError,
    BackfillCampaignService,
)
from ..services.pipeline_monitoring_service import PipelineMonitoringService
from ..services.semantic_index_reconcile_service import SemanticIndexReconcileService

router = APIRouter(prefix="/projects", tags=["projects-ai-pipeline"])


@router.get("/{project_id}/ai/pipeline/status", response_model=PipelineStatusResponse)
def get_pipeline_status(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    return PipelineMonitoringService(db).get_status(project.id)


@router.get(
    "/{project_id}/ai/pipeline/metrics",
    response_model=PipelineMetricsResponse,
)
def get_pipeline_metrics(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
    window_hours: int = Query(default=24, ge=1, le=168),
):
    return PipelineMonitoringService(db).get_metrics(project.id, window_hours=window_hours)


@router.get(
    "/{project_id}/ai/pipeline/workers",
    response_model=WorkerConfigurationResponse,
)
def get_worker_configuration(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    return PipelineMonitoringService(db).worker_configuration()


@router.get(
    "/{project_id}/ai/index/status",
    response_model=SemanticIndexStatusResponse,
)
def get_index_status(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
    include_consistency: bool = Query(default=False, alias="include_consistency"),
):
    return SemanticIndexReconcileService(db).status(
        project.id,
        include_consistency=include_consistency,
    )


@router.post(
    "/{project_id}/ai/index/reconcile",
    response_model=SemanticIndexReconcileResponse,
)
def reconcile_semantic_index(
    body: SemanticIndexReconcileRequest,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    try:
        return SemanticIndexReconcileService(db).reconcile(
            project.id,
            scope=body.scope,
            limit=body.limit,
            dry_run=body.dry_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/{project_id}/ai/backfill/campaigns",
    response_model=BackfillCampaignListResponse,
)
def list_backfill_campaigns(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    service = BackfillCampaignService(db)
    return {"items": service.list(project.id, limit=limit, offset=offset)}


@router.post(
    "/{project_id}/ai/backfill/campaigns",
    response_model=BackfillCampaignResponse,
)
def create_backfill_campaign(
    body: BackfillCampaignCreateRequest,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    try:
        return BackfillCampaignService(db).create(
            project.id,
            name=body.name,
            scope=body.scope,
            photo_ids=body.photo_ids,
            config_snapshot=body.config_snapshot,
        )
    except BackfillCampaignDisabledError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/{project_id}/ai/backfill/campaigns/{campaign_id}",
    response_model=BackfillCampaignStatusResponse,
)
def get_backfill_campaign(
    campaign_id: int,
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    try:
        return BackfillCampaignService(db).status(project.id, campaign_id)
    except BackfillCampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _campaign_action(action, campaign_id: int, project: Project, db: Session):
    service = BackfillCampaignService(db)
    try:
        return action(service, project.id, campaign_id)
    except BackfillCampaignDisabledError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BackfillCampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/{project_id}/ai/backfill/campaigns/{campaign_id}/pause",
    response_model=BackfillCampaignResponse,
)
def pause_backfill_campaign(
    campaign_id: int,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    return _campaign_action(
        lambda service, project_id, id_: service.pause(project_id, id_),
        campaign_id,
        project,
        db,
    )


@router.post(
    "/{project_id}/ai/backfill/campaigns/{campaign_id}/resume",
    response_model=BackfillCampaignResponse,
)
def resume_backfill_campaign(
    campaign_id: int,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    return _campaign_action(
        lambda service, project_id, id_: service.resume(project_id, id_),
        campaign_id,
        project,
        db,
    )


@router.post(
    "/{project_id}/ai/backfill/campaigns/{campaign_id}/drain",
    response_model=BackfillCampaignResponse,
)
def drain_backfill_campaign(
    campaign_id: int,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    return _campaign_action(
        lambda service, project_id, id_: service.drain(project_id, id_),
        campaign_id,
        project,
        db,
    )


@router.post(
    "/{project_id}/ai/backfill/campaigns/{campaign_id}/cancel",
    response_model=BackfillCampaignResponse,
)
def cancel_backfill_campaign(
    campaign_id: int,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    return _campaign_action(
        lambda service, project_id, id_: service.cancel(project_id, id_),
        campaign_id,
        project,
        db,
    )


@router.post(
    "/{project_id}/ai/backfill/campaigns/{campaign_id}/retry",
    response_model=BackfillCampaignResponse,
)
def retry_backfill_campaign(
    campaign_id: int,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    return _campaign_action(
        lambda service, project_id, id_: service.retry_failed(project_id, id_),
        campaign_id,
        project,
        db,
    )
