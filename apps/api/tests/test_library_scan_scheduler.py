from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models.project import Project
from app.models.project_task import ProjectTask
from app.models.scan_schedule import ProjectScanScheduleSettings
from app.services.library_scan_scheduler import LibraryScanScheduler, _local_date
from app.services.photo_quarantine_analysis_service import load_timezone
from app.services.project_task_service import TASK_TYPE_LIBRARY_SCAN


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Project.__table__,
            ProjectScanScheduleSettings.__table__,
            ProjectTask.__table__,
        ],
    )
    db = Session(engine)
    db.add(Project(id=1, name="p", photo_library_path="/tmp", is_default=True))
    # 2026-11-02 is a Monday; schedule every Monday at 03:00 Asia/Shanghai.
    db.add(
        ProjectScanScheduleSettings(
            id=1,
            project_id=1,
            enabled=True,
            timezone="Asia/Shanghai",
            days=[1],
            hour=3,
            minute=0,
        )
    )
    db.commit()
    return db


def test_scheduler_creates_task_when_due() -> None:
    db = _session()
    # 2026-11-02 03:00 Asia/Shanghai == 2026-11-01 19:00 UTC
    now = datetime(2026, 11, 1, 19, 0, tzinfo=timezone.utc)
    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.tasks_created == 1
    task = db.query(ProjectTask).one()
    assert task.task_type == TASK_TYPE_LIBRARY_SCAN
    assert task.request_params == {"trigger": "schedule"}


def test_scheduler_skips_other_weekdays() -> None:
    db = _session()
    # 2026-11-03 is a Tuesday.
    now = datetime(2026, 11, 2, 19, 0, tzinfo=timezone.utc)
    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.skipped_day == 1
    assert result.tasks_created == 0
    assert db.query(ProjectTask).count() == 0


def test_scheduler_skips_before_scheduled_time() -> None:
    db = _session()
    # 2026-11-02 01:00 Asia/Shanghai — before the 03:00 trigger.
    now = datetime(2026, 11, 1, 17, 0, tzinfo=timezone.utc)
    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.skipped_not_due == 1
    assert db.query(ProjectTask).count() == 0


def test_scheduler_fires_only_once_per_local_day() -> None:
    db = _session()
    now = datetime(2026, 11, 1, 19, 0, tzinfo=timezone.utc)  # Mon 03:00 Shanghai
    first = LibraryScanScheduler(db).run_once(now=now)
    assert first.tasks_created == 1
    task = db.query(ProjectTask).one()
    task.status = "success"
    task.created_at = now.replace(tzinfo=None)
    db.commit()

    # Same local day, later — must not fire again.
    later = datetime(2026, 11, 1, 21, 30, tzinfo=timezone.utc)
    second = LibraryScanScheduler(db).run_once(now=later)
    assert second.skipped_today == 1
    assert db.query(ProjectTask).count() == 1


def test_scheduler_catches_up_later_same_day() -> None:
    db = _session()
    # Worker offline at 03:00; first check happens at 09:14 local time.
    now = datetime(2026, 11, 2, 1, 14, tzinfo=timezone.utc)  # Mon 09:14 Shanghai
    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.tasks_created == 1


def test_scheduler_skips_invalid_timezone_row() -> None:
    db = _session()
    row = db.query(ProjectScanScheduleSettings).one()
    row.timezone = "Not/AZone"
    db.commit()

    now = datetime(2026, 11, 1, 19, 0, tzinfo=timezone.utc)
    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.skipped_invalid == 1
    assert result.tasks_created == 0


def test_scheduler_ignores_disabled_settings() -> None:
    db = _session()
    row = db.query(ProjectScanScheduleSettings).one()
    row.enabled = False
    db.commit()

    now = datetime(2026, 11, 1, 19, 0, tzinfo=timezone.utc)
    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.projects_checked == 0
    assert db.query(ProjectTask).count() == 0


def test_scheduler_does_not_count_reindex_as_scan() -> None:
    db = _session()
    now = datetime(2026, 11, 1, 19, 0, tzinfo=timezone.utc)  # Mon 03:00 Shanghai
    # A reindex ran earlier today — scheduled scan should still fire.
    db.add(
        ProjectTask(
            project_id=1,
            task_type="library_reindex",
            status="success",
            request_params={"scope": "all"},
            created_at=now.replace(tzinfo=None),
        )
    )
    db.commit()

    result = LibraryScanScheduler(db).run_once(now=now)
    assert result.tasks_created == 1


def test_local_date_treats_naive_as_db_session_timezone() -> None:
    # Regression: project_tasks.created_at is a naive TIMESTAMP written by
    # PostgreSQL's now() in the *session* time zone (Asia/Shanghai in prod).
    # A task created at 20:17 local was interpreted as 20:17 UTC -> 04:17 the
    # next day -> "already ran today" never matched after 16:00, and the
    # scheduler re-enqueued a full scan every check (infinite loop).
    shanghai = load_timezone("Asia/Shanghai")
    evening_local = datetime(2026, 11, 30, 20, 17, 28)  # naive, Shanghai wall clock
    assert _local_date(evening_local, shanghai, naive_tz=shanghai) == datetime(2026, 11, 30).date()
    # 16:00 local is the first hour that used to roll over to the next day.
    edge = datetime(2026, 11, 30, 16, 0)
    assert _local_date(edge, shanghai, naive_tz=shanghai) == datetime(2026, 11, 30).date()
    # Without a session tz (non-PostgreSQL / legacy callers) the old UTC
    # behaviour is preserved for aware values.
    aware_utc = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    assert _local_date(aware_utc, shanghai) == datetime(2026, 11, 30).date()
