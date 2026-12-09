from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.models.derivative import PhotoDerivative
from app.models.face import FaceDetection, Person, PersonFaceAssignment
from app.models.semantic_index import PhotoObjectPersonBinding
from app.photo_understanding.constants import (
    BINDING_CREATED_BY_AUTO,
    BINDING_CREATED_BY_USER,
    BINDING_METHOD_REGION,
    BINDING_METHOD_SINGLE,
    BINDING_METHOD_USER,
    BINDING_STATUS_PROBABLE,
    BINDING_STATUS_STALE,
    BINDING_STATUS_VERIFIED,
)
from app.photo_understanding.grounding import (
    FaceBox,
    GroundingUnavailableError,
    confirm_binding,
    delete_user_binding,
    derive_object_person_bindings,
    list_bindings,
    normalized_face_boxes,
    refresh_auto_bindings,
    resolve_person_objects,
)


def _payload(regions=("left", "right"), person_count=2):
    objects = []
    for index in range(1, person_count + 1):
        obj = {"id": f"o{index}", "concept": "人物", "kind": "person"}
        if regions and len(regions) >= index:
            side = regions[index - 1]
            if side == "left":
                obj["region"] = {"x": 0.0, "y": 0.1, "width": 0.5, "height": 0.9}
            elif side == "right":
                obj["region"] = {"x": 0.5, "y": 0.1, "width": 0.5, "height": 0.9}
        objects.append(obj)
    objects.append({"id": "k", "concept": "风筝"})
    return {"caption": "两个人在海边放风筝", "objects": objects}


def _face(face_id: int, x: float, y: float, size: float = 0.1) -> FaceBox:
    return FaceBox(face_detection_id=face_id, x=x, y=y, width=size, height=size)


# ── pure derivation ──────────────────────────────────────────────────────────


def test_region_containing_exactly_one_face_gives_a_probable_binding() -> None:
    bindings = derive_object_person_bindings(
        _payload(), [_face(11, 0.2, 0.2), _face(12, 0.7, 0.2)]
    )

    assert [(b.object_id, b.face_detection_id, b.method, b.status) for b in bindings] == [
        ("o1", 11, BINDING_METHOD_REGION, BINDING_STATUS_PROBABLE),
        ("o2", 12, BINDING_METHOD_REGION, BINDING_STATUS_PROBABLE),
    ]
    assert all(b.status != BINDING_STATUS_VERIFIED for b in bindings)


def test_several_faces_are_never_bound_by_order_or_closeness() -> None:
    payload = _payload(regions=())

    assert derive_object_person_bindings(payload, [_face(11, 0.2, 0.2), _face(12, 0.7, 0.2)]) == []
    # One region-less person object among several faces: still ambiguous.
    assert derive_object_person_bindings(_payload(regions=(), person_count=1), [_face(11, 0.2, 0.2), _face(12, 0.7, 0.2)]) == []


def test_region_holding_two_faces_is_ambiguous() -> None:
    payload = _payload(regions=("left",), person_count=1)
    payload["objects"][0]["region"] = {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0}

    assert derive_object_person_bindings(payload, [_face(11, 0.2, 0.2), _face(12, 0.7, 0.2)]) == []


def test_single_face_and_single_person_object_is_unambiguous_but_only_probable() -> None:
    bindings = derive_object_person_bindings(_payload(regions=(), person_count=1), [_face(11, 0.2, 0.2)])

    assert [(b.object_id, b.face_detection_id, b.method) for b in bindings] == [("o1", 11, BINDING_METHOD_SINGLE)]
    assert bindings[0].status == BINDING_STATUS_PROBABLE


def test_no_faces_or_no_person_objects_means_no_binding() -> None:
    assert derive_object_person_bindings(_payload(), []) == []
    assert derive_object_person_bindings({"caption": "x", "objects": [{"id": "o1", "concept": "风筝"}]}, [_face(1, 0.1, 0.1)]) == []


def test_one_face_cannot_be_bound_to_two_person_objects() -> None:
    payload = _payload(regions=("left", "left"), person_count=2)
    payload["objects"][1]["region"] = {"x": 0.0, "y": 0.0, "width": 0.5, "height": 1.0}

    bindings = derive_object_person_bindings(payload, [_face(11, 0.2, 0.2)])

    assert [b.object_id for b in bindings] == ["o1"]


# ── persistence ──────────────────────────────────────────────────────────────


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    try:
        yield session
    finally:
        session.close()


def _photo(db: Session):
    return db.get(v3_test_db.photo_models.Photo, 101)


def _add_detection(db: Session, detection_id: int, photo_id: int, x: int, y: int, status: str = "embedded") -> None:
    db.add(
        FaceDetection(
            id=detection_id,
            project_id=1,
            photo_id=photo_id,
            bbox_x=x,
            bbox_y=y,
            bbox_w=200,
            bbox_h=200,
            status=status,
        )
    )
    db.flush()


def _add_analysis(db: Session, photo_id: int, payload, revision: int = 1):
    analysis = v3_test_db.ai_models.PhotoAIAnalysis(
        id=photo_id,
        project_id=1,
        photo_id=photo_id,
        caption=payload["caption"],
        schema_version="3.0",
        analysis_revision=revision,
        semantic_payload=payload,
    )
    db.add(analysis)
    db.flush()
    return analysis


def test_normalized_face_boxes_follow_the_scanned_image_space(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=4000, height=3000)
    _add_detection(db, 11, 101, x=200, y=300)
    _add_detection(db, 12, 101, x=1200, y=300)
    _add_detection(db, 13, 101, x=100, y=100, status="failed")
    _add_detection(db, 14, 101, x=900, y=900, status="disappeared")

    # Without a work image the original dimensions are used.
    boxes = normalized_face_boxes(db, project_id=1, photo_id=101, photo=db.get(v3_test_db.photo_models.Photo, 101))
    assert boxes is not None and [box.face_detection_id for box in boxes] == [11, 12]
    assert boxes[0].x == pytest.approx(0.05) and boxes[0].width == pytest.approx(0.05)

    # The scan runs on the 2000x1500 work image: boxes are relative to it.
    db.add(PhotoDerivative(project_id=1, photo_id=101, kind="face_work_image", width=2000, height=1500))
    db.flush()
    boxes = normalized_face_boxes(db, project_id=1, photo_id=101)
    assert boxes is not None
    assert boxes[0].x == pytest.approx(0.1) and boxes[0].center == pytest.approx((0.15, 0.26666666666666666))

    # Unknown image size → unknown boxes (no guessing).
    v3_test_db.add_photo(db, 102, width=None, height=None)
    assert normalized_face_boxes(db, project_id=1, photo_id=102) is None


def test_refresh_recomputes_auto_bindings_and_is_idempotent(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    _add_detection(db, 12, 101, x=700, y=200)
    analysis = _add_analysis(db, 101, _payload())

    first = refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)
    db.flush()
    second = refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)
    db.flush()

    rows = list_bindings(db, project_id=1, photo_id=101)
    assert first.created == 2 and first.removed == 0 and first.faces_seen == 2
    assert second.created == 2 and second.removed == 2
    assert sorted((row.object_id, row.face_detection_id) for row in rows) == [("o1", 11), ("o2", 12)]
    assert all(row.created_by == BINDING_CREATED_BY_AUTO and row.binding_status == BINDING_STATUS_PROBABLE for row in rows)
    assert all(row.analysis_revision == 1 for row in rows)


def test_user_confirmation_is_the_only_path_to_verified(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    _add_detection(db, 12, 101, x=700, y=200)
    analysis = _add_analysis(db, 101, _payload())
    refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)

    row = confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o2", face_detection_id=12)
    db.flush()
    confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o2", face_detection_id=12)
    db.flush()

    user_rows = [r for r in list_bindings(db, project_id=1, photo_id=101) if r.created_by == BINDING_CREATED_BY_USER]
    assert len(user_rows) == 1
    assert row.binding_status == BINDING_STATUS_VERIFIED and row.binding_method == BINDING_METHOD_USER
    assert row.analysis_revision == 1


def test_confirmation_validates_object_face_and_schema(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    analysis = _add_analysis(db, 101, _payload())
    with pytest.raises(GroundingUnavailableError):
        confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="k", face_detection_id=11)
    with pytest.raises(GroundingUnavailableError):
        confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o1", face_detection_id=999)
    legacy = v3_test_db.ai_models.PhotoAIAnalysis(id=301, project_id=1, photo_id=101, caption="x")
    with pytest.raises(GroundingUnavailableError):
        confirm_binding(db, project_id=1, photo_id=101, analysis=legacy, object_id="o1", face_detection_id=11)


def test_reanalysis_never_deletes_user_bindings_but_makes_them_stale(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    _add_detection(db, 12, 101, x=700, y=200)
    analysis = _add_analysis(db, 101, _payload())
    confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o2", face_detection_id=12)
    refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)

    # A new analysis revision: local object ids may mean something else now.
    analysis.analysis_revision = 2
    analysis.semantic_payload = _payload(regions=(), person_count=1)
    result = refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)
    db.flush()

    rows = list_bindings(db, project_id=1, photo_id=101)
    user_rows = [r for r in rows if r.created_by == BINDING_CREATED_BY_USER]
    assert len(user_rows) == 1  # kept for audit, never deleted by automation
    assert user_rows[0].binding_status == BINDING_STATUS_STALE
    assert result.user_bindings_stale == 1 and result.user_bindings_kept == 0
    # One person object without a region among two faces is ambiguous: the
    # automatic rows follow the payload instead of guessing by order.
    assert [r.object_id for r in rows if r.created_by == BINDING_CREATED_BY_AUTO] == []


def test_a_stale_user_binding_becomes_verified_again_only_on_the_same_revision(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    analysis = _add_analysis(db, 101, _payload(regions=("left",), person_count=1))
    row = confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o1", face_detection_id=11)
    row.binding_status = BINDING_STATUS_STALE
    db.flush()

    result = refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)
    db.flush()

    assert result.user_bindings_kept == 1
    assert list_bindings(db, project_id=1, photo_id=101)[0].binding_status == BINDING_STATUS_VERIFIED


def test_delete_user_binding_only_removes_user_rows(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    analysis = _add_analysis(db, 101, _payload(regions=("left",), person_count=1))
    row = confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o1", face_detection_id=11)
    refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)
    auto_row = [r for r in list_bindings(db, project_id=1, photo_id=101) if r.created_by == BINDING_CREATED_BY_AUTO][0]

    assert delete_user_binding(db, project_id=1, photo_id=101, binding_id=auto_row.id) is False
    assert delete_user_binding(db, project_id=1, photo_id=101, binding_id=row.id) is True
    assert {r.created_by for r in list_bindings(db, project_id=1, photo_id=101)} == {BINDING_CREATED_BY_AUTO}


def test_legacy_analysis_clears_auto_bindings_and_keeps_user_rows(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    analysis = _add_analysis(db, 101, _payload(regions=("left",), person_count=1))
    confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o1", face_detection_id=11)
    refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)

    legacy = v3_test_db.ai_models.PhotoAIAnalysis(id=101, project_id=1, photo_id=101, caption="legacy")
    db.query(v3_test_db.ai_models.PhotoAIAnalysis).filter_by(photo_id=101).delete(synchronize_session=False)
    db.flush()
    db.expunge_all()  # the replacement row reuses the primary key
    db.add(legacy)
    db.flush()
    result = refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=legacy)
    db.flush()

    assert result.created == 0 and result.removed == 1
    assert [(r.created_by, r.binding_status) for r in list_bindings(db, project_id=1, photo_id=101)] == [
        (BINDING_CREATED_BY_USER, BINDING_STATUS_STALE)
    ]


# ── evidence-side resolution ─────────────────────────────────────────────────


def _add_person(db: Session, person_id: int, name: str) -> None:
    db.add(Person(id=person_id, project_id=1, display_name=name))
    db.flush()


def _assign(db: Session, person_id: int, face_id: int, status: str) -> None:
    db.add(
        PersonFaceAssignment(
            project_id=1,
            person_id=person_id,
            face_detection_id=face_id,
            assignment_status=status,
            assignment_source="test",
        )
    )
    db.flush()


def test_resolve_person_objects_requires_identity_and_current_revision(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    _add_detection(db, 12, 101, x=700, y=200)
    _add_person(db, 15, "我")
    _add_person(db, 28, "苗苗")
    _assign(db, 15, 11, "human_confirmed")
    _assign(db, 28, 12, "auto_assigned")
    analysis = _add_analysis(db, 101, _payload())
    confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o1", face_detection_id=11)
    refresh_auto_bindings(db, project_id=1, photo_id=101, photo=_photo(db), analysis=analysis)
    db.flush()

    resolved = resolve_person_objects(db, project_id=1, photo_id=101, analysis=analysis)

    assert [(p.person_id, p.object_id, p.level) for p in resolved[15]] == [(15, "o1", "verified")]
    # Confirmed identity but only an automatic binding → probable at best.
    assert [(p.person_id, p.object_id, p.level) for p in resolved[28]] == [(28, "o2", "probable")]

    only_15 = resolve_person_objects(db, project_id=1, photo_id=101, analysis=analysis, person_ids=[15])
    assert set(only_15) == {15}

    analysis.analysis_revision = 9
    assert resolve_person_objects(db, project_id=1, photo_id=101, analysis=analysis) == {}


def test_resolve_person_objects_ignores_review_pending_identities(db: Session) -> None:
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    _add_detection(db, 11, 101, x=200, y=200)
    _add_person(db, 15, "待确认")
    _assign(db, 15, 11, "review_pending")
    analysis = _add_analysis(db, 101, _payload(regions=("left",), person_count=1))
    confirm_binding(db, project_id=1, photo_id=101, analysis=analysis, object_id="o1", face_detection_id=11)
    db.flush()

    assert resolve_person_objects(db, project_id=1, photo_id=101, analysis=analysis) == {}


def test_resolve_person_objects_is_empty_for_legacy_or_missing_analysis(db: Session) -> None:
    assert resolve_person_objects(db, project_id=1, photo_id=404, analysis=None) == {}
    assert db.query(PhotoObjectPersonBinding).count() == 0
