from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models.photo import Photo  # noqa: E402
from app.services.search.app_service import search_photos  # noqa: E402
from app.services.search.filename_exact_recall import (  # noqa: E402
    is_exact_filename_query,
)


_TEST_SCHEMA = (
    """
    CREATE TABLE photos (
      id INTEGER PRIMARY KEY, project_id BIGINT NOT NULL,
      file_path TEXT NOT NULL, file_name TEXT NOT NULL,
      file_hash TEXT, file_size BIGINT, file_mtime_ns BIGINT, mime_type TEXT,
      width INTEGER, height INTEGER, taken_at TIMESTAMP, exif JSON,
      thumbnail_path TEXT, status TEXT NOT NULL DEFAULT 'pending',
      gps_latitude FLOAT, gps_longitude FLOAT, gps_altitude FLOAT,
      country_code TEXT, country_name TEXT, admin1 TEXT, admin2 TEXT,
      city TEXT, district TEXT, formatted_address TEXT, location_source TEXT,
      location_resolved_at TIMESTAMP, camera_make TEXT, camera_model TEXT,
      lens_model TEXT, focal_length TEXT, aperture TEXT, exposure_time TEXT,
      iso INTEGER, orientation INTEGER, folder_id BIGINT, relative_path TEXT,
      folder_path TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
      updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL, deleted_at TIMESTAMP
    )
    """,
    """
    CREATE TABLE photo_ai_analysis (
      id INTEGER PRIMARY KEY, project_id BIGINT NOT NULL, photo_id BIGINT NOT NULL,
      model_name TEXT, model_version TEXT, caption TEXT, ocr_text TEXT,
      scene_tags JSON, object_tags JSON, activity_tags JSON, quality_tags JSON,
      location_clues JSON, search_keywords JSON, semantic_concepts JSON,
      people_count INTEGER, confidence FLOAT, raw_result JSON,
      schema_version TEXT NOT NULL DEFAULT 'legacy',
      analysis_revision INTEGER NOT NULL DEFAULT 0,
      semantic_payload JSON, prompt_version TEXT,
      input_image_hash TEXT, source_file_hash TEXT,
      analysis_status TEXT NOT NULL DEFAULT 'ready', analysis_completeness TEXT,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
      updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE face_detections (
      id INTEGER PRIMARY KEY, project_id BIGINT NOT NULL, photo_id BIGINT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending'
    )
    """,
)


class FilenameExactSearchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = TemporaryDirectory()
        database_path = Path(self._temp_dir.name) / "filename-search.db"
        self._engine = create_engine(f"sqlite:///{database_path}")
        with self._engine.begin() as connection:
            for statement in _TEST_SCHEMA:
                connection.exec_driver_sql(statement)
        with self._engine.begin() as connection:
            connection.exec_driver_sql(
                """
                INSERT INTO photos (id, project_id, file_path, file_name, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (1, 1, "/library/IMG_1234.JPG", "IMG_1234.JPG", "pending"),
                    (2, 1, "/library/IMG_1234 copy.JPG", "IMG_1234 copy.JPG", "indexed"),
                    (3, 1, "/library/IMG_12345.JPG", "IMG_12345.JPG", "indexed"),
                    (4, 2, "/other/IMG_1234.JPG", "IMG_1234.JPG", "indexed"),
                ],
            )
        self.db = Session(self._engine)

    def tearDown(self) -> None:
        self.db.close()
        self._engine.dispose()
        self._temp_dir.cleanup()

    def test_detects_standalone_filenames_but_not_descriptions_or_paths(self) -> None:
        for query in ("IMG_1234.JPG", " archive.tar.gz ", "DSC_0001.heic"):
            with self.subTest(query=query):
                self.assertTrue(is_exact_filename_query(query))

        for query in ("IMG_1234", "a photo.jpg on the beach", "/tmp/IMG_1234.JPG"):
            with self.subTest(query=query):
                self.assertFalse(is_exact_filename_query(query))

    def test_returns_only_complete_filename_matches_without_ai_analysis(self) -> None:
        with (
            patch(
                "app.services.search.search_plan_builder.resolve_search_query_plan",
                side_effect=AssertionError("filename query must not invoke semantic planning"),
            ),
            patch(
                "app.services.search.vector_recall.VectorRecallService.search",
                side_effect=AssertionError("filename query must not invoke vector search"),
            ),
            patch(
                "app.services.search.result_hydrator.should_include_search_debug_payload",
                return_value=True,
            ),
        ):
            total, items, debug = search_photos(
                self.db,
                "img_1234.jpg",
                project_id=1,
                debug=True,
            )

        self.assertEqual(total, 1)
        self.assertEqual([item["photo_id"] for item in items], [1])
        self.assertEqual(items[0]["file_name"], "IMG_1234.JPG")
        self.assertEqual(items[0]["match_source"], ["filename_exact"])
        self.assertEqual(items[0]["vector_score"], 0.0)
        self.assertEqual(debug["path"], "filename-exact")
        self.assertFalse(debug["semantic_search"])

    def test_near_filename_matches_are_not_returned(self) -> None:
        total, items, _ = search_photos(self.db, "IMG_12345.JPG", project_id=1)

        self.assertEqual(total, 1)
        self.assertEqual([item["photo_id"] for item in items], [3])


if __name__ == "__main__":
    unittest.main()
