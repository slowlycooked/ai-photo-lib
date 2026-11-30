"""Preview derivative cache cleanup.

Preview files are lazily generated on first view and otherwise never expire.
This job bounds that growth: a preview whose file has not been touched for
``preview_cache_max_age_days`` is deleted together with its
``photo_derivatives`` row. The next view simply regenerates it.

Access tracking is filesystem-based on purpose: ``photo_derivatives`` has no
last-access column, and adding one would need a migration. The serving path
``os.utime()``-touches the cached file on every cache hit, so file mtime is
"last served". That is good enough for a cache and keeps the write off the
database hot path.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from sqlalchemy.orm import Session

from ..config import settings
from ..models.derivative import PhotoDerivative
from .derivative_service import KIND_PREVIEW

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreviewCacheCleanupResult:
    scanned: int = 0
    deleted: int = 0
    freed_bytes: int = 0
    errors: int = 0


def touch_preview_file(path: str) -> None:
    """Mark a cached preview as recently served. Never raises."""
    try:
        os.utime(path, None)
    except OSError:
        # File vanished between lookup and touch, or the volume is read-only.
        # Both are harmless: the next lookup will treat it as stale.
        pass


class PreviewCacheCleanup:
    def __init__(
        self,
        db: Session,
        *,
        max_age_days: int | None = None,
        now: Callable[[], float] = time.time,
        batch_size: int = 500,
    ) -> None:
        self._db = db
        configured = settings.preview_cache_max_age_days
        self._max_age_seconds = (
            max_age_days if max_age_days is not None else int(configured or 0)
        ) * 86400
        self._now = now
        self._batch_size = max(1, int(batch_size))

    def run_once(self) -> PreviewCacheCleanupResult:
        if self._max_age_seconds <= 0:
            return PreviewCacheCleanupResult()  # retention disabled

        cutoff = self._now() - self._max_age_seconds
        scanned = deleted = freed = errors = 0
        last_id = 0

        while True:
            rows = (
                self._db.query(PhotoDerivative)
                .filter(
                    PhotoDerivative.kind == KIND_PREVIEW,
                    PhotoDerivative.id > last_id,
                )
                .order_by(PhotoDerivative.id.asc())
                .limit(self._batch_size)
                .all()
            )
            if not rows:
                break
            last_id = rows[-1].id

            for row in rows:
                scanned += 1
                path = row.path
                if not path:
                    # Record with no file (failed/too_large): nothing to evict
                    # by age; leave it so the request path keeps answering fast.
                    continue
                try:
                    if os.stat(path).st_mtime > cutoff:
                        continue
                    size = Path(path).stat().st_size
                    Path(path).unlink(missing_ok=True)
                except FileNotFoundError:
                    size = 0
                except OSError as exc:
                    errors += 1
                    logger.warning(
                        "preview_cache_cleanup_file_error derivative_id=%s path=%s error=%s",
                        row.id,
                        path,
                        exc,
                    )
                    continue
                self._db.delete(row)
                deleted += 1
                freed += size

            # Commit per batch so a long sweep does not hold one transaction.
            self._db.commit()

        if deleted or errors:
            logger.info(
                "preview_cache_cleanup scanned=%d deleted=%d freed_mb=%.1f errors=%d",
                scanned,
                deleted,
                freed / (1024 * 1024),
                errors,
            )
        return PreviewCacheCleanupResult(
            scanned=scanned, deleted=deleted, freed_bytes=freed, errors=errors
        )


def preview_cache_is_enabled() -> bool:
    return int(settings.preview_cache_max_age_days or 0) > 0
