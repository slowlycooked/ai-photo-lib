from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from app.services.project_photo_asset_service import ProjectPhotoAssetService


def _jpeg(path: Path, width: int, height: int) -> None:
    Image.new("RGB", (width, height), "rgb(120, 120, 120)").save(path, "JPEG")


def test_size_tier_generates_smaller_cache_and_falls_back_to_base(tmp_path):
    root = tmp_path / "thumbs"
    root.mkdir()
    original = tmp_path / "source.jpg"
    original.write_bytes(b"unused")
    base = root / "base.jpg"
    _jpeg(base, 320, 200)

    project = SimpleNamespace(id=1, thumbnail_path=str(root), photo_library_path=str(tmp_path))
    photo = SimpleNamespace(
        id=42,
        file_path=str(original),
        thumbnail_path=str(base),
        updated_at="2026-12-11T00:00:00Z",
        created_at="2026-12-11T00:00:00Z",
        mime_type="image/jpeg",
        file_name="source.jpg",
    )
    service = ProjectPhotoAssetService()

    asset = service.get_thumbnail_asset(project=project, photo=photo, size=160)
    small = Path(asset.path)

    assert small.parent == root
    assert small != base
    with Image.open(small) as image:
        assert image.size == (160, 100)
    assert asset.headers["Cache-Control"].startswith("private")

    repeat = service.get_thumbnail_asset(project=project, photo=photo, size=160)
    assert Path(repeat.path) == small


def test_requested_larger_size_returns_existing_base_without_upscale(tmp_path):
    root = tmp_path / "thumbs"
    root.mkdir()
    original = tmp_path / "source.jpg"
    original.write_bytes(b"unused")
    base = root / "base.jpg"
    _jpeg(base, 320, 200)
    project = SimpleNamespace(id=1, thumbnail_path=str(root), photo_library_path=str(tmp_path))
    photo = SimpleNamespace(
        id=43,
        file_path=str(original),
        thumbnail_path=str(base),
        updated_at="2026-12-11T00:00:00Z",
        created_at="2026-12-11T00:00:00Z",
        mime_type="image/jpeg",
        file_name="source.jpg",
    )

    asset = ProjectPhotoAssetService().get_thumbnail_asset(
        project=project,
        photo=photo,
        size=1280,
    )

    assert Path(asset.path) == base
