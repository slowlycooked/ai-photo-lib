from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.config import settings
from app.models.ai import AIBackfillCampaignItem, PhotoAIAnalysis
from app.services.backfill_campaign_service import BackfillCampaignService


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    v3_test_db.add_photo(session, 601)
    v3_test_db.add_photo(session, 602)
    try:
        yield session
    finally:
        session.close()


def test_legacy_scope_targets_photos_without_v3_analysis(db: Session) -> None:
    db.add(
        PhotoAIAnalysis(
            project_id=1,
            photo_id=601,
            caption="already v3",
            schema_version="3.0",
            analysis_revision=1,
        )
    )
    db.flush()
    settings.backfill_campaign_enabled = True
    try:
        campaign = BackfillCampaignService(db).create(
            1,
            name="legacy-only",
            scope="legacy",
        )
    finally:
        settings.backfill_campaign_enabled = False

    assert campaign.total_photos == 1
    item = db.query(AIBackfillCampaignItem).filter_by(campaign_id=campaign.id).one()
    assert item.photo_id == 602
