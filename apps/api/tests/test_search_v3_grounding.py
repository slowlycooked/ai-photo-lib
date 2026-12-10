"""Grounding tests on in-memory SQLite with real ORM rows (Milestone 2)."""
from __future__ import annotations

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from sqlalchemy import BigInteger, create_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.services.search.v3.grounding import (  # noqa: E402
    GroundingService,
    GroundingStatus,
)
from app.services.search.v3.grounding.person import (  # noqa: E402
    find_named_persons,
    is_self_reference,
    resolve_self_person,
)
from app.services.search.v3.grounding.temporal import resolve_temporal, shift_months  # noqa: E402
from app.services.search.v3.contracts import TemporalSpec  # noqa: E402
from app.services.search.v3.plan_validator import parse_query_plan  # noqa: E402

NOW = datetime(2026, 12, 9, 14, 0)  # naive: interpreted in the configured timezone
SH = ZoneInfo("Asia/Shanghai")


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(type_, compiler, **kw):  # noqa: ANN001
    """SQLite needs INTEGER (not BIGINT) primary keys to autoincrement."""
    return "INTEGER"


def _session():
    from app.database import Base
    from app.models.face import FaceDetection, Person
    from app.models.folder import ProjectFolder
    from app.models.photo import Photo
    from app.models.project import Project

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[
            Project.__table__,
            ProjectFolder.__table__,
            Photo.__table__,
            FaceDetection.__table__,
            Person.__table__,
        ],
    )
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def _person(db, person_id: int, name: str, *, named: bool = True, project_id: int = 1) -> None:
    from app.models.face import Person

    db.add(Person(id=person_id, project_id=project_id, display_name=name,
                  normalized_name=name.lower(), is_named=named))
    db.flush()


def _photo(db, photo_id: int, *, city: str = None, project_id: int = 1) -> None:  # type: ignore[assignment]
    from app.models.photo import Photo

    db.add(Photo(id=photo_id, project_id=project_id, file_path=f"/p/{photo_id}.jpg",
                 file_name=f"{photo_id}.jpg", city=city))
    db.flush()


def _plan(conditions: list, expression=None):
    raw = {
        "version": "3.0",
        "original_query": "q",
        "conditions": conditions,
        "expression": expression or {"op": "AND", "children": [{"ref": item["id"]} for item in conditions]},
        "preferences": [],
    }
    result = parse_query_plan(raw)
    assert result.ok, [issue.to_dict() for issue in result.issues]
    return result.plan


def _person_condition(reference: str, cid: str = "c1") -> dict:
    return {"id": cid, "kind": "entity", "entity_type": "person", "reference": reference}


def _place_condition(reference: str) -> dict:
    return {"id": "c1", "kind": "entity", "entity_type": "place", "reference": reference}


def _time_condition(value: dict, operator: str = "in") -> dict:
    return {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": operator, "value": value}


def _ground(db, plan, **kwargs):
    return GroundingService(db, project_id=kwargs.pop("project_id", 1), **kwargs).ground(plan, now=NOW)


# ── Person grounding ────────────────────────────────────────────────────────
def test_unique_named_person_is_resolved_case_insensitively() -> None:
    with _session() as db:
        _person(db, 7, "Miaomiao")
        _person(db, 8, "阿姨")
        db.commit()
        grounded = _ground(db, _plan([_person_condition("miaomiao")]))

    result = grounded.result_for("c1")
    assert result.status == GroundingStatus.RESOLVED
    assert result.resolved_value["person_id"] == 7
    assert result.evidence_source == "persons.display_name"


def test_several_named_persons_are_ambiguous_with_candidates() -> None:
    with _session() as db:
        _person(db, 1, "苗苗")
        _person(db, 2, "苗苗")
        db.commit()
        result = _ground(db, _plan([_person_condition("苗苗")])).result_for("c1")

    assert result.status == GroundingStatus.AMBIGUOUS
    assert [item["person_id"] for item in result.diagnostics["candidates"]] == [1, 2]


def test_unknown_or_unnamed_person_is_unresolved_not_guessed() -> None:
    with _session() as db:
        _person(db, 5, "小明的同学", named=False)
        _person(db, 6, "苗苗", project_id=2)  # another project must never be bound
        db.commit()
        assert find_named_persons(db, 1, "苗苗") == []
        result = _ground(db, _plan([_person_condition("苗苗")])).result_for("c1")

    assert result.status == GroundingStatus.UNRESOLVED
    assert result.reason == "no_named_person"
    assert result.resolved_value == {"reference": "苗苗"}


def test_person_grounding_without_a_database_is_unresolved() -> None:
    result = _ground(None, _plan([_person_condition("苗苗")])).result_for("c1")
    assert result.status == GroundingStatus.UNRESOLVED and result.reason == "no_database"


def test_self_reference_needs_a_configured_binding() -> None:
    assert is_self_reference("我") and is_self_reference("SELF")
    assert not is_self_reference("苗苗")
    assert resolve_self_person(1, None).reason == "self_person_not_configured"
    assert resolve_self_person(1, lambda project_id: None).reason == "self_person_not_configured"
    assert resolve_self_person(1, lambda project_id: 42).person_id == 42
    assert resolve_self_person(1, _boom).reason == "self_person_resolver_error: RuntimeError"


def _boom(project_id: int) -> int:
    raise RuntimeError("binding store down")


def test_self_person_is_resolved_only_through_the_injected_resolver() -> None:
    plan = _plan([_person_condition("我", "c1"), _person_condition("苗苗", "c2")], expression=["c1", "c2"])
    with _session() as db:
        _person(db, 9, "苗苗")
        _person(db, 11, "我")  # a person literally named 我 is not a self binding
        db.commit()
        unbound = _ground(db, plan)
        bound = _ground(db, plan, self_person_resolver=lambda project_id: 11)

    assert unbound.result_for("c1").status == GroundingStatus.UNRESOLVED
    assert unbound.result_for("c1").reason == "self_person_not_configured"
    assert unbound.result_for("c2").resolved_value["person_id"] == 9
    assert bound.result_for("c1").status == GroundingStatus.RESOLVED
    assert bound.result_for("c1").resolved_value["person_id"] == 11


# ── Geographic grounding ────────────────────────────────────────────────────
def test_place_with_library_location_evidence_is_resolved_within_the_project() -> None:
    with _session() as db:
        _photo(db, 1, city="上海市")
        _photo(db, 2, city="上海市")
        _photo(db, 3, city="巴黎")
        _photo(db, 4, city="上海", project_id=2)
        db.commit()
        shanghai = _ground(db, _plan([_place_condition("上海")])).result_for("c1")
        other_project = _ground(db, _plan([_place_condition("上海")]), project_id=3).result_for("c1")
        paris = _ground(db, _plan([_place_condition("巴黎")])).result_for("c1")

    assert shanghai.status == GroundingStatus.RESOLVED
    assert shanghai.resolved_value["matched_photo_count"] == 2
    assert shanghai.evidence_source == "photo_location_fields"
    assert other_project.status == GroundingStatus.UNVERIFIED  # no cross-project evidence
    assert paris.status == GroundingStatus.RESOLVED and paris.resolved_value["matched_photo_count"] == 1


def test_place_without_library_evidence_stays_unverified_and_keeps_its_type() -> None:
    with _session() as db:
        db.commit()
        plan = _plan([_place_condition("亚特兰蒂斯"), _semantic("c2", "海边")], expression=["c1", "c2"])
        before = plan.model_dump_json()
        grounded = _ground(db, plan)
        result = grounded.result_for("c1")

    assert result.status == GroundingStatus.UNVERIFIED
    assert result.reason == "no_library_location_evidence"
    assert result.resolved_value["matched_photo_count"] == 0
    assert plan.model_dump_json() == before  # never turned into a scene, never stripped


def test_place_grounding_without_a_database_is_unknown() -> None:
    result = _ground(None, _plan([_place_condition("上海")])).result_for("c1")
    assert result.status == GroundingStatus.UNKNOWN and result.reason == "no_database"


def _semantic(cid: str, concept: str) -> dict:
    return {"id": cid, "kind": "semantic", "facet": "scene", "concept": concept}


# ── Temporal grounding ──────────────────────────────────────────────────────
def _resolve(value: dict, operator: str = "in", now: datetime = NOW, timezone: str = "Asia/Shanghai"):
    return resolve_temporal(TemporalSpec.model_validate(value), operator, now=now, timezone=timezone)


def _at(year: int, month: int, day: int, tz=SH) -> datetime:
    return datetime(year, month, day, tzinfo=tz)


def test_shift_months_wraps_years() -> None:
    assert shift_months(2019, 12, 1) == (2020, 1)
    assert shift_months(2020, 1, -1) == (2019, 12)
    assert shift_months(2026, 12, -3) == (2026, 9)


def test_year_month_day_and_absolute_ranges_are_half_open() -> None:
    assert (_r := _resolve({"kind": "year", "year": 2019})).start == _at(2019, 1, 1) and _r.end_exclusive == _at(2020, 1, 1)
    assert _r.recurring is False and _r.timezone == "Asia/Shanghai"
    assert _resolve({"kind": "month", "month": 1, "years_back": 1}).start == _at(2025, 1, 1)
    assert _resolve({"kind": "month", "month": 1, "years_back": 1}).end_exclusive == _at(2025, 2, 1)
    assert _resolve({"kind": "day", "year": 2019, "month": 6, "day": 3}).end_exclusive == _at(2019, 6, 4)
    absolute = _resolve({"kind": "absolute", "start": "2018-01-01", "end": "2021-01-01"})
    assert (absolute.start, absolute.end_exclusive) == (_at(2018, 1, 1), _at(2021, 1, 1))


def test_relative_time_is_computed_in_the_configured_timezone() -> None:
    # 2026-12-31T15:30Z is already 2027-01-01 in Tokyo but still 2026-12-31 in Shanghai.
    utc_new_year = datetime(2026, 12, 31, 15, 30, tzinfo=ZoneInfo("UTC"))
    tokyo = _resolve({"kind": "year", "years_back": 0}, now=utc_new_year, timezone="Asia/Tokyo")
    shanghai = _resolve({"kind": "year", "years_back": 0}, now=utc_new_year, timezone="Asia/Shanghai")

    assert tokyo.start == _at(2027, 1, 1, ZoneInfo("Asia/Tokyo"))
    assert shanghai.start == _at(2026, 1, 1, ZoneInfo("Asia/Shanghai"))
    assert _resolve({"kind": "year", "years_back": 1}).start == _at(2025, 1, 1)


def test_year_less_month_and_season_recur_instead_of_being_pinned() -> None:
    month = _resolve({"kind": "month", "month": 1})
    summer = _resolve({"kind": "season", "season": "summer"})
    winter = _resolve({"kind": "season", "season": "winter"})

    assert month.recurring and (month.start_month, month.end_month_exclusive) == (1, 2)
    assert month.start is None and month.end_exclusive is None
    assert summer.recurring and (summer.start_month, summer.end_month_exclusive) == (6, 9)
    assert winter.recurring and (winter.start_month, winter.end_month_exclusive) == (12, 3)


def test_season_with_a_year_and_winter_across_the_year_boundary() -> None:
    summer = _resolve({"kind": "season", "season": "summer", "year": 2018})
    winter = _resolve({"kind": "season", "season": "winter", "years_back": 0})

    assert (summer.start, summer.end_exclusive) == (_at(2018, 6, 1), _at(2018, 9, 1))
    assert (winter.start, winter.end_exclusive) == (_at(2026, 12, 1), _at(2027, 3, 1))


def test_recent_windows_before_and_after() -> None:
    days = _resolve({"kind": "recent", "days": 14})
    months = _resolve({"kind": "recent", "months": 3})
    before = _resolve({"kind": "year", "year": 2019}, operator="before")
    after = _resolve({"kind": "year", "year": 2019}, operator="after")

    assert days.start == _at(2026, 11, 25) and days.end_exclusive is None
    assert months.start == _at(2026, 9, 9) and months.end_exclusive is None
    assert before.start is None and before.end_exclusive == _at(2019, 1, 1)
    assert after.start == _at(2020, 1, 1) and after.end_exclusive is None


def test_impossible_and_unbounded_descriptions_return_errors() -> None:
    assert isinstance(_resolve({"kind": "day", "year": 2019, "month": 2, "day": 30}), str)
    assert isinstance(_resolve({"kind": "absolute", "start": "not-a-date"}), str)
    assert isinstance(_resolve({"kind": "recent"}), str)
    assert isinstance(_resolve({"kind": "year", "year": 2019}, operator="since"), str)
    assert isinstance(_resolve({"kind": "absolute"}, operator="after"), str)


def test_months_back_resolves_to_a_previous_calendar_month() -> None:
    last = _resolve({"kind": "month", "months_back": 1})
    earlier = _resolve({"kind": "month", "months_back": 13})

    assert (last.start, last.end_exclusive) == (_at(2026, 11, 1), _at(2026, 12, 1))
    assert earlier.start == _at(2025, 11, 1) and last.descriptor == "month:2026-11"


def test_time_condition_grounding_uses_the_calendar_and_reports_errors() -> None:
    ok = _ground(None, _plan([_time_condition({"kind": "year", "year": 2019})])).result_for("c1")
    broken = _ground(None, _plan([_time_condition({"kind": "day", "year": 2019, "month": 2, "day": 30})])).result_for("c1")

    assert ok.status == GroundingStatus.RESOLVED and ok.evidence_source == "calendar"
    assert ok.resolved_value.start == _at(2019, 1, 1)
    assert ok.to_dict()["resolved_value"]["end_exclusive"] == "2020-01-01T00:00:00+08:00"
    assert broken.status == GroundingStatus.UNRESOLVED and "calendar" in broken.reason


# ── Plan integrity and non-entity conditions ────────────────────────────────
def test_grounding_never_modifies_the_plan_or_its_expression() -> None:
    conditions = [
        _time_condition({"kind": "year", "year": 2019}),
        _person_condition("我", "c2"),
        dict(_place_condition("上海"), id="c3"),
        _semantic("c4", "夜景"),
        {"id": "c5", "kind": "text", "text": "外滩", "source_text": "外滩"},
        {"id": "c6", "kind": "relation", "predicate": "wears", "arguments": {"actor": "c2", "attribute": "c4"}},
    ]
    plan = _plan(conditions, expression=["c1", "c2", "c3", "c4", "c5", "c6"])
    before = plan.model_dump_json()

    grounded = _ground(None, plan)

    assert plan.model_dump_json() == before
    assert grounded.plan is plan
    assert json.loads(before)["expression"]["children"][0]["ref"] == "c1"
    assert [item["condition_id"] for item in grounded.to_debug_list()] == ["c1", "c2", "c3", "c4", "c5", "c6"]
    assert grounded.by_status(GroundingStatus.NOT_APPLICABLE) and all(
        item.condition_id in {"c4", "c5", "c6"} for item in grounded.by_status(GroundingStatus.NOT_APPLICABLE)
    )
    assert grounded.result_for("c2").reason == "self_person_not_configured"
    assert grounded.result_for("c3").status == GroundingStatus.UNKNOWN


def test_non_time_metadata_is_a_deterministic_fact() -> None:
    fact = {"id": "c1", "kind": "metadata", "field": "iso", "operator": "gte", "value": 100}
    result = _ground(None, _plan([fact])).result_for("c1")
    assert result.status == GroundingStatus.NOT_APPLICABLE and result.reason == "deterministic_fact"


def test_camera_reference_binds_to_the_column_that_stores_it() -> None:
    """R7: "iPhone" stated as a make binds to camera_model, where the library keeps it."""
    from app.models.photo import Photo

    with _session() as db:
        db.add(Photo(id=1, project_id=1, file_path="/p/1.jpg", file_name="1.jpg",
                     camera_make="Apple", camera_model="iPhone 13 Pro"))
        db.add(Photo(id=2, project_id=1, file_path="/p/2.jpg", file_name="2.jpg",
                     camera_make="SONY", camera_model="ILCE-7M3"))
        db.add(Photo(id=3, project_id=2, file_path="/p/3.jpg", file_name="3.jpg",
                     camera_make="Apple", camera_model="iPhone 15"))
        db.commit()
        results = {
            value: _ground(db, _plan([{"id": "c1", "kind": "metadata", "field": "camera_make",
                                       "operator": "contains", "value": value}])).result_for("c1")
            for value in ("iPhone", "ｉＰｈｏｎｅ", "apple", "Pixel")
        }
    for value in ("iPhone", "ｉＰｈｏｎｅ"):
        assert results[value].status == GroundingStatus.RESOLVED
        assert results[value].resolved_value["columns"] == ["camera_model"]
        assert results[value].resolved_value["matched_photo_count"] == 1  # project 2 is not counted
    assert results["apple"].resolved_value["columns"] == ["camera_make"]
    assert results["Pixel"].status == GroundingStatus.UNVERIFIED  # no brand dictionary


def test_camera_value_without_a_database_is_unknown_not_unverified() -> None:
    camera = {"id": "c1", "kind": "metadata", "field": "camera_make", "operator": "contains", "value": "iPhone"}
    result = _ground(None, _plan([camera])).result_for("c1")
    assert result.status == GroundingStatus.UNKNOWN and result.reason == "no_database"
    assert result.resolved_value == {"references": ["iPhone"]}


def test_camera_exclusion_is_not_bound() -> None:
    camera = {"id": "c1", "kind": "metadata", "field": "camera_model", "operator": "ne", "value": "iPhone"}
    result = _ground(None, _plan([camera])).result_for("c1")
    assert result.status == GroundingStatus.NOT_APPLICABLE
    assert result.reason == "exclusion_is_evaluated_on_stored_values"


@pytest.mark.parametrize("status", list(GroundingStatus))
def test_every_grounding_status_has_a_stable_value(status: GroundingStatus) -> None:
    assert status.value == status.name.lower()
