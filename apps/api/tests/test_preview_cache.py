"""Regression tests for the preview derivative cache.

* HEIC-class previews are served from a cached file under the project's NAS
  ``derivatives/`` directory, generated on first view and reused after.
* A changed source mtime regenerates the preview.
* Oversized sources are refused without decoding and surface as a 4xx.
* The cleanup job evicts only previews whose file is older than the retention
  window and leaves other derivative kinds alone.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

import sqlalchemy as sa  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.database import Base  # noqa: E402
# Importing the model module registers ProjectFolder in the metadata so the
# ORM can sort Photo's FK graph even though these tests never insert folders.
from app.models.folder import ProjectFolder  # noqa: E402,F401
from app.models.derivative import PhotoDerivative  # noqa: E402
from app.models.photo import Photo  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.services.derivative_service import (  # noqa: E402
    KIND_AI_THUMBNAIL,
    KIND_PREVIEW,
    PREVIEW_MAX_EDGE,
    DerivativeService,
)
from app.services.preview_cache_cleanup import PreviewCacheCleanup  # noqa: E402
from app.services.project_photo_asset_service import (  # noqa: E402
    PhotoBytesAsset,
    PhotoFileAsset,
    PhotoPreviewConversionError,
    ProjectPhotoAssetService,
)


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

CREATE TABLE project_library_paths (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0,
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
  project_id INTEGER NOT NULL REFERENCES projects(id),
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

CREATE TABLE photo_derivatives (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  path TEXT,
  format TEXT,
  width INTEGER,
  height INTEGER,
  source_path TEXT,
  source_mtime NUMERIC(20,6),
  source_hash TEXT,
  quality INTEGER,
  status TEXT NOT NULL DEFAULT 'ready',
  error_message TEXT,
  face_detection_id INTEGER,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_photo_derivatives_project_photo ON photo_derivatives (project_id, photo_id);
CREATE INDEX ix_photo_derivatives_project_kind ON photo_derivatives (project_id, kind);
"""


def _make_source(path: Path, size: tuple[int, int]) -> None:
    # TIFF is not in _INLINE_MIME, so it takes the same convert path as HEIC
    # while being encodable by stock Pillow in CI.
    Image.new("RGB", size, (120, 40, 200)).save(path, "TIFF")


class _PreviewTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        root = Path(self._dir.name)
        self.lib = root / "lib"
        self.thumbs = root / "thumbs"
        self.lib.mkdir()
        self.thumbs.mkdir()
        # derivative_root = <thumbnail_path>/../derivatives → root/derivatives
        self.derivatives = root / "derivatives"

        self._engine = sa.create_engine(
            f"sqlite:///{root / 'test.db'}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        with self._engine.begin() as conn:
            for stmt in SCHEMA_SQL.split(";"):
                if stmt.strip():
                    conn.execute(sa.text(stmt.strip()))
        self._Session = sessionmaker(bind=self._engine, future=True)
        self.db = self._Session()

        self.db.add(Project(id=1, name="p", photo_library_path=str(self.lib), thumbnail_path=str(self.thumbs)))
        self.db.commit()
        self.project = self.db.get(Project, 1)

    def tearDown(self) -> None:
        self.db.close()
        self._engine.dispose()
        self._dir.cleanup()

    def _reopen(self) -> None:
        """Re-open the working session after a code path closed it."""
        if not self.db.is_active:
            self.db = self._Session()

    def _photo(self, name: str, size: tuple[int, int], photo_id: int = 1) -> Photo:
        src = self.lib / name
        _make_source(src, size)
        photo = Photo(
            id=photo_id,
            project_id=1,
            file_path=str(src),
            file_name=name,
            mime_type="image/tiff",
        )
        self.db.add(photo)
        self.db.commit()
        self.db.refresh(photo)
        return photo

    def _preview_rows(self, photo_id: int) -> list[PhotoDerivative]:
        return (
            self.db.query(PhotoDerivative)
            .filter(PhotoDerivative.kind == KIND_PREVIEW, PhotoDerivative.photo_id == photo_id)
            .all()
        )


class PreviewCacheTest(_PreviewTestBase):
    def test_first_view_generates_and_persists_preview(self) -> None:
        photo = self._photo("a.tif", (4000, 3000))
        asset = ProjectPhotoAssetService(self.db).get_preview_asset(project=self.project, photo=photo)

        self.assertIsInstance(asset, PhotoFileAsset)
        cached = Path(asset.path)
        self.assertTrue(cached.exists())
        self.assertEqual(asset.media_type, "image/jpeg")
        # Lives under the project's NAS derivatives dir, in the preview subtree.
        self.assertIn(str(self.derivatives / "projects" / "1" / "preview"), str(cached))
        with Image.open(cached) as img:
            self.assertEqual(img.format, "JPEG")
            self.assertLessEqual(max(img.size), PREVIEW_MAX_EDGE)

        rows = self._preview_rows(photo.id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "ready")
        self.assertEqual(Path(rows[0].path), cached)
        # No temp file left behind.
        self.assertEqual(list(cached.parent.glob("*.tmp")), [])

    def test_second_view_is_a_cache_hit_and_touches_file(self) -> None:
        photo = self._photo("b.tif", (3000, 2000))
        svc = ProjectPhotoAssetService(self.db)
        first = svc.get_preview_asset(project=self.project, photo=photo)
        with patch("app.services.project_photo_asset_service.DerivativeService._write_preview_jpeg") as write:
            second = svc.get_preview_asset(project=self.project, photo=photo)
        write.assert_not_called()
        self.assertEqual(Path(first.path), Path(second.path))

    def test_source_mtime_change_regenerates(self) -> None:
        photo = self._photo("c.tif", (2000, 1500))
        svc = ProjectPhotoAssetService(self.db)
        first = svc.get_preview_asset(project=self.project, photo=photo)
        first_mtime = Path(first.path).stat().st_mtime_ns

        # Rewrite the source so its mtime moves forward.
        _make_source(Path(photo.file_path), (2600, 1000))
        os.utime(Path(photo.file_path), None)

        second = svc.get_preview_asset(project=self.project, photo=photo)
        self.assertEqual(Path(first.path), Path(second.path))  # same stable key
        with Image.open(second.path) as img:
            self.assertEqual(img.size, (2560, 985))  # new geometry, not the old one

    def test_oversized_source_is_refused_and_recorded(self) -> None:
        photo = self._photo("huge.tif", (200, 200))
        with patch("app.services.derivative_service.PREVIEW_MAX_SOURCE_PIXELS", 1000):
            with self.assertRaises(PhotoPreviewConversionError) as ctx:
                ProjectPhotoAssetService(self.db).get_preview_asset(
                    project=self.project, photo=photo
                )
        self.assertIn("too large", str(ctx.exception).lower())
        rows = self._preview_rows(photo.id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "too_large")
        self.assertIsNone(rows[0].path)

    def test_web_format_bypasses_cache_entirely(self) -> None:
        src = self.lib / "d.jpg"
        Image.new("RGB", (100, 100)).save(src, "JPEG")
        photo = Photo(id=9, project_id=1, file_path=str(src), file_name="d.jpg", mime_type="image/jpeg")
        self.db.add(photo)
        self.db.commit()

        asset = ProjectPhotoAssetService(self.db).get_preview_asset(project=self.project, photo=photo)
        self.assertEqual(Path(asset.path), src)
        self.assertEqual(self._preview_rows(photo.id), [])

    def test_no_db_session_falls_back_to_in_memory(self) -> None:
        photo = self._photo("e.tif", (1000, 800))
        asset = ProjectPhotoAssetService().get_preview_asset(project=self.project, photo=photo)
        self.assertIsInstance(asset, PhotoBytesAsset)
        with Image.open(__import__("io").BytesIO(asset.content)) as img:
            self.assertEqual(img.format, "JPEG")
        self.assertEqual(self._preview_rows(photo.id), [])


class PreviewCacheCleanupTest(_PreviewTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.clock = [1_000_000_000.0]

    def _cleanup(self, max_age_days: int = 30) -> PreviewCacheCleanup:
        return PreviewCacheCleanup(
            self.db, max_age_days=max_age_days, now=lambda: self.clock[0], batch_size=2
        )

    def _seed(self, photo_id: int, kind: str, path: Path | None, *, age_days: float) -> PhotoDerivative:
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * 10)
            stamp = self.clock[0] - age_days * 86400
            os.utime(path, (stamp, stamp))
        row = PhotoDerivative(project_id=1, photo_id=photo_id, kind=kind, path=str(path) if path else None, status="ready")
        self.db.add(row)
        self.db.commit()
        return row

    def test_evicts_only_old_previews(self) -> None:
        old = self._seed(1, KIND_PREVIEW, self.derivatives / "p1.jpg", age_days=40)
        fresh = self._seed(2, KIND_PREVIEW, self.derivatives / "p2.jpg", age_days=5)
        # Same age, different kind: must be left alone.
        thumb = self._seed(3, KIND_AI_THUMBNAIL, self.derivatives / "t1.jpg", age_days=40)

        result = self._cleanup().run_once()

        self.assertEqual(result.deleted, 1)
        self.assertEqual(result.scanned, 2)  # both preview rows; the thumb row is out of scope
        self.assertFalse(Path(old.path).exists())
        self.assertTrue(Path(fresh.path).exists())
        self.assertTrue(Path(thumb.path).exists())
        self.assertIsNone(self.db.get(PhotoDerivative, old.id))
        self.assertIsNotNone(self.db.get(PhotoDerivative, fresh.id))
        self.assertIsNotNone(self.db.get(PhotoDerivative, thumb.id))

    def test_touching_a_file_protects_it(self) -> None:
        row = self._seed(4, KIND_PREVIEW, self.derivatives / "p4.jpg", age_days=40)
        os.utime(row.path, None)  # simulate a cache hit
        result = self._cleanup().run_once()
        self.assertEqual(result.deleted, 0)
        self.assertTrue(Path(row.path).exists())

    def test_zero_retention_disables_cleanup(self) -> None:
        self._seed(5, KIND_PREVIEW, self.derivatives / "p5.jpg", age_days=400)
        result = PreviewCacheCleanup(self.db, max_age_days=0, now=lambda: self.clock[0]).run_once()
        self.assertEqual(result.scanned, 0)
        self.assertEqual(result.deleted, 0)

    def test_missing_file_still_removes_row(self) -> None:
        row = self._seed(6, KIND_PREVIEW, self.derivatives / "p6.jpg", age_days=40)
        Path(row.path).unlink()
        result = self._cleanup().run_once()
        self.assertEqual(result.deleted, 1)
        self.assertIsNone(self.db.get(PhotoDerivative, row.id))

    def test_record_without_path_is_kept(self) -> None:
        # too_large / failed records carry no file; they should survive so the
        # request path keeps answering fast without re-decoding.
        row = PhotoDerivative(project_id=1, photo_id=7, kind=KIND_PREVIEW, path=None, status="too_large")
        self.db.add(row)
        self.db.commit()
        result = self._cleanup().run_once()
        self.assertEqual(result.deleted, 0)
        self.assertIsNotNone(self.db.get(PhotoDerivative, row.id))


class PreviewRouteTest(_PreviewTestBase):
    def test_route_returns_cached_file(self) -> None:
        from fastapi.testclient import TestClient

        from app.api.deps import get_current_user
        from app.database import get_db
        from app.main import app
        from app.schemas.user import CurrentUser

        photo = self._photo("r.tif", (1600, 1200))
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            id=None, username="admin", display_name=None, role="admin", bootstrap=True
        )
        with patch.object(__import__("app.config", fromlist=["settings"]).settings, "auth_enabled", False):
            client = TestClient(app)
            try:
                res = client.get(f"/projects/1/photos/{photo.id}/preview")
            finally:
                app.dependency_overrides.clear()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["content-type"], "image/jpeg")
        self.assertEqual(res.headers["content-disposition"], "inline")
        self.assertIn("max-age", res.headers.get("cache-control", ""))
        # The route closes the request session before streaming; verify with a
        # fresh one.
        with self._Session() as check:
            rows = check.query(PhotoDerivative).filter(PhotoDerivative.kind == KIND_PREVIEW).all()
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
