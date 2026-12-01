from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_project, require_project_manager
from app.database import get_db
from app.models.project import Project
from app.models.scan_schedule import ProjectScanScheduleSettings
from app.routers import project_scan as scan_router
from app.schemas.scan import ProjectScanScheduleUpdate
from app.schemas.user import CurrentUser
from app.services.scan_schedule_service import ScanScheduleService


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def test_schedule_update_defaults_are_valid() -> None:
    payload = ProjectScanScheduleUpdate()
    assert payload.enabled is False
    assert payload.timezone == "Asia/Shanghai"
    assert payload.days == [1]
    assert payload.hour == 3
    assert payload.minute == 0


def test_schedule_update_accepts_multiple_days() -> None:
    payload = ProjectScanScheduleUpdate(enabled=True, days=[1, 3, 5], hour=2, minute=30)
    assert payload.days == [1, 3, 5]


@pytest.mark.parametrize(
    "fields",
    [
        {"days": []},
        {"days": [1, 1]},
        {"days": [0]},
        {"days": [8]},
        {"hour": 24},
        {"minute": -1},
        {"timezone": "Not/AZone"},
    ],
)
def test_schedule_update_rejects_invalid_values(fields: dict) -> None:
    with pytest.raises(ValueError):
        ProjectScanScheduleUpdate(**fields)


# ---------------------------------------------------------------------------
# Service CRUD
# ---------------------------------------------------------------------------


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base = Project.metadata
    Base.create_all(
        engine,
        tables=[Project.__table__, ProjectScanScheduleSettings.__table__],
    )
    db = Session(engine)
    db.add(Project(id=1, name="p", photo_library_path="/tmp", is_default=True))
    db.commit()
    return db


def test_get_or_create_settings_returns_existing_row() -> None:
    db = _session()
    db.add(
        ProjectScanScheduleSettings(
            id=5,
            project_id=1,
            enabled=True,
            timezone="UTC",
            days=[2, 4],
            hour=1,
            minute=30,
        )
    )
    db.commit()

    service = ScanScheduleService(db)
    first = service.get_or_create_settings(1)
    second = service.get_or_create_settings(1)

    assert first.id == 5
    assert second.id == 5
    assert db.query(ProjectScanScheduleSettings).count() == 1
    assert first.enabled is True
    assert first.days == [2, 4]
    assert first.timezone == "UTC"


def test_get_or_create_settings_creates_single_row() -> None:
    db = _session()
    service = ScanScheduleService(db)
    row = service.get_or_create_settings(1)
    assert row.project_id == 1
    assert db.query(ProjectScanScheduleSettings).count() == 1

    again = service.get_or_create_settings(1)
    assert again.id == row.id
    assert db.query(ProjectScanScheduleSettings).count() == 1


def test_update_settings_persists_fields() -> None:
    db = _session()
    service = ScanScheduleService(db)
    row = service.update_settings(
        1,
        {"enabled": True, "days": [2, 4, 6], "hour": 1, "minute": 30, "timezone": "UTC"},
    )
    assert row.enabled is True
    assert row.days == [2, 4, 6]
    assert row.hour == 1
    assert row.minute == 30
    assert row.timezone == "UTC"

    refreshed = service.get_or_create_settings(1)
    assert refreshed.enabled is True
    assert refreshed.days == [2, 4, 6]


# ---------------------------------------------------------------------------
# Router endpoints
# ---------------------------------------------------------------------------


class _FakeScanScheduleService:
    last_get_project_id = None
    last_update: tuple[int, dict] | None = None

    def __init__(self, _db) -> None:
        pass

    @staticmethod
    def _row(project_id: int, values: dict | None = None) -> ProjectScanScheduleSettings:
        values = values or {
            "enabled": False,
            "timezone": "Asia/Shanghai",
            "days": [1],
            "hour": 3,
            "minute": 0,
            "incremental_enabled": True,
            "full_scan_interval_days": 7,
        }
        return ProjectScanScheduleSettings(
            id=7,
            project_id=project_id,
            created_at=datetime(2026, 11, 4, 12, 0),
            updated_at=datetime(2026, 11, 4, 12, 0),
            **values,
        )

    def get_or_create_settings(self, project_id: int) -> ProjectScanScheduleSettings:
        self.__class__.last_get_project_id = project_id
        return self._row(project_id)

    def update_settings(self, project_id: int, values: dict) -> ProjectScanScheduleSettings:
        self.__class__.last_update = (project_id, values)
        return self._row(project_id, values)


def _build_client(monkeypatch, *, forbidden: bool = False) -> TestClient:
    _FakeScanScheduleService.last_get_project_id = None
    _FakeScanScheduleService.last_update = None
    app = FastAPI()
    app.include_router(scan_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=9,
        username="reviewer",
        role="project_manager",
    )
    app.dependency_overrides[require_project] = lambda: Project(
        id=1,
        name="test",
        photo_library_path="/tmp/photos",
        thumbnail_path="/tmp/thumbs",
    )
    if forbidden:
        def reject_manager():
            raise HTTPException(status_code=403, detail="Project manager access required")

        app.dependency_overrides[require_project_manager] = reject_manager
    else:
        app.dependency_overrides[require_project_manager] = lambda: Project(
            id=1,
            name="test",
            photo_library_path="/tmp/photos",
            thumbnail_path="/tmp/thumbs",
        )
    monkeypatch.setattr(scan_router, "ScanScheduleService", _FakeScanScheduleService)
    return TestClient(app)


def test_get_schedule_endpoint_returns_settings(monkeypatch) -> None:
    response = _build_client(monkeypatch).get("/api/projects/1/scan/schedule")

    assert response.status_code == 200
    body = response.json()
    assert body["project_id"] == 1
    assert body["enabled"] is False
    assert body["days"] == [1]
    assert body["hour"] == 3
    assert body["minute"] == 0
    assert body["timezone"] == "Asia/Shanghai"
    assert body["incremental_enabled"] is True
    assert body["full_scan_interval_days"] == 7
    assert _FakeScanScheduleService.last_get_project_id == 1


def test_put_schedule_endpoint_updates_settings(monkeypatch) -> None:
    response = _build_client(monkeypatch).put(
        "/api/projects/1/scan/schedule",
        json={"enabled": True, "days": [1, 7], "hour": 4, "minute": 15},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["days"] == [1, 7]
    assert body["hour"] == 4
    assert body["minute"] == 15
    assert body["incremental_enabled"] is True
    assert body["full_scan_interval_days"] == 7
    project_id, values = _FakeScanScheduleService.last_update
    assert project_id == 1
    assert values == {
        "enabled": True,
        "timezone": "Asia/Shanghai",
        "days": [1, 7],
        "hour": 4,
        "minute": 15,
        "incremental_enabled": True,
        "full_scan_interval_days": 7,
    }


def test_put_schedule_endpoint_accepts_incremental_policy(monkeypatch) -> None:
    response = _build_client(monkeypatch).put(
        "/api/projects/1/scan/schedule",
        json={
            "enabled": True,
            "days": [1],
            "hour": 3,
            "minute": 0,
            "incremental_enabled": False,
            "full_scan_interval_days": 0,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["incremental_enabled"] is False
    assert body["full_scan_interval_days"] == 0


def test_put_schedule_endpoint_rejects_out_of_range_interval(monkeypatch) -> None:
    response = _build_client(monkeypatch).put(
        "/api/projects/1/scan/schedule",
        json={"enabled": True, "days": [1], "hour": 3, "minute": 0, "full_scan_interval_days": 366},
    )

    assert response.status_code == 422


def test_put_schedule_endpoint_rejects_invalid_body(monkeypatch) -> None:
    response = _build_client(monkeypatch).put(
        "/api/projects/1/scan/schedule",
        json={"enabled": True, "days": [9]},
    )

    assert response.status_code == 422
    assert _FakeScanScheduleService.last_update is None


def test_put_schedule_endpoint_requires_project_manager(monkeypatch) -> None:
    response = _build_client(monkeypatch, forbidden=True).put(
        "/api/projects/1/scan/schedule",
        json={"enabled": True},
    )

    assert response.status_code == 403
