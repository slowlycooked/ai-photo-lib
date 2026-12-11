from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.models.ai import AIJob
from app.services.pipeline_monitoring_service import PipelineMonitoringService


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    try:
        yield session
    finally:
        session.close()


def test_status_uses_completion_span_for_throughput(db: Session) -> None:
    # The production TIMESTAMP columns are timezone-naive; use the same wall
    # representation in the SQLite fixture to avoid driver normalization.
    base = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=30)
    for index, finished_at in enumerate((base, base + timedelta(minutes=30))):
        db.add(
            AIJob(
                id=700 + index,
                project_id=1,
                photo_id=700 + index,
                job_type="reanalyze",
                status="success",
                finished_at=finished_at,
                model_params={
                    "performance_metrics": {
                        "processing_total_ms": 1000 + index * 1000,
                        "inference": {
                            "request_ms": 800 + index * 100,
                            "prompt_tokens": 900,
                            "completion_tokens": 600,
                        },
                        "parse_attempts": 1,
                    }
                },
            )
        )
    db.flush()

    status = PipelineMonitoringService(db).get_status(1)
    metrics = PipelineMonitoringService(db).get_metrics(1, window_hours=24)

    assert status["analysis"]["success"] == 2
    assert status["throughput"]["analysis_per_hour"] == pytest.approx(4.0)
    assert metrics["job_count"] == 2
    assert metrics["success_rate"] == 1.0
    assert metrics["processing_total_ms"]["p50"] == 1500.0
    assert metrics["vlm_request_ms"]["p50"] == 850.0


def test_missing_sample_throughput_is_not_invented(db: Session) -> None:
    status = PipelineMonitoringService(db).get_status(1)
    assert status["throughput"]["analysis_per_hour"] is None
    assert status["estimated_hours_remaining"] is None
