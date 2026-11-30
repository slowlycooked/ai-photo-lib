"""Regression tests for batch-3 hardening:

* preview conversion downscales and rejects oversized sources
* thumbnail generation writes atomically (no leftover temp files)
* TRACE request-body logging redacts credential-bearing paths
"""

from __future__ import annotations

import io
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

from PIL import Image  # noqa: E402

from app.main import _BODY_LOG_REDACTED_RE  # noqa: E402
from app.models.photo import Photo  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.services import thumbnail as thumbnail_module  # noqa: E402
from app.services.project_photo_asset_service import (  # noqa: E402
    PhotoBytesAsset,
    PhotoPreviewConversionError,
    ProjectPhotoAssetService,
)


class PreviewConversionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = self._dir.name

    def tearDown(self) -> None:
        self._dir.cleanup()

    def _preview(self, file_name: str, size: tuple[int, int], fmt: str = "PNG"):
        path = Path(self.root) / file_name
        Image.new("RGB", size, (10, 20, 30)).save(path, fmt)
        project = Project(id=1, name="p", photo_library_path=self.root, thumbnail_path=self.root)
        # A mime type outside _INLINE_MIME forces the conversion path, like HEIC.
        photo = Photo(
            id=1,
            project_id=1,
            file_path=str(path),
            file_name=file_name,
            mime_type="image/tiff",
        )
        return ProjectPhotoAssetService().get_preview_asset(project=project, photo=photo)

    def test_large_source_is_downscaled(self) -> None:
        asset = self._preview("big.tif", (4000, 3000), fmt="TIFF")
        self.assertIsInstance(asset, PhotoBytesAsset)
        with Image.open(io.BytesIO(asset.content)) as out:
            self.assertEqual(out.format, "JPEG")
            self.assertLessEqual(max(out.size), ProjectPhotoAssetService._PREVIEW_MAX_EDGE)
            self.assertEqual(out.size, (2560, 1920))

    def test_small_source_is_not_upscaled(self) -> None:
        asset = self._preview("small.tif", (800, 600), fmt="TIFF")
        with Image.open(io.BytesIO(asset.content)) as out:
            self.assertEqual(out.size, (800, 600))

    def test_oversized_source_is_rejected_before_decode(self) -> None:
        with patch.object(ProjectPhotoAssetService, "_PREVIEW_MAX_SOURCE_PIXELS", 1000):
            with self.assertRaises(PhotoPreviewConversionError) as ctx:
                self._preview("huge.tif", (100, 100), fmt="TIFF")
        self.assertIn("too large", str(ctx.exception))


class ThumbnailAtomicWriteTest(unittest.TestCase):
    def setUp(self) -> None:
        self._src = tempfile.TemporaryDirectory()
        self._thumbs = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self._src.cleanup()
        self._thumbs.cleanup()

    def test_thumbnail_written_without_temp_leftovers(self) -> None:
        src = Path(self._src.name) / "a.jpg"
        Image.new("RGB", (1200, 900), (1, 2, 3)).save(src, "JPEG")
        out = thumbnail_module.generate_thumbnail(
            str(src), project_id=1, thumbnail_root=self._thumbs.name
        )
        self.assertIsNotNone(out)
        with Image.open(out) as img:
            self.assertEqual(img.format, "JPEG")
        leftovers = [p for p in Path(self._thumbs.name).rglob("*.tmp")]
        self.assertEqual(leftovers, [])

    def test_failed_save_removes_temp_file_and_keeps_no_thumbnail(self) -> None:
        src = Path(self._src.name) / "b.jpg"
        Image.new("RGB", (100, 100)).save(src, "JPEG")

        def boom(*args, **kwargs):
            raise OSError("disk full")

        with patch("app.services.thumbnail.os.replace", side_effect=boom):
            out = thumbnail_module.generate_thumbnail(
                str(src), project_id=1, thumbnail_root=self._thumbs.name
            )
        self.assertIsNone(out)
        files = [p for p in Path(self._thumbs.name).rglob("*") if p.is_file()]
        self.assertEqual(files, [])


class TraceBodyRedactionTest(unittest.TestCase):
    def test_sensitive_paths_are_redacted(self) -> None:
        for path in (
            "/auth/login",
            "/users",
            "/users/3",
            "/settings/ai-profiles",
            "/settings/ai-profiles/2",
            "/projects/7/embedding-settings",
            "/projects/7/query-planner-settings",
            "/projects/7/query-planner-settings/test",
        ):
            self.assertIsNotNone(_BODY_LOG_REDACTED_RE.match(path), path)

    def test_ordinary_paths_are_not_redacted(self) -> None:
        for path in (
            "/projects/7/search",
            "/projects/7/photos/batch-delete",
            "/settings/debug",
            "/authx",
            "/usersettings",
        ):
            self.assertIsNone(_BODY_LOG_REDACTED_RE.match(path), path)


if __name__ == "__main__":
    unittest.main()
