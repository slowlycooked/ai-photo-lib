from __future__ import annotations

import logging
from enum import Enum

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..api.deps import get_db, require_project, require_project_manager
from ..models.project import Project
from ..schemas.scan import (
    ProjectScanScheduleResponse,
    ProjectScanScheduleUpdate,
    ScanStateResetResponse,
    ScanStateResponse,
    ScanStatus,
)
from ..services.project_task_service import (
    SCAN_TASK_TYPES,
    TASK_TYPE_LIBRARY_REINDEX,
    TASK_TYPE_LIBRARY_SCAN,
    build_scan_status,
    enqueue_scan_task,
    get_active_scan_task,
    get_latest_scan_task,
    request_project_task_cancel,
)
from ..services.project_scan_runtime_service import validate_project_library_paths
from ..services.project_library_service import get_project_library_paths
from ..services.scan_schedule_service import ScanScheduleService
from ..services.scan_state_service import (
    describe_project_scan_state,
    reset_project_scan_state,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects-scan"])


class _ScanMode(str, Enum):
    auto = "auto"
    incremental = "incremental"
    full = "full"


class _ReindexScope(str, Enum):
    all = "all"
    missing_metadata = "missing_metadata"
    missing_location = "missing_location"


@router.post("/{project_id}/scan/start")
def start_project_scan(
    rebuild: bool = False,
    mode: _ScanMode = _ScanMode.auto,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Queue a project library scan for the worker to execute.

    ``mode=auto`` lets the worker decide per library root (incremental unless a
    safety rule or — for scheduled scans — the periodic full walk applies);
    ``mode=full`` forces a full walk without touching the index; ``rebuild=true``
    wipes the index first and implies a full walk.
    """
    library_errors = validate_project_library_paths(
        get_project_library_paths(db, project)
    )
    if library_errors:
        raise HTTPException(status_code=422, detail="; ".join(library_errors))

    project_id = project.id
    if rebuild:
        request_params = {"rebuild": True, "trigger": "manual"}
    else:
        request_params = {"mode": mode.value, "trigger": "manual"}
    result = enqueue_scan_task(
        db,
        project_id=project_id,
        task_type=TASK_TYPE_LIBRARY_SCAN,
        request_params=request_params,
    )
    return {
        "message": "Scan queued" if result.created else "Scan already in progress",
        "status": build_scan_status(result.task),
    }


@router.get("/{project_id}/scan/status", response_model=ScanStatus)
def get_project_scan_status(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    """Return the current persisted scan/reindex task state for a project."""
    active_task = get_active_scan_task(db, project.id)
    if active_task is not None:
        return build_scan_status(active_task)
    return build_scan_status(get_latest_scan_task(db, project.id))


@router.post("/{project_id}/scan/cancel", response_model=ScanStatus)
def cancel_project_scan(
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Request cancellation for the active project scan/reindex task."""
    task = request_project_task_cancel(
        db,
        project_id=project.id,
        task_types=SCAN_TASK_TYPES,
    )
    if task is None:
        raise HTTPException(status_code=404, detail="No active scan/reindex task")
    return build_scan_status(task)


@router.get("/{project_id}/scan/state", response_model=ScanStateResponse)
def get_project_scan_state(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    """Return the per-library-root incremental-scan baseline and policy."""
    return describe_project_scan_state(db, project_id=project.id)


@router.post("/{project_id}/scan/state/reset", response_model=ScanStateResetResponse)
def reset_project_scan_state_endpoint(
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Forget the project's directory fingerprints and root states.

    The next scan rebuilds the baseline with a full walk. Use it to clear a
    sticky ``suspect`` flag after investigating, or to force a fresh baseline.
    """
    if get_active_scan_task(db, project.id) is not None:
        raise HTTPException(
            status_code=409,
            detail="Cannot reset scan state while a scan/reindex task is active",
        )
    deleted_rows = reset_project_scan_state(db, project_id=project.id)
    logger.info("scan_state_reset project_id=%s deleted_rows=%s", project.id, deleted_rows)
    return ScanStateResetResponse(project_id=project.id, deleted_rows=deleted_rows)


@router.get("/{project_id}/scan/schedule", response_model=ProjectScanScheduleResponse)
def get_project_scan_schedule(
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    """Return (and lazily create) the project's scheduled-scan settings."""
    return ScanScheduleService(db).get_or_create_settings(project.id)


@router.put("/{project_id}/scan/schedule", response_model=ProjectScanScheduleResponse)
def update_project_scan_schedule(
    body: ProjectScanScheduleUpdate,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Update the project's weekly scheduled-scan settings."""
    return ScanScheduleService(db).update_settings(project.id, body.model_dump())


@router.post("/{project_id}/scan/reindex")
def start_project_reindex(
    scope: _ReindexScope = _ReindexScope.missing_metadata,
    project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Queue a metadata reindex task for the worker to execute."""
    library_errors = validate_project_library_paths(
        get_project_library_paths(db, project)
    )
    if library_errors:
        raise HTTPException(status_code=422, detail="; ".join(library_errors))

    project_id = project.id
    result = enqueue_scan_task(
        db,
        project_id=project_id,
        task_type=TASK_TYPE_LIBRARY_REINDEX,
        request_params={"scope": scope.value},
    )
    return {
        "message": "Reindex queued" if result.created else "Scan/reindex already in progress",
        "status": build_scan_status(result.task),
    }
