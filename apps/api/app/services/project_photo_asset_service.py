from __future__ import annotations

import io
import hashlib
from dataclasses import dataclass
import os
from pathlib import Path
import uuid

from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from ..models.photo import Photo
from ..models.project import Project
from .derivative_service import (
    PREVIEW_JPEG_QUALITY,
    PREVIEW_MAX_EDGE,
    PREVIEW_MAX_SOURCE_PIXELS,
    DerivativeGenerationError,
    DerivativeService,
)
from .project_library_service import get_project_library_paths
from .preview_cache_cleanup import touch_preview_file
from .thumbnail import generate_thumbnail


@dataclass(frozen=True)
class PhotoFileAsset:
    path: str
    media_type: str
    headers: dict[str, str]
    filename: str | None = None


@dataclass(frozen=True)
class PhotoBytesAsset:
    content: bytes
    media_type: str
    headers: dict[str, str]


class PhotoPreviewConversionError(RuntimeError):
    pass


class PhotoPathOwnershipError(PermissionError):
    pass


def _ensure_path_within(path: str | None, root: str | None, label: str) -> str:
    if not path or not root:
        raise PhotoPathOwnershipError(f"{label} is outside the project path")

    resolved_path = Path(path).resolve()
    resolved_root = Path(root).resolve()
    try:
        resolved_path.relative_to(resolved_root)
    except ValueError as exc:
        raise PhotoPathOwnershipError(f"{label} is outside the project path") from exc
    return path


def _ensure_path_within_any_root(
    path: str | None, roots: list[str], label: str
) -> str:
    """Ownership check against multiple library roots: any match passes."""
    if not path or not roots:
        raise PhotoPathOwnershipError(f"{label} is outside the project path")

    resolved_path = Path(path).resolve()
    for root in roots:
        try:
            resolved_path.relative_to(Path(root).resolve())
            return path
        except ValueError:
            continue
    raise PhotoPathOwnershipError(f"{label} is outside the project path")


class ProjectPhotoAssetService:
    _INLINE_MIME = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
    _CONVERT_SUFFIXES = {".heic", ".heif"}
    # Geometry mirrors derivative_service so the no-DB fallback below produces
    # the same image the cached path would.
    _PREVIEW_MAX_EDGE = PREVIEW_MAX_EDGE
    _PREVIEW_MAX_SOURCE_PIXELS = PREVIEW_MAX_SOURCE_PIXELS
    _PREVIEW_JPEG_QUALITY = PREVIEW_JPEG_QUALITY

    def __init__(self, db: Session | None = None) -> None:
        self._db = db

    def _library_roots(self, project: Project) -> list[str]:
        if self._db is not None:
            paths = get_project_library_paths(self._db, project)
            if paths:
                return paths
        legacy = (project.photo_library_path or "").strip()
        return [legacy] if legacy else []

    def get_thumbnail_asset(
        self,
        *,
        project: Project,
        photo: Photo,
        size: int | None = None,
    ) -> PhotoFileAsset:
        original_path = _ensure_path_within_any_root(
            photo.file_path,
            self._library_roots(project),
            "Original file",
        )
        if not project.thumbnail_path:
            raise PhotoPathOwnershipError("Thumbnail root is outside the project path")
        if photo.thumbnail_path:
            _ensure_path_within(
                photo.thumbnail_path,
                project.thumbnail_path,
                "Thumbnail file",
            )

        if size is not None and photo.thumbnail_path and Path(photo.thumbnail_path).exists():
            return self._sized_thumbnail_asset(
                photo=photo,
                base_path=Path(photo.thumbnail_path),
                size=size,
            )

        if not photo.thumbnail_path or not Path(photo.thumbnail_path).exists():
            if not Path(original_path).exists():
                raise FileNotFoundError("Thumbnail not available")
            thumb = generate_thumbnail(
                original_path,
                project_id=project.id,
                thumbnail_root=project.thumbnail_path,
            )
            if not thumb:
                raise FileNotFoundError("Thumbnail not available")
            _ensure_path_within(thumb, project.thumbnail_path, "Thumbnail file")
            photo.thumbnail_path = thumb
            if self._db is None:
                raise RuntimeError("Database session is required to persist thumbnail path")
            self._db.commit()

        return PhotoFileAsset(
            path=photo.thumbnail_path,
            media_type="image/jpeg",
            headers={
                "Cache-Control": "private, max-age=86400, stale-while-revalidate=604800"
            },
        )

    def _sized_thumbnail_asset(
        self,
        *,
        photo: Photo,
        base_path: Path,
        size: int,
    ) -> PhotoFileAsset:
        with Image.open(base_path) as source:
            if max(source.size) <= size:
                return PhotoFileAsset(
                    path=str(base_path),
                    media_type="image/jpeg",
                    headers={
                        "Cache-Control": "private, max-age=86400, stale-while-revalidate=604800"
                    },
                )

        version = str(photo.updated_at or photo.created_at or "0")
        source_version = str(int(base_path.stat().st_mtime))
        cache_key = hashlib.sha1(
            f"{photo.id}:{version}:{source_version}:{size}".encode()
        ).hexdigest()[:12]
        cache_path = base_path.with_name(f"{base_path.stem}.{cache_key}.{size}.jpg")
        if not cache_path.exists():
            with Image.open(base_path) as source:
                resized = source.copy()
                resized.thumbnail((size, size), Image.LANCZOS)
                temp_path = cache_path.with_name(
                    f".{cache_path.stem}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
                )
                try:
                    resized.save(temp_path, "JPEG", quality=85, optimize=True)
                    os.replace(temp_path, cache_path)
                finally:
                    if temp_path.exists():
                        temp_path.unlink()

        return PhotoFileAsset(
            path=str(cache_path),
            media_type="image/jpeg",
            headers={
                "Cache-Control": "private, max-age=604800, stale-while-revalidate=2592000"
            },
        )

    def get_original_asset(self, *, project: Project, photo: Photo) -> PhotoFileAsset:
        original_path = _ensure_path_within_any_root(
            photo.file_path,
            self._library_roots(project),
            "Original file",
        )
        if not Path(original_path).exists():
            raise FileNotFoundError("Original file not found on disk")

        return PhotoFileAsset(
            path=original_path,
            media_type=photo.mime_type or "application/octet-stream",
            filename=photo.file_name,
            # Do not hand-build Content-Disposition: raw file names containing
            # quotes or non-latin-1 characters (e.g. Chinese) break the header
            # or raise UnicodeEncodeError. FileResponse(filename=...) emits an
            # RFC 5987 compliant attachment header instead.
            headers={
                "Cache-Control": "private, max-age=0",
            },
        )

    def get_preview_asset(
        self, *, project: Project, photo: Photo
    ) -> PhotoFileAsset | PhotoBytesAsset:
        original_path = _ensure_path_within_any_root(
            photo.file_path,
            self._library_roots(project),
            "Original file",
        )
        if not Path(original_path).exists():
            raise FileNotFoundError("Original file not found on disk")

        suffix = Path(original_path).suffix.lower()
        mime = photo.mime_type or ""
        headers = {
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": "inline",
        }

        if (
            mime.startswith("video/")
            or (mime in self._INLINE_MIME and suffix not in self._CONVERT_SUFFIXES)
        ):
            return PhotoFileAsset(path=original_path, media_type=mime, headers=headers)

        # Non-web source (HEIC/HEIF, TIFF, …): serve from the on-NAS preview
        # derivative when we have a DB session, generating it on first view.
        # The derivative record invalidates itself on source mtime change.
        if self._db is not None:
            try:
                result = DerivativeService(self._db, thumbnail_root=project.thumbnail_path).get_or_create_preview(
                    photo, max_edge=self._PREVIEW_MAX_EDGE, jpeg_quality=self._PREVIEW_JPEG_QUALITY
                )
            except DerivativeGenerationError as exc:
                if exc.status == "too_large":
                    raise PhotoPreviewConversionError(
                        "Image too large for preview"
                    ) from exc
                if exc.status == "missing_source":
                    raise FileNotFoundError("Original file not found on disk") from exc
                raise PhotoPreviewConversionError(f"Preview conversion failed: {exc}") from exc
            self._db.commit()
            touch_preview_file(result.path)
            return PhotoFileAsset(
                path=result.path,
                media_type="image/jpeg",
                headers=headers,
            )

        # No DB session (pure/standalone callers): convert in memory without
        # touching the cache. Same geometry as the cached path.
        try:
            with Image.open(original_path) as img:
                width, height = img.size
                if width * height > self._PREVIEW_MAX_SOURCE_PIXELS:
                    raise PhotoPreviewConversionError(
                        f"Image too large for preview ({width}x{height})"
                    )
                img.draft("RGB", (self._PREVIEW_MAX_EDGE, self._PREVIEW_MAX_EDGE))
                img = ImageOps.exif_transpose(img)
                if img.mode != "RGB":
                    img = img.convert("RGB")
                img.thumbnail(
                    (self._PREVIEW_MAX_EDGE, self._PREVIEW_MAX_EDGE), Image.LANCZOS
                )
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=self._PREVIEW_JPEG_QUALITY)
                return PhotoBytesAsset(
                    content=buf.getvalue(),
                    media_type="image/jpeg",
                    headers=headers,
                )
        except PhotoPreviewConversionError:
            raise
        except Exception as exc:
            raise PhotoPreviewConversionError(f"Preview conversion failed: {exc}") from exc
