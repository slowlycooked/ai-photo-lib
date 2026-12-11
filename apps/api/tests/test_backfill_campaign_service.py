"""Campaign lifecycle must be durable and never delete queued work."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.config import settings
from app.models.ai import AIBackfillCampaign, AIBackfillCampaignItem, AIJob
from app.services.backfill_campaign_service import BackfillCampaignService
from app.services.task_claim_service import TaskClaimService


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    v3_test_db.add_photo(session, 501)
    v3_test_db.add_photo(session, 502)
    try:
        yield session
    finally:
        session.close()


def test_create_selected_campaign_keeps_history_and_links_new_jobs(db: Session) -> None:
    db.add(
        AIJob(
            id=900,
            project_id=1,
            photo_id=501,
            job_type="reanalyze",
            status="success",
            retry_count=0,
        )
    )
    db.flush()
    settings.backfill_campaign_enabled = True
    try:
        campaign = BackfillCampaignService(db).create(
            1,
            name="canary-30",
            scope="selected",
            photo_ids=[501, 502],
        )
    finally:
        settings.backfill_campaign_enabled = False

    assert campaign.total_photos == 2 and campaign.status == "running"
    assert db.get(AIJob, 900).status == "success"
    jobs = db.query(AIJob).filter(AIJob.campaign_id == campaign.id).all()
    assert sorted(job.photo_id for job in jobs) == [501, 502]
    assert all(job.priority == 20 for job in jobs)
    assert len({job.campaign_item_id for job in jobs}) == 2


def test_campaign_item_status_follows_job_success_and_final_failure(db: Session) -> None:
    settings.backfill_campaign_enabled = True
    try:
        campaign = BackfillCampaignService(db).create(
            1,
            name="item-state",
            scope="selected",
            photo_ids=[501, 502],
        )
    finally:
        settings.backfill_campaign_enabled = False

    service = BackfillCampaignService(db)
    success_job = db.query(AIJob).filter(AIJob.campaign_id == campaign.id, AIJob.photo_id == 501).one()
    failed_job = db.query(AIJob).filter(AIJob.campaign_id == campaign.id, AIJob.photo_id == 502).one()
    service.mark_job_outcome(success_job, "success")
    service.mark_job_outcome(failed_job, "failed")

    statuses = {
        item.photo_id: item.status
        for item in db.query(AIBackfillCampaignItem).filter_by(campaign_id=campaign.id).all()
    }
    assert statuses == {501: "success", 502: "failed"}
    refreshed = service.get(1, campaign.id)
    assert refreshed.status == "completed_with_errors"


def test_pause_and_cancel_stop_claims_without_deleting_queued_jobs(db: Session) -> None:
    settings.backfill_campaign_enabled = True
    try:
        campaign = BackfillCampaignService(db).create(
            1,
            name="pause-me",
            scope="selected",
            photo_ids=[501, 502],
        )
    finally:
        settings.backfill_campaign_enabled = False

    service = BackfillCampaignService(db)
    assert service.pause(1, campaign.id).status == "paused"
    assert TaskClaimService(db).claim_next() is None

    assert service.resume(1, campaign.id).status == "running"
    claimed = TaskClaimService(db).claim_next()
    assert claimed is not None and claimed.item.campaign_id == campaign.id
    db.rollback()

    service = BackfillCampaignService(db)
    cancelled = service.cancel(1, campaign.id)
    assert cancelled.status == "cancelled"
    jobs = db.query(AIJob).filter(AIJob.campaign_id == campaign.id).all()
    assert jobs
    assert all(job.status in {"failed", "running"} for job in jobs)
    assert all(job.status != "queued" for job in jobs)
    items = db.query(AIBackfillCampaignItem).filter_by(campaign_id=campaign.id).all()
    assert sorted(item.status for item in items) == ["cancelled", "running"]
    assert TaskClaimService(db).claim_next() is None
