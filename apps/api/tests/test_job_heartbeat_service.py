"""Independent lease renewal must be fenced by worker and claim generation."""

from __future__ import annotations

import v3_test_db
from app.models.ai import AIJob
from app.services.job_heartbeat_service import JobHeartbeat


def test_heartbeat_renews_only_the_exact_execution() -> None:
    db = v3_test_db.make_session()
    v3_test_db.add_project(db, 1)
    v3_test_db.add_photo(db, 401)
    job = AIJob(
        id=401,
        project_id=1,
        photo_id=401,
        job_type="analyze",
        status="running",
        locked_by="worker-a",
        claim_generation=3,
    )
    db.add(job)
    db.flush()

    heartbeat = JobHeartbeat(
        lambda: db,
        job_id=401,
        worker_id="worker-a",
        claim_generation=3,
        lease_seconds=300,
    )
    assert heartbeat.renew_once() is True
    assert job.heartbeat_at is not None
    assert job.lease_expires_at is not None

    job.locked_by = "worker-b"
    db.add(job)
    db.commit()
    assert heartbeat.renew_once() is False
    db.close()
