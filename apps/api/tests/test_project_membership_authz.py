"""Regression tests: project membership must be enforced on photo- and
folder-scoped routes, not only on routes that declare ``require_project``.

Covers two previously missing checks:
* ``require_project_photo`` did not verify project membership, so
  ``GET /projects/{pid}/photos/{id}``, ``/location`` and ``/ai`` were readable
  by any authenticated user.
* ``/projects/{pid}/folders/*`` had no project dependency at all.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from collections.abc import Generator

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.api.deps import get_current_user  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.user import CurrentUser  # noqa: E402


SCHEMA_SQL = """
CREATE TABLE projects (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  photo_library_path TEXT NOT NULL,
  thumbnail_path TEXT,
  is_default BOOLEAN NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at TEXT
);

CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT,
  role TEXT NOT NULL DEFAULT 'viewer',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_memberships (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  project_role TEXT NOT NULL DEFAULT 'viewer',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_folders (
  id INTEGER PRIMARY KEY,
  project_id INTEGER,
  parent_id INTEGER,
  name TEXT,
  relative_path TEXT,
  depth INTEGER,
  photo_count_direct INTEGER,
  photo_count_recursive INTEGER,
  created_at TEXT,
  updated_at TEXT,
  deleted_at TEXT
);

CREATE TABLE photos (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL,
  file_path TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_hash TEXT,
  file_size INTEGER,
  file_mtime_ns INTEGER,
  mime_type TEXT,
  width INTEGER,
  height INTEGER,
  taken_at TEXT,
  exif TEXT,
  thumbnail_path TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  gps_latitude REAL,
  gps_longitude REAL,
  gps_altitude REAL,
  country_code TEXT,
  country_name TEXT,
  admin1 TEXT,
  admin2 TEXT,
  city TEXT,
  district TEXT,
  formatted_address TEXT,
  location_source TEXT,
  location_resolved_at TEXT,
  camera_make TEXT,
  camera_model TEXT,
  lens_model TEXT,
  focal_length TEXT,
  aperture TEXT,
  exposure_time TEXT,
  iso INTEGER,
  orientation INTEGER,
  folder_id INTEGER,
  relative_path TEXT,
  folder_path TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at TEXT
);

CREATE TABLE photo_ai_analysis (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL,
  photo_id INTEGER NOT NULL,
  model_name TEXT,
  model_version TEXT,
  caption TEXT,
  ocr_text TEXT,
  scene_tags TEXT,
  object_tags TEXT,
  activity_tags TEXT,
  quality_tags TEXT,
  location_clues TEXT,
  search_keywords TEXT,
  semantic_concepts TEXT,
  people_count INTEGER,
  confidence REAL,
  raw_result TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  schema_version TEXT NOT NULL DEFAULT 'legacy',
  analysis_revision INTEGER NOT NULL DEFAULT 0,
  semantic_payload TEXT,
  prompt_version TEXT,
  input_image_hash TEXT,
  source_file_hash TEXT,
  analysis_status TEXT NOT NULL DEFAULT 'ready',
  analysis_completeness TEXT
)
"""

SEED_SQL = """
INSERT INTO projects (id, name, photo_library_path, thumbnail_path, is_default)
VALUES (1, 'Member Project', '/tmp/a', '/tmp/a-thumb', 1),
       (2, 'Other Project', '/tmp/b', '/tmp/b-thumb', 0);

INSERT INTO users (id, username, password_hash, role, status)
VALUES (10, 'viewer1', 'x', 'viewer', 'active');

INSERT INTO project_memberships (project_id, user_id, project_role)
VALUES (1, 10, 'viewer');

INSERT INTO photos (id, project_id, file_path, file_name, status)
VALUES (101, 1, '/tmp/a/a.jpg', 'a.jpg', 'indexed'),
       (202, 2, '/tmp/b/b.jpg', 'b.jpg', 'indexed');

INSERT INTO photo_ai_analysis (id, project_id, photo_id, caption)
VALUES (1, 1, 101, 'member caption'),
       (2, 2, 202, 'secret caption')
"""


class ProjectMembershipAuthzTest(unittest.TestCase):
    def setUp(self) -> None:
        self._auth_enabled_before = settings.auth_enabled
        settings.auth_enabled = False  # bypass cookie middleware; identity is overridden below
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self._engine = sa.create_engine(
            f"sqlite:///{self._tmp.name}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        self._SessionLocal = sessionmaker(
            bind=self._engine, autocommit=False, autoflush=False, future=True
        )
        with self._engine.begin() as conn:
            for sql in (SCHEMA_SQL + ";" + SEED_SQL).split(";"):
                if sql.strip():
                    conn.execute(sa.text(sql.strip()))

        def override_get_db() -> Generator[Session, None, None]:
            db = self._SessionLocal()
            try:
                yield db
            finally:
                db.close()

        self.current_user = CurrentUser(
            id=10, username="viewer1", display_name=None, role="viewer", bootstrap=False
        )
        app.dependency_overrides[get_db] = override_get_db
        # Only identity is overridden; require_project / require_project_photo
        # run for real so membership checks are exercised.
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.client = TestClient(app)

    def tearDown(self) -> None:
        settings.auth_enabled = self._auth_enabled_before
        app.dependency_overrides.clear()
        self._engine.dispose()
        if os.path.exists(self._tmp.name):
            os.unlink(self._tmp.name)

    # ── photo-scoped routes ──────────────────────────────────────────────

    def test_member_can_read_own_project_photo(self) -> None:
        res = self.client.get("/projects/1/photos/101")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["id"], 101)

    def test_member_can_read_own_project_photo_ai(self) -> None:
        res = self.client.get("/projects/1/photos/101/ai")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["photo_id"], 101)

    def test_non_member_cannot_read_photo_detail(self) -> None:
        res = self.client.get("/projects/2/photos/202")
        self.assertEqual(res.status_code, 404)

    def test_non_member_cannot_read_photo_ai(self) -> None:
        res = self.client.get("/projects/2/photos/202/ai")
        self.assertEqual(res.status_code, 404)
        self.assertNotIn("secret caption", res.text)

    def test_non_member_cannot_read_photo_location(self) -> None:
        res = self.client.get("/projects/2/photos/202/location")
        self.assertEqual(res.status_code, 404)

    def test_admin_can_read_any_project_photo(self) -> None:
        self.current_user = CurrentUser(
            id=None, username="admin", display_name=None, role="admin", bootstrap=True
        )
        res = self.client.get("/projects/2/photos/202")
        self.assertEqual(res.status_code, 200)

    # ── folder routes ────────────────────────────────────────────────────

    def test_member_can_read_own_folder_tree(self) -> None:
        res = self.client.get("/projects/1/folders/tree")
        self.assertEqual(res.status_code, 200)

    def test_non_member_cannot_read_folder_tree(self) -> None:
        res = self.client.get("/projects/2/folders/tree")
        self.assertEqual(res.status_code, 404)

    def test_non_member_cannot_read_folder_breadcrumb(self) -> None:
        res = self.client.get("/projects/2/folders/1/breadcrumb")
        self.assertEqual(res.status_code, 404)

    def test_viewer_cannot_recompute_folder_counts(self) -> None:
        res = self.client.post("/projects/1/folders/recompute-counts")
        self.assertEqual(res.status_code, 403)

    def test_non_member_cannot_recompute_folder_counts(self) -> None:
        res = self.client.post("/projects/2/folders/recompute-counts")
        self.assertEqual(res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
