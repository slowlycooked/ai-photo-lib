"""VLM input profiles use dedicated derivatives and never upsize a source."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
import tempfile
from sqlalchemy.orm import Session

import v3_test_db
from app.config import settings
from app.models.photo import Photo
from app.services.aijob_app_service import AIJobAppService


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    photo = v3_test_db.add_photo(session, 301)
    thumbnail = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
    thumbnail.write(b"ui-thumbnail")
    thumbnail.close()
    photo.thumbnail_path = thumbnail.name
    session.flush()
    try:
        yield session
    finally:
        session.close()


def test_profile_uses_dedicated_derivative_and_records_dimensions(db: Session) -> None:
    photo = db.get(Photo, 301)
    settings.ai_input_profiles_enabled = True
    settings.ai_input_profile = "balanced"
    derivative = SimpleNamespace(
        path="/tmp/ai-input-balanced.jpg",
        width=768,
        height=512,
    )
    metrics = AIJobAppService(db)._new_performance_metrics(
            SimpleNamespace(locked_by="worker", retry_count=0, claim_generation=1)
    )

    try:
        with patch(
            "app.services.aijob_app_service.DerivativeService.get_or_create_ai_input_profile",
            return_value=derivative,
        ) as generate:
            path = AIJobAppService(db)._pick_image_path(
                photo,
                project_id=1,
                input_profile="balanced",
                metrics=metrics,
            )
    finally:
        settings.ai_input_profiles_enabled = False
        settings.ai_input_profile = "existing"

    assert path == "/tmp/ai-input-balanced.jpg"
    generate.assert_called_once()
    assert metrics["image"]["source"] == "profile:balanced"
    assert metrics["image"]["width"] == 768 and metrics["image"]["height"] == 512


def test_unknown_profile_falls_back_to_the_existing_input_path(db: Session, tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg")
    photo = db.get(Photo, 301)
    photo.file_path = str(source)
    settings.ai_input_profiles_enabled = True
    settings.ai_input_profile = "unknown"

    try:
        path = AIJobAppService(db)._pick_image_path(
            photo,
            project_id=1,
            input_profile="unknown",
        )
    finally:
        settings.ai_input_profiles_enabled = False
        settings.ai_input_profile = "existing"

    assert path == photo.thumbnail_path
