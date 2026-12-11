from __future__ import annotations

from datetime import date
import logging
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from ..api.deps import require_project, require_project_manager, require_project_photo
from ..database import get_db
from ..models.photo import Photo
from ..models.project import Project
from ..schemas.ai import AIAnalysisResponse
from ..schemas.photo import (
    PhotoBatchDeleteRequest,
    PhotoBatchDeleteResponse,
    PhotoDeleteResponse,
    PhotoDetailResponse,
    PhotoListResponse,
    PhotoLocationResponse,
)
from ..services.photo_cleanup_app_service import PhotoCleanupAppService
from ..services.project_photo_asset_service import (
    PhotoBytesAsset,
    PhotoFileAsset,
    PhotoPathOwnershipError,
    PhotoPreviewConversionError,
    ProjectPhotoAssetService,
)
from ..services.project_photos_query_service import (
    PhotoCursorError,
    ProjectPhotosQueryService,
)

router = APIRouter(prefix="/projects", tags=["projects-photos"])
logger = logging.getLogger(__name__)


def _photo_file_response(asset: PhotoFileAsset, *, label: str) -> Response:
    path = Path(asset.path)
    try:
        with path.open("rb"):
            pass
    except PermissionError as exc:
        logger.warning("%s_not_readable path=%s error=%s", label, path, exc)
        raise HTTPException(status_code=403, detail=f"{label} file is not readable") from exc
    except OSError as exc:
        logger.warning("%s_read_failed path=%s error=%s", label, path, exc)
        raise HTTPException(status_code=404, detail=f"{label} file not found") from exc
    return FileResponse(
        path=path,
        media_type=asset.media_type,
        filename=asset.filename,
        headers=asset.headers,
    )


@router.get("/{project_id}/photos", response_model=PhotoListResponse)
def list_project_photos(
    project_id: int,
    page: int = 1,
    page_size: int = Query(50, ge=1, le=100),
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    folder_id: Optional[int] = None,
    folder_scope: str = "subtree",
    pagination: Literal["offset", "cursor"] = "offset",
    cursor: Optional[str] = None,
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    """List photos with legacy offset or filter-bound opaque cursor pagination."""
    if cursor and pagination != "cursor":
        raise HTTPException(status_code=422, detail="cursor requires pagination=cursor")
    if pagination == "cursor":
        try:
            result = ProjectPhotosQueryService(db).list_photos_cursor(
                project_id=project_id,
                cursor=cursor,
                page_size=page_size,
                date_from=date_from,
                date_to=date_to,
                folder_id=folder_id,
                folder_scope=folder_scope,
            )
        except PhotoCursorError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return PhotoListResponse(
            total=result.total,
            page=result.page,
            page_size=result.page_size,
            items=result.items,
            next_cursor=result.next_cursor,
            has_more=result.has_more,
        )

    total, photos = ProjectPhotosQueryService(db).list_photos(
        project_id=project_id,
        page=page,
        page_size=page_size,
        date_from=date_from,
        date_to=date_to,
        folder_id=folder_id,
        folder_scope=folder_scope,
    )
    page_size = max(1, min(page_size, 100))
    return PhotoListResponse(total=total, page=page, page_size=page_size, items=photos)


@router.get("/{project_id}/photos/timeline")
def get_project_timeline(
    project_id: int,
    folder_id: Optional[int] = None,
    folder_scope: str = "subtree",
    project: Project = Depends(require_project),
    db: Session = Depends(get_db),
):
    """Return monthly photo count timeline for a specific project."""
    items = ProjectPhotosQueryService(db).timeline(
        project_id=project_id,
        folder_id=folder_id,
        folder_scope=folder_scope,
    )
    return {"items": items}


@router.get(
    "/{project_id}/photos/{photo_id}/location",
    response_model=PhotoLocationResponse,
)
def locate_project_photo(
    page_size: int = Query(50, ge=1, le=100),
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    """Return the photo's page in its original in-app folder view."""
    return ProjectPhotosQueryService(db).locate_photo(photo, page_size=page_size)


@router.get("/{project_id}/photos/{photo_id}", response_model=PhotoDetailResponse)
def get_project_photo(
    photo: Photo = Depends(require_project_photo),
):
    """Return a single photo within project scope."""
    return photo


@router.get("/{project_id}/photos/{photo_id}/thumbnail")
def get_project_photo_thumbnail(
    size: Optional[int] = None,
    project: Project = Depends(require_project),
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    """Serve or generate the thumbnail for a photo."""
    if size is not None and size not in (160, 320, 640, 1280):
        raise HTTPException(
            status_code=422,
            detail="size must be one of 160, 320, 640, 1280",
        )
    try:
        asset = ProjectPhotoAssetService(db).get_thumbnail_asset(
            project=project,
            photo=photo,
            size=size,
        )
    except PhotoPathOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # FileResponse opens and streams the file after this handler returns.
    # Release the SQLAlchemy connection before potentially slow NAS I/O so a
    # page full of thumbnails cannot exhaust the connection pool.
    db.close()
    return _photo_file_response(asset, label="Thumbnail")


@router.get("/{project_id}/photos/{photo_id}/original")
def get_project_photo_original(
    project: Project = Depends(require_project),
    photo: Photo = Depends(require_project_photo),
):
    """Download the original file for a photo, scoped to its project."""
    try:
        asset = ProjectPhotoAssetService().get_original_asset(project=project, photo=photo)
    except PhotoPathOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _photo_file_response(asset, label="Original")


@router.get("/{project_id}/photos/{photo_id}/preview")
def get_project_photo_preview(
    project: Project = Depends(require_project),
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    """Serve a browser-displayable version of the photo inline (no attachment).

    * JPEG/PNG/WebP/GIF/AVIF: returned as-is with inline Content-Disposition.
    * HEIC/HEIF and other non-web formats: served from a cached JPEG
      derivative under the project's NAS ``derivatives/`` directory,
      generated on first view.
    """
    try:
        asset = ProjectPhotoAssetService(db).get_preview_asset(project=project, photo=photo)
    except PhotoPathOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PhotoPreviewConversionError as exc:
        status_code = 422 if str(exc) == "Image too large for preview" else 500
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    # FileResponse streams after this handler returns; release the DB
    # connection before potentially slow NAS I/O.
    if isinstance(asset, PhotoFileAsset):
        db.close()

    if isinstance(asset, PhotoBytesAsset):
        return Response(
            content=asset.content,
            media_type=asset.media_type,
            headers=asset.headers,
        )

    return _photo_file_response(asset, label="Preview")


@router.get("/{project_id}/photos/{photo_id}/ai", response_model=AIAnalysisResponse)
def get_project_photo_ai(
    project_id: int,
    photo_id: int,
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    """Return the latest AI analysis for a photo within project scope."""
    analysis = ProjectPhotosQueryService(db).get_latest_ai_analysis(
        project_id=project_id,
        photo_id=photo_id,
    )
    if not analysis:
        raise HTTPException(status_code=404, detail="No AI analysis found for this photo")
    return analysis


@router.delete("/{project_id}/photos/{photo_id}", response_model=PhotoDeleteResponse)
def delete_project_photo(
    project_id: int,
    delete_original: bool = Query(False),
    _project: Project = Depends(require_project_manager),
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    """Delete a project photo record and cleanup thumbnail.

    Original file deletion is opt-in through ``delete_original=true``. When
    requested, the app writes a NAS-side trash manifest instead of deleting the
    original directly.
    """
    service = PhotoCleanupAppService(db)
    try:
        result = service.delete_photo_record(
            project_id=project_id,
            photo=photo,
            delete_original=delete_original,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Original file not found on disk")
    except PermissionError:
        raise HTTPException(status_code=403, detail="No permission to write original trash manifest")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to record original trash request: {exc}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Photo project mismatch")

    return PhotoDeleteResponse(
        project_id=result.project_id,
        photo_id=result.photo_id,
        deleted_thumbnail=result.deleted_thumbnail,
        deleted_original=result.deleted_original,
        queued_original_for_trash=result.queued_original_for_trash,
        message="Photo record deleted",
    )


@router.post("/{project_id}/photos/batch-delete", response_model=PhotoBatchDeleteResponse)
def batch_delete_project_photos(
    project_id: int,
    payload: PhotoBatchDeleteRequest,
    _project: Project = Depends(require_project_manager),
    db: Session = Depends(get_db),
):
    """Delete selected project photo records and optionally queue originals for NAS trash."""
    service = PhotoCleanupAppService(db)
    try:
        result = service.delete_photo_records_batch(
            project_id=project_id,
            photo_ids=payload.photo_ids,
            delete_original=payload.delete_original,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Original file not found on disk")
    except PermissionError:
        raise HTTPException(status_code=403, detail="No permission to write original trash manifest")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to record original trash request: {exc}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Photo project mismatch")

    return PhotoBatchDeleteResponse(
        project_id=result.project_id,
        requested_count=result.requested_count,
        deleted_count=result.deleted_count,
        deleted_photo_ids=result.deleted_photo_ids,
        not_found_photo_ids=result.not_found_photo_ids,
        deleted_thumbnail_count=result.deleted_thumbnail_count,
        deleted_original_count=result.deleted_original_count,
        queued_original_for_trash_count=result.queued_original_for_trash_count,
        message="Batch photo deletion completed",
    )


@router.post("/{project_id}/photos/{photo_id}/delete", response_model=PhotoDeleteResponse)
def delete_project_photo_compat(
    project_id: int,
    delete_original: bool = Query(False),
    _project: Project = Depends(require_project_manager),
    photo: Photo = Depends(require_project_photo),
    db: Session = Depends(get_db),
):
    """Compatibility alias for photo deletion when DELETE is unavailable."""
    return delete_project_photo(
        project_id=project_id,
        delete_original=delete_original,
        _project=_project,
        photo=photo,
        db=db,
    )
