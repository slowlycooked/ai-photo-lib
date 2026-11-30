from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.models.photo import Photo  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.project_library_path import ProjectLibraryPath  # noqa: E402
from app.services.scanner import (  # noqa: E402
    PreparedScanFile,
    StructuredExif,
    _persist_prepared_file,
    scan_project,
)


class ScannerIncrementalTest(unittest.TestCase):
    def setUp(self) -> None:
        self._db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._db_file.close()
        self._engine = create_engine(
            f"sqlite:///{self._db_file.name}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        self._SessionLocal = sessionmaker(
            bind=self._engine,
            autocommit=False,
            autoflush=False,
            future=True,
        )
        Project.__table__.create(self._engine)
        ProjectLibraryPath.__table__.create(self._engine)
        Photo.__table__.create(self._engine)

        self._tmpdir = tempfile.TemporaryDirectory()
        self._library = Path(self._tmpdir.name) / "library"
        self._thumbs = Path(self._tmpdir.name) / "thumbs"
        self._library.mkdir(parents=True, exist_ok=True)
        self._thumbs.mkdir(parents=True, exist_ok=True)

        db = self._SessionLocal()
        db.add(
            Project(
                id=1,
                name="Project A",
                description=None,
                photo_library_path=str(self._library),
                thumbnail_path=str(self._thumbs),
                is_default=True,
            )
        )
        db.commit()
        db.close()

    def tearDown(self) -> None:
        self._engine.dispose()
        self._tmpdir.cleanup()
        if os.path.exists(self._db_file.name):
            os.unlink(self._db_file.name)

    def _add_photo_row(
        self,
        photo_id: int,
        name: str,
        *,
        file_hash: str | None,
        file_size: int | None,
        file_mtime_ns: int | None,
    ) -> None:
        path = self._library / name
        db = self._SessionLocal()
        db.add(
            Photo(
                id=photo_id,
                project_id=1,
                file_path=str(path),
                file_name=name,
                status="pending",
                file_hash=file_hash,
                file_size=file_size,
                file_mtime_ns=file_mtime_ns,
            )
        )
        db.commit()
        db.close()

    def test_incremental_scan_skips_unchanged_files(self) -> None:
        (self._library / "a.jpg").write_bytes(b"fake-image")
        stat = (self._library / "a.jpg").stat()
        self._add_photo_row(
            1,
            "a.jpg",
            file_hash="hash-a",
            file_size=stat.st_size,
            file_mtime_ns=stat.st_mtime_ns,
        )
        db = self._SessionLocal()

        with patch(
            "app.services.scanner._prepare_scan_file_with_retries"
        ) as prepare_mock, patch(
            "app.services.scanner._persist_prepared_file"
        ) as persist_mock, patch(
            "app.services.scanner.cleanup_missing_project_photos"
        ), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ):
            state = scan_project(db, 1)

        prepare_mock.assert_not_called()
        persist_mock.assert_not_called()
        self.assertEqual(state["discovered_count"], 1)
        self.assertEqual(state["skipped_unchanged"], 1)
        self.assertEqual(state["inserted"], 0)
        self.assertEqual(state["updated"], 0)
        self.assertEqual(state["errors"], 0)
        self.assertEqual(state["current_stage"], "done")
        db.close()

    def test_incremental_scan_reprocesses_files_with_stale_mtime(self) -> None:
        (self._library / "a.jpg").write_bytes(b"fake-image")
        stat = (self._library / "a.jpg").stat()
        self._add_photo_row(
            1,
            "a.jpg",
            file_hash="hash-a",
            file_size=stat.st_size,
            file_mtime_ns=stat.st_mtime_ns - 1,
        )
        db = self._SessionLocal()

        def fake_prepare(file_path, **kwargs):
            return PreparedScanFile(
                path=file_path,
                path_str=str(file_path),
                relative_path=file_path.name,
                folder_path="",
                file_hash="hash-a",
                file_size=stat.st_size,
                mime_type="image/jpeg",
                width=32,
                height=24,
                exif=StructuredExif(),
                thumbnail_path=str(self._thumbs / "a.jpg"),
                action="upsert",
                latency_ms=1,
            )

        def fake_persist(session, prepared, state, project_id):
            state["inserted"] += 1

        with patch(
            "app.services.scanner._prepare_scan_file_with_retries",
            side_effect=fake_prepare,
        ), patch(
            "app.services.scanner._persist_prepared_file",
            side_effect=fake_persist,
        ), patch(
            "app.services.scanner.cleanup_missing_project_photos"
        ), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ):
            state = scan_project(db, 1)

        self.assertEqual(state["skipped_unchanged"], 0)
        self.assertEqual(state["prepared_count"], 1)
        self.assertEqual(state["inserted"], 1)
        db.close()

    def test_incremental_scan_requires_recorded_hash_before_skipping(self) -> None:
        (self._library / "a.jpg").write_bytes(b"fake-image")
        stat = (self._library / "a.jpg").stat()
        # Legacy row: fingerprint columns never backfilled — must hash once.
        self._add_photo_row(
            1,
            "a.jpg",
            file_hash=None,
            file_size=stat.st_size,
            file_mtime_ns=stat.st_mtime_ns,
        )
        db = self._SessionLocal()

        def fake_prepare(file_path, **kwargs):
            return PreparedScanFile(
                path=file_path,
                path_str=str(file_path),
                relative_path=file_path.name,
                folder_path="",
                file_hash="hash-a",
                file_size=stat.st_size,
                mime_type="image/jpeg",
                width=32,
                height=24,
                exif=StructuredExif(),
                thumbnail_path=str(self._thumbs / "a.jpg"),
                action="upsert",
                latency_ms=1,
            )

        def fake_persist(session, prepared, state, project_id):
            state["inserted"] += 1

        with patch(
            "app.services.scanner._prepare_scan_file_with_retries",
            side_effect=fake_prepare,
        ), patch(
            "app.services.scanner._persist_prepared_file",
            side_effect=fake_persist,
        ), patch(
            "app.services.scanner.cleanup_missing_project_photos"
        ), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ):
            state = scan_project(db, 1)

        self.assertEqual(state["skipped_unchanged"], 0)
        self.assertEqual(state["prepared_count"], 1)
        db.close()

    def test_persist_refresh_records_mtime_fingerprint(self) -> None:
        path = self._library / "a.jpg"
        path.write_bytes(b"fake-image")
        db = self._SessionLocal()
        photo = Photo(
            id=1,
            project_id=1,
            file_path=str(path),
            file_name="a.jpg",
            status="pending",
            file_hash="hash-a",
            file_size=10,
            file_mtime_ns=None,
            thumbnail_path=str(self._thumbs / "a.jpg"),
        )
        db.add(photo)
        db.commit()

        prepared = PreparedScanFile(
            path=path,
            path_str=str(path),
            relative_path="a.jpg",
            folder_path=None,
            file_hash="hash-a",
            file_size=10,
            mime_type=None,
            width=None,
            height=None,
            exif=StructuredExif(),
            thumbnail_path=str(self._thumbs / "a.jpg"),
            action="refresh",
            latency_ms=1,
            file_mtime_ns=123_456_789,
        )
        state = {
            "inserted": 0,
            "updated": 0,
            "errors": 0,
        }
        with patch("app.services.scanner.resolve_photo_location", return_value=False):
            _persist_prepared_file(db, prepared, state, 1)

        self.assertEqual(photo.file_mtime_ns, 123_456_789)
        self.assertEqual(photo.file_size, 10)
        self.assertEqual(state["updated"], 1)
        db.rollback()
        db.close()


if __name__ == "__main__":
    unittest.main()
