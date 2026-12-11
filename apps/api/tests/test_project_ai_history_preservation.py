"""Re-analysis must preserve the audit history even when analysis is cleared."""

from __future__ import annotations

import pytest
import v3_test_db
from sqlalchemy.orm import Session
from app.models.ai import AIJob, PhotoAIAnalysis
from app.services.project_ai_jobs_app_service import ProjectAIJobsAppService


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    try:
        yield session
    finally:
        session.close()


def _historical_jobs(db) -> None:
    db.add(
        AIJob(
            id=901,
            project_id=1,
            photo_id=201,
            job_type="reanalyze",
            status="success",
            retry_count=0,
        )
    )
    db.add(
        AIJob(
            id=902,
            project_id=1,
            photo_id=202,
            job_type="reanalyze",
            status="failed",
            retry_count=3,
            last_error_code="retryable_error",
        )
    )
    db.add(
        PhotoAIAnalysis(
            id=801,
            project_id=1,
            photo_id=201,
            caption="existing analysis",
            schema_version="3.0",
            analysis_revision=2,
            analysis_status="ready",
        )
    )
    db.flush()


def test_restart_preserves_success_and_failed_job_history(db) -> None:
    v3_test_db.add_photo(db, 201)
    v3_test_db.add_photo(db, 202)
    _historical_jobs(db)

    response = ProjectAIJobsAppService(db).restart_analysis(
        1,
        scope="selected",
        photo_ids=[201, 202],
        clear_existing_analysis=False,
    )
    db.flush()

    assert response.created_jobs == 2
    assert db.get(AIJob, 901).status == "success"
    assert db.get(AIJob, 902).status == "failed"
    assert db.get(PhotoAIAnalysis, 801).analysis_revision == 2
    new_jobs = (
        db.query(AIJob)
        .filter(
            AIJob.project_id == 1,
            AIJob.status == "queued",
            AIJob.job_type == "reanalyze",
        )
        .all()
    )
    assert sorted(job.photo_id for job in new_jobs) == [201, 202]


def test_restart_with_explicit_clear_preserves_history_while_clearing_analysis(db) -> None:
    v3_test_db.add_photo(db, 201)
    v3_test_db.add_photo(db, 202)
    _historical_jobs(db)

    response = ProjectAIJobsAppService(db).restart_analysis(
        1,
        scope="selected",
        photo_ids=[201, 202],
        clear_existing_analysis=True,
    )
    db.flush()

    assert response.created_jobs == 2
    assert db.get(AIJob, 901).status == "success"
    assert db.get(AIJob, 902).status == "failed"
    assert db.get(PhotoAIAnalysis, 801) is None
