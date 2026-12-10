"""Fact evidence (metadata + entity conditions) on in-memory SQLite with real rows."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

import pytest
from sqlalchemy import event

import v3_test_db
from app.models.ai import PhotoAIAnalysis
from app.models.face import FaceDetection, Person, PersonFaceAssignment
from app.photo_understanding.evidence import CONTRADICTED, MATCHED, UNKNOWN
from app.services.search.v3.evidence import FactEvaluator
from app.services.search.v3.grounding import GroundingService, GroundingStatus
from app.services.search.v3.plan_validator import parse_query_plan

NOW = datetime(2026, 12, 9, 14, 0)


def _plan(*conditions, expression=None):
    raw = {
        "version": "3.0",
        "original_query": "x",
        "conditions": list(conditions),
        "expression": expression or {"op": "AND", "children": [{"ref": item["id"]} for item in conditions]},
    }
    return parse_query_plan(raw).plan


def _grounded(db, plan, self_person_id: Optional[int] = 15):
    resolver = (lambda project_id: self_person_id) if self_person_id is not None else None
    return GroundingService(db, project_id=1, self_person_resolver=resolver).ground(plan, now=NOW)


def _evaluate(db, plan, photo_ids, self_person_id: Optional[int] = 15):
    grounded = _grounded(db, plan, self_person_id)
    evaluator = FactEvaluator(db, project_id=1, grounded=grounded)
    return evaluator.evaluate(photo_ids), grounded


def _face(photo_id: int, offset: int) -> FaceDetection:
    return FaceDetection(
        id=photo_id * 10 + offset,
        project_id=1,
        photo_id=photo_id,
        bbox_x=100 * offset,
        bbox_y=100,
        bbox_w=150,
        bbox_h=150,
        status="embedded",
    )


@pytest.fixture()
def library():
    db = v3_test_db.make_session()
    v3_test_db.add_project(db, 1)
    v3_test_db.add_project(db, 2)
    v3_test_db.add_photo(db, 101, taken_at=datetime(2019, 5, 2, 10, 15), city="上海", camera_make="Apple",
                         camera_model="iPhone 15 Pro", mime_type="image/jpeg", iso=100)
    v3_test_db.add_photo(db, 102, taken_at=datetime(2023, 8, 1, 9, 30), city="臺北", camera_make="Xiaomi",
                         camera_model="14", gps_latitude=25.03, gps_longitude=121.56, mime_type="video/mp4", iso=400)
    v3_test_db.add_photo(db, 103, file_name="IMG_101.jpg")
    v3_test_db.add_photo(db, 104, taken_at=datetime(2018, 12, 20, 8, 0), country_name="中国", iso=50)
    v3_test_db.add_photo(db, 105, project_id=2, taken_at=datetime(2019, 5, 2, 10, 15), city="上海")
    v3_test_db.add_photo(db, 106, taken_at=datetime(2019, 1, 15, 12, 0), city="Shanghai")
    db.add(Person(id=15, project_id=1, display_name="我", is_named=True))
    db.add(Person(id=28, project_id=1, display_name="苗苗", normalized_name="苗苗", is_named=True))
    for face in (_face(101, 1), _face(101, 2), _face(102, 1), *(_face(106, index) for index in range(1, 9))):
        db.add(face)
    for face_id, person_id in ((1011, 15), (1012, 28), (1021, 28)):
        db.add(PersonFaceAssignment(project_id=1, person_id=person_id, face_detection_id=face_id,
                                    assignment_status="human_confirmed", assignment_source="test"))
    db.add(PhotoAIAnalysis(id=103, project_id=1, photo_id=103, schema_version="3.0", analysis_revision=1,
                           semantic_payload={"people": {"visible_count": 0, "count_status": "observed"}}))
    db.flush()
    try:
        yield db
    finally:
        db.close()


ALL = [101, 102, 103, 104, 105, 106]


def _statuses(evidence, condition_id, photo_ids=ALL):
    return {photo_id: evidence[photo_id][condition_id].status for photo_id in photo_ids}


def test_capture_time_range_missing_time_and_project_isolation(library) -> None:
    plan = _plan({"id": "t", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "year", "year": 2019}})
    evidence, _ = _evaluate(library, plan, ALL)
    assert _statuses(evidence, "t") == {
        101: MATCHED, 102: CONTRADICTED, 103: UNKNOWN, 104: CONTRADICTED, 105: UNKNOWN, 106: MATCHED,
    }
    assert "not available in this project" in evidence[105]["t"].reason
    assert "no capture time" in evidence[103]["t"].reason
    assert evidence[101]["t"].sources[0].type == "photo.taken_at"


def test_recurring_month_and_season_use_the_calendar_not_a_single_range(library) -> None:
    month = _plan({"id": "m", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "month", "month": 1}})
    evidence, grounded = _evaluate(library, month, [101, 103, 106])
    assert grounded.result_for("m").resolved_value.recurring is True
    assert _statuses(evidence, "m", [101, 103, 106]) == {101: CONTRADICTED, 103: UNKNOWN, 106: MATCHED}

    winter = _plan({"id": "w", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "season", "season": "winter"}})
    evidence, _ = _evaluate(library, winter, [101, 104])
    assert _statuses(evidence, "w", [101, 104]) == {101: CONTRADICTED, 104: MATCHED}

    winter_2018 = _plan({"id": "w", "kind": "metadata", "field": "capture_time", "operator": "in",
                         "value": {"kind": "season", "season": "winter", "year": 2018}})
    evidence, _ = _evaluate(library, winter_2018, [104, 106])
    assert _statuses(evidence, "w", [104, 106]) == {104: MATCHED, 106: MATCHED}


def test_before_and_after_operators(library) -> None:
    plan = _plan({"id": "t", "kind": "metadata", "field": "capture_time", "operator": "before", "value": {"kind": "year", "year": 2019}})
    evidence, _ = _evaluate(library, plan, [101, 103, 104])
    assert _statuses(evidence, "t", [101, 103, 104]) == {101: CONTRADICTED, 103: UNKNOWN, 104: MATCHED}


def test_person_presence_never_infers_absence_from_a_missing_assignment(library) -> None:
    plan = _plan({"id": "me", "kind": "entity", "entity_type": "person", "reference": "self"})
    evidence, grounded = _evaluate(library, plan, [101, 102, 103, 106])
    assert grounded.result_for("me").status == GroundingStatus.RESOLVED
    assert _statuses(evidence, "me", [101, 102, 103, 106]) == {101: MATCHED, 102: UNKNOWN, 103: CONTRADICTED, 106: UNKNOWN}
    assert evidence[101]["me"].sources[0].type == "face_assignment"
    assert "not proof" in evidence[102]["me"].reason
    assert "observed that nobody" in evidence[103]["me"].reason

    named = _plan({"id": "who", "kind": "entity", "entity_type": "person", "reference": "苗苗"})
    evidence, _ = _evaluate(library, named, [101, 102, 106])
    assert _statuses(evidence, "who", [101, 102, 106]) == {101: MATCHED, 102: MATCHED, 106: UNKNOWN}


def test_unbound_person_is_unknown_with_the_grounding_reason(library) -> None:
    plan = _plan({"id": "me", "kind": "entity", "entity_type": "person", "reference": "self"})
    evidence, grounded = _evaluate(library, plan, [101], self_person_id=None)
    assert grounded.result_for("me").status == GroundingStatus.UNRESOLVED
    assert _statuses(evidence, "me", [101]) == {101: UNKNOWN}
    assert evidence[101]["me"].reason == "self_person_not_configured"


def test_place_uses_aliases_and_only_contradicts_on_precise_locations(library) -> None:
    plan = _plan({"id": "p", "kind": "entity", "entity_type": "place", "reference": "上海"})
    evidence, _ = _evaluate(library, plan, [101, 102, 103, 104, 106])
    assert _statuses(evidence, "p", [101, 102, 103, 104, 106]) == {
        101: MATCHED, 102: CONTRADICTED, 103: UNKNOWN, 104: UNKNOWN, 106: MATCHED,
    }
    assert "no precise location" in evidence[104]["p"].reason

    traditional = _plan({"id": "p", "kind": "entity", "entity_type": "place", "reference": "台北"})
    evidence, _ = _evaluate(library, traditional, [101, 102])
    assert _statuses(evidence, "p", [101, 102]) == {101: CONTRADICTED, 102: MATCHED}


def test_camera_value_is_bound_to_the_stored_column(library) -> None:
    condition = {"id": "cam", "kind": "metadata", "field": "camera_make", "operator": "contains", "value": "iPhone"}
    plan = _plan(condition)
    evidence, grounded = _evaluate(library, plan, [101, 102, 103])
    binding = grounded.result_for("cam")
    assert binding.status == GroundingStatus.RESOLVED
    assert binding.resolved_value["columns"] == ["camera_model"]
    assert _statuses(evidence, "cam", [101, 102, 103]) == {101: MATCHED, 102: CONTRADICTED, 103: UNKNOWN}

    unknown_brand = _plan(dict(condition, value="Leica"))
    evidence, grounded = _evaluate(library, unknown_brand, [101, 103])
    assert grounded.result_for("cam").status == GroundingStatus.UNVERIFIED
    assert _statuses(evidence, "cam", [101, 103]) == {101: CONTRADICTED, 103: UNKNOWN}

    excluded = _plan(dict(condition, operator="ne", value="iPhone"))
    evidence, grounded = _evaluate(library, excluded, [101, 102])
    assert grounded.result_for("cam").status == GroundingStatus.NOT_APPLICABLE
    assert _statuses(evidence, "cam", [101, 102]) == {101: CONTRADICTED, 102: MATCHED}


def test_media_type_gps_and_numeric_fields(library) -> None:
    plan = _plan(
        {"id": "media", "kind": "metadata", "field": "media_type", "operator": "eq", "value": "image"},
        {"id": "gps", "kind": "metadata", "field": "has_gps", "operator": "eq", "value": True},
        {"id": "iso", "kind": "metadata", "field": "iso", "operator": "range", "value": [100, 200]},
    )
    evidence, _ = _evaluate(library, plan, [101, 102, 103, 104, 106])
    assert _statuses(evidence, "media", [101, 102, 103]) == {101: MATCHED, 102: CONTRADICTED, 103: UNKNOWN}
    assert _statuses(evidence, "gps", [101, 102, 103]) == {101: CONTRADICTED, 102: MATCHED, 103: CONTRADICTED}
    assert _statuses(evidence, "iso", [101, 102, 103]) == {101: MATCHED, 102: CONTRADICTED, 103: UNKNOWN}
    assert _statuses(evidence, "iso", [104]) == {104: CONTRADICTED}


def test_people_count_treats_detected_faces_as_a_lower_bound(library) -> None:
    over = _plan({"id": "n", "kind": "metadata", "field": "people_count", "operator": "gt", "value": 5})
    evidence, _ = _evaluate(library, over, [101, 103, 106])
    # 101: two faces found is only a lower bound → unknown; 103: an observed
    # zero is an exact statement → contradicted; 106: eight faces → matched.
    assert _statuses(evidence, "n", [101, 103, 106]) == {101: UNKNOWN, 103: CONTRADICTED, 106: MATCHED}
    assert "more people may be present" in evidence[101]["n"].reason

    nobody = _plan({"id": "n", "kind": "metadata", "field": "people_count", "operator": "eq", "value": 0})
    evidence, _ = _evaluate(library, nobody, [103, 106])
    assert _statuses(evidence, "n", [103, 106]) == {103: MATCHED, 106: CONTRADICTED}

    few = _plan({"id": "n", "kind": "metadata", "field": "people_count", "operator": "lte", "value": 5})
    evidence, _ = _evaluate(library, few, [101, 106])
    assert _statuses(evidence, "n", [101, 106]) == {101: UNKNOWN, 106: CONTRADICTED}


def test_file_name_text_is_literal_evidence(library) -> None:
    plan = _plan({"id": "f", "kind": "text", "target": "file_name", "text": "img_101"})
    evidence, _ = _evaluate(library, plan, [101, 103])
    assert _statuses(evidence, "f", [101, 103]) == {101: UNKNOWN, 103: MATCHED}
    assert evidence[103]["f"].sources[0].type == "file_name"


def test_fact_evidence_uses_a_constant_number_of_queries(library) -> None:
    plan = _plan(
        {"id": "t", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "year", "year": 2019}},
        {"id": "me", "kind": "entity", "entity_type": "person", "reference": "self"},
        {"id": "n", "kind": "metadata", "field": "people_count", "operator": "gt", "value": 5},
        {"id": "f", "kind": "text", "target": "any", "text": "x"},
    )
    evaluator = FactEvaluator(library, project_id=1, grounded=_grounded(library, plan))

    def statements_for(photo_ids: List[int]) -> int:
        count = {"n": 0}

        def count_statement(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
            count["n"] += 1

        engine = library.get_bind()
        event.listen(engine, "before_cursor_execute", count_statement)
        try:
            evaluator.evaluate(photo_ids)
        finally:
            event.remove(engine, "before_cursor_execute", count_statement)
        return count["n"]

    few = statements_for([101, 102, 103])
    for index in range(200, 260):
        v3_test_db.add_photo(library, index)
    library.flush()
    many = statements_for(list(range(200, 260)) + [101, 102])
    assert few == many, (few, many)
    assert few <= 5
