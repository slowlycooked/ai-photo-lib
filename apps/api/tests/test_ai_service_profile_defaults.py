from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.config import settings  # noqa: E402
from app.models.user import AIServiceProfile  # noqa: E402
from app.schemas.user import AIServiceProfileUpdate  # noqa: E402
from app.services.user_service import AIServiceProfileService  # noqa: E402

_SCHEMA = """
CREATE TABLE ai_service_profiles (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  capability TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT 'openai-compatible',
  endpoint_url TEXT NOT NULL,
  api_key TEXT,
  model_name TEXT NOT NULL,
  model_params_json TEXT,
  timeout_seconds INTEGER NOT NULL DEFAULT 60,
  enabled BOOLEAN NOT NULL DEFAULT 1,
  visible_to_projects BOOLEAN NOT NULL DEFAULT 1,
  is_default BOOLEAN NOT NULL DEFAULT 0,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

ENV_PLANNER = {
    "query_planner_base_url": "http://127.0.0.1:18084/v1",
    "query_planner_alias": "Qwen3-8B-Query-Planner",
}


def _make_session() -> Session:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    engine = sa.create_engine(f"sqlite:///{tmp.name}", future=True)
    with engine.begin() as conn:
        conn.exec_driver_sql(_SCHEMA)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def _add_profile(db: Session, **values) -> AIServiceProfile:
    row = AIServiceProfile(
        name=values.get("name", "本地 Qwen3.8-27B"),
        capability=values.get("capability", "query_planner"),
        provider="llama-server",
        endpoint_url=values.get("endpoint_url", "http://127.0.0.1:18085/v1"),
        api_key=None,
        model_name=values.get("model_name", "Qwen3.8-27B-Query-Planner"),
        model_params_json=values.get("model_params_json"),
        timeout_seconds=values.get("timeout_seconds", 30),
        enabled=True,
        visible_to_projects=True,
        is_default=values.get("is_default", True),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _planner_profiles(db: Session) -> list[AIServiceProfile]:
    return (
        db.query(AIServiceProfile)
        .filter(AIServiceProfile.capability == "query_planner")
        .order_by(AIServiceProfile.id.asc())
        .all()
    )


class AIServiceProfileDefaultsTest(unittest.TestCase):
    def _settings_patch(self):
        return (
            patch.object(settings, "query_planner_base_url", ENV_PLANNER["query_planner_base_url"]),
            patch.object(settings, "query_planner_alias", ENV_PLANNER["query_planner_alias"]),
        )

    def test_import_marks_the_env_planner_default_when_the_capability_has_none(self) -> None:
        db = _make_session()
        base_url_patch, alias_patch = self._settings_patch()
        try:
            with base_url_patch, alias_patch:
                AIServiceProfileService(db).import_from_environment()

            planner_rows = _planner_profiles(db)
            self.assertEqual([row.model_name for row in planner_rows], ["Qwen3-8B-Query-Planner"])
            self.assertTrue(planner_rows[0].is_default)
        finally:
            db.close()

    def test_import_does_not_steal_the_default_route_from_an_admin_choice(self) -> None:
        db = _make_session()
        chosen = _add_profile(db)
        base_url_patch, alias_patch = self._settings_patch()
        try:
            # Importing twice must be stable, not flip the route back.
            with base_url_patch, alias_patch:
                AIServiceProfileService(db).import_from_environment()
                AIServiceProfileService(db).import_from_environment()

            planner_rows = _planner_profiles(db)
            self.assertEqual(len(planner_rows), 2)
            by_id = {row.id: row for row in planner_rows}
            self.assertTrue(by_id[chosen.id].is_default)
            self.assertFalse(
                next(
                    row.is_default
                    for row in planner_rows
                    if row.model_name == "Qwen3-8B-Query-Planner"
                )
            )
        finally:
            db.close()

    def test_import_gives_the_env_planner_the_default_back_when_none_is_left(self) -> None:
        db = _make_session()
        _add_profile(db, is_default=False)
        base_url_patch, alias_patch = self._settings_patch()
        try:
            with base_url_patch, alias_patch:
                AIServiceProfileService(db).import_from_environment()

            defaults = [row.model_name for row in _planner_profiles(db) if row.is_default]
            self.assertEqual(defaults, ["Qwen3-8B-Query-Planner"])
        finally:
            db.close()

    def test_updating_a_planner_profile_invalidates_cached_search_results(self) -> None:
        db = _make_session()
        row = _add_profile(db, is_default=False)
        try:
            with patch(
                "app.services.user_service.bump_all_project_search_cache_epochs"
            ) as bump:
                AIServiceProfileService(db).update_profile(
                    row.id, AIServiceProfileUpdate(is_default=True)
                )

            bump.assert_called_once()
            self.assertTrue(db.query(AIServiceProfile).filter_by(id=row.id).first().is_default)
        finally:
            db.close()

    def test_updating_other_capabilities_leaves_search_caches_alone(self) -> None:
        db = _make_session()
        row = _add_profile(db, capability="vision", is_default=True)
        try:
            with patch(
                "app.services.user_service.bump_all_project_search_cache_epochs"
            ) as bump:
                AIServiceProfileService(db).update_profile(
                    row.id, AIServiceProfileUpdate(name="renamed")
                )

            bump.assert_not_called()
        finally:
            db.close()
