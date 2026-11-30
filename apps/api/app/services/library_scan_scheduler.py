from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text as _sa_text
from sqlalchemy.orm import Session

from ..models.project import Project
from ..models.project_task import ProjectTask
from ..models.scan_schedule import ProjectScanScheduleSettings
from .photo_quarantine_analysis_service import load_timezone
from .project_task_service import (
    TASK_TYPE_LIBRARY_SCAN,
    enqueue_scan_task,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LibraryScanScheduleResult:
    projects_checked: int = 0
    tasks_created: int = 0
    tasks_reused: int = 0
    skipped_day: int = 0
    skipped_not_due: int = 0
    skipped_today: int = 0
    skipped_invalid: int = 0


def _scheduled_days(raw: object) -> frozenset[int]:
    """Normalize the stored ``days`` JSON value into ISO weekday numbers."""
    if raw is None:
        return frozenset()
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    days: set[int] = set()
    for value in raw:
        try:
            day = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= day <= 7:
            days.add(day)
    return frozenset(days)


class LibraryScanScheduler:
    """Enqueues library_scan tasks according to per-project weekly schedules.

    Fired periodically by the worker. A project becomes due once its local
    wall clock has passed ``hour:minute`` on a configured weekday and no
    ``library_scan`` task has been created for it since local midnight —
    so a missed trigger still fires later the same day, at most once per day.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def run_once(self, *, now: datetime | None = None) -> LibraryScanScheduleResult:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        # Time zone the DB writes naive timestamps in (PG session TimeZone).
        # SQLite (tests) has no such setting and stores UTC, so fall back to it.
        try:
            naive_tz = load_timezone(self._db.execute(_sa_text("SHOW TimeZone")).scalar())
        except Exception:  # noqa: BLE001 - non-PostgreSQL backend
            naive_tz = timezone.utc
        rows = (
            self._db.query(ProjectScanScheduleSettings)
            .join(Project, Project.id == ProjectScanScheduleSettings.project_id)
            .filter(
                Project.deleted_at.is_(None),
                ProjectScanScheduleSettings.enabled.is_(True),
            )
            .order_by(ProjectScanScheduleSettings.project_id.asc())
            .all()
        )
        checked = created = reused = skipped_day = skipped_not_due = skipped_today = skipped_invalid = 0
        for row in rows:
            checked += 1
            try:
                timezone_info = load_timezone(row.timezone)
            except ValueError as exc:
                logger.warning(
                    "library_scan_schedule_invalid_timezone project_id=%s timezone=%s error=%s",
                    row.project_id,
                    row.timezone,
                    exc,
                )
                skipped_invalid += 1
                continue

            local_now = current.astimezone(timezone_info)
            if local_now.isoweekday() not in _scheduled_days(row.days):
                skipped_day += 1
                continue

            scheduled_today = local_now.replace(
                hour=int(row.hour),
                minute=int(row.minute),
                second=0,
                microsecond=0,
            )
            if local_now < scheduled_today:
                skipped_not_due += 1
                continue

            latest = (
                self._db.query(ProjectTask)
                .filter(
                    ProjectTask.project_id == row.project_id,
                    ProjectTask.task_type == TASK_TYPE_LIBRARY_SCAN,
                )
                .order_by(ProjectTask.created_at.desc(), ProjectTask.id.desc())
                .first()
            )
            if latest is not None and _local_date(latest.created_at, timezone_info, naive_tz) == local_now.date():
                skipped_today += 1
                continue

            result = enqueue_scan_task(
                self._db,
                project_id=row.project_id,
                task_type=TASK_TYPE_LIBRARY_SCAN,
                request_params={"trigger": "schedule"},
            )
            if result.created:
                created += 1
                logger.info(
                    "library_scan_scheduled project_id=%s at=%02d:%02d %s",
                    row.project_id,
                    int(row.hour),
                    int(row.minute),
                    row.timezone,
                )
            else:
                reused += 1
        return LibraryScanScheduleResult(
            projects_checked=checked,
            tasks_created=created,
            tasks_reused=reused,
            skipped_day=skipped_day,
            skipped_not_due=skipped_not_due,
            skipped_today=skipped_today,
            skipped_invalid=skipped_invalid,
        )


def _local_date(value: datetime, timezone_info, naive_tz=None):
    # Naive timestamps (created_at = server_default now() on a TIMESTAMP
    # column) are in the PostgreSQL *session* time zone, not UTC. Treating
    # them as UTC shifted the local date forward after 16:00 (UTC+8), so
    # the "already ran today" check never matched and a full scan was
    # re-enqueued in a loop. Callers pass the session TimeZone via naive_tz.
    if value.tzinfo is None:
        value = value.replace(tzinfo=naive_tz or timezone.utc)
    return value.astimezone(timezone_info).date()
