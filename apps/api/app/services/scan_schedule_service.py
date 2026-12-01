from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..models.scan_schedule import ProjectScanScheduleSettings

_UPDATABLE_FIELDS = (
    "enabled",
    "days",
    "hour",
    "minute",
    "timezone",
    "incremental_enabled",
    "full_scan_interval_days",
)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ScanScheduleService:
    """CRUD for per-project scheduled library scan settings."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_or_create_settings(self, project_id: int) -> ProjectScanScheduleSettings:
        row = (
            self._db.query(ProjectScanScheduleSettings)
            .filter(ProjectScanScheduleSettings.project_id == project_id)
            .first()
        )
        if row is not None:
            return row
        row = ProjectScanScheduleSettings(project_id=project_id)
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return row

    def update_settings(
        self, project_id: int, values: dict[str, object]
    ) -> ProjectScanScheduleSettings:
        row = self.get_or_create_settings(project_id)
        for field in _UPDATABLE_FIELDS:
            if field in values:
                setattr(row, field, values[field])
        row.updated_at = _now()
        self._db.commit()
        self._db.refresh(row)
        return row
