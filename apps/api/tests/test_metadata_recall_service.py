from __future__ import annotations

import os
from datetime import date, datetime

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from sqlalchemy import BigInteger  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402

from app.services.search.metadata_recall import (  # noqa: E402
    MetadataRecallService,
    _coerce_datetime_boundary,
)


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(type_, compiler, **kw):  # noqa: ANN001
    """SQLite needs INTEGER (not BIGINT) primary keys to autoincrement."""
    return "INTEGER"


def test_coerce_datetime_boundary_accepts_iso_date_string() -> None:
    result = _coerce_datetime_boundary("2025-01-01")

    assert result == datetime(2025, 1, 1, 0, 0, 0)


def test_coerce_datetime_boundary_accepts_iso_datetime_string() -> None:
    result = _coerce_datetime_boundary("2025-01-01T12:34:56")

    assert result == datetime(2025, 1, 1, 12, 34, 56)


def test_coerce_datetime_boundary_accepts_date_and_datetime_instances() -> None:
    from_date = _coerce_datetime_boundary(date(2025, 1, 2))
    from_datetime = _coerce_datetime_boundary(datetime(2025, 1, 2, 3, 4, 5))

    assert from_date == datetime(2025, 1, 2, 0, 0, 0)
    assert from_datetime == datetime(2025, 1, 2, 3, 4, 5)


def test_coerce_datetime_boundary_returns_none_for_invalid_input() -> None:
    assert _coerce_datetime_boundary("not-a-date") is None
    assert _coerce_datetime_boundary(123) is None


def _build_photo(
    photo_id: int,
    *,
    country_name: str | None = None,
    admin1: str | None = None,
    city: str | None = None,
) -> "Photo":
    from app.models.photo import Photo

    return Photo(
        id=photo_id,
        project_id=1,
        file_path=f"/photos/{photo_id}.jpg",
        file_name=f"{photo_id}.jpg",
        country_name=country_name,
        admin1=admin1,
        city=city,
        gps_latitude=None,
        gps_longitude=None,
    )


def test_place_term_matches_script_and_language_variants() -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base
    from app.models.folder import ProjectFolder
    from app.models.photo import Photo
    from app.models.project import Project

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[Project.__table__, ProjectFolder.__table__, Photo.__table__],
    )
    SessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, future=True
    )

    with SessionLocal() as db:
        db.add_all(
            [
                _build_photo(1, country_name="臺灣", city="臺北市"),
                _build_photo(2, country_name="日本", city="東京都"),
                _build_photo(3, country_name="中国", city="上海市"),
                _build_photo(4, admin1="沖縄県"),
            ]
        )
        db.commit()

        service = MetadataRecallService(db, 1)

        # Simplified query matches traditional/Japanese stored scripts.
        assert service.place_term_exists("台湾") is True
        assert service.place_term_exists("冲绳") is True
        assert service.place_term_exists("东京") is True  # matches 東京都
        assert service.place_term_exists("巴黎") is False

        ids = service.resolve_photo_ids({"place_terms": ["台湾"]})
        assert ids == {1}

        okinawa_ids = service.resolve_photo_ids({"place_terms": ["冲绳"]})
        assert okinawa_ids == {4}
