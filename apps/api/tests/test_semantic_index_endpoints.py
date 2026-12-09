"""HTTP surface of the semantic index: status, V3 switch, evidence preview,
object↔person confirmation (Phase 3 / 6 / 7)."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import patch
from typing import List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import v3_test_db
from app.api.deps import get_db, require_project, require_project_manager
from app.main import app
from app.models.ai import AIJob, PhotoAIAnalysis, ProjectAISettings
from app.models.face import FaceDetection, Person, PersonFaceAssignment
from app.models.semantic_index import PhotoObjectPersonBinding
from app.photo_understanding.contract import normalize_concept
from app.photo_understanding.retrieval import embed_texts as _retrieval_embed_texts  # noqa: F401
from app.routers import project_semantic_index
from app.services.embedding_client import EmbeddingRequestError
from app.services.semantic_index_service import SemanticIndexService

DIM = 1024
CFG = {
    "endpoint_url": "http://127.0.0.1:9999/v1",
    "api_key": "secret-key",
    "model_name": "text-embed-test",
    "embedding_dimension": DIM,
    "timeout_seconds": 5,
    "input_prefix_document": None,
    "input_prefix_query": None,
    "batch_size": 8,
}


def _tokens(text: str) -> set:
    normalized = normalize_concept(text)
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)} or {normalized}


def _fake_embed(texts: List[str], **kwargs):
    import zlib

    vectors = []
    for text in texts:
        values = [0.0] * DIM
        for token in _tokens(text):
            values[zlib.crc32(token.encode("utf-8")) % DIM] += 1.0
        vectors.append(values)
    return vectors


@pytest.fixture()
def client():
    db = v3_test_db.make_session()
    v3_test_db.add_project(db, 1)
    v3_test_db.add_project(db, 2)
    v3_test_db.add_photo(db, 101, width=1000, height=1000)
    v3_test_db.add_photo(db, 201, project_id=2)
    db.add(
        PhotoAIAnalysis(
            id=101, project_id=1, photo_id=101, caption="两人在海边放风筝", scene_tags=["海边"],
            object_tags=["人物", "风筝"], activity_tags=["放风筝"], schema_version="3.0", analysis_revision=1,
            semantic_payload={
                "caption": "两人在海边放风筝",
                "scenes": [{"concept": "海边"}],
                "objects": [{"id": "o1", "concept": "人物", "kind": "person"}, {"id": "o2", "concept": "风筝"}],
                "activities": [{"id": "a1", "concept": "放风筝", "participants": ["o1"], "objects": ["o2"]}],
                "people": {"visible_count": None, "count_status": "uncertain"},
                "ocr": {"status": "observed", "items": [{"text": "OPEN"}]},
            },
        )
    )
    db.add(Person(id=15, project_id=1, display_name="我"))
    db.add(FaceDetection(id=11, project_id=1, photo_id=101, bbox_x=100, bbox_y=100, bbox_w=120, bbox_h=120, status="embedded"))
    db.flush()
    db.add(PersonFaceAssignment(project_id=1, person_id=15, face_detection_id=11, assignment_status="human_confirmed", assignment_source="test"))
    db.flush()
    SemanticIndexService(db, embed_fn=_fake_embed).index_analysis(
        project_id=1, photo_id=101, analysis=db.query(PhotoAIAnalysis).one(), embed_cfg=CFG
    )
    db.flush()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_project] = lambda project_id: SimpleNamespace(id=project_id)
    app.dependency_overrides[require_project_manager] = lambda project_id: SimpleNamespace(id=project_id)
    # Routes that reject a request roll the session back: commit the fixture.
    db.commit()
    try:
        yield TestClient(app), db
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_status_reports_coverage(client) -> None:
    http, _db = client

    response = http.get("/projects/1/semantic-index/status")

    assert response.status_code == 200
    body = response.json()
    assert body["analyzed_photos_v3"] == 1 and body["indexed_photos"] == 1
    assert body["embeddings_by_status"] == {"ready": 4}
    assert body["ready_facets"] == ["activity", "global", "object", "scene"]
    assert http.get("/projects/2/semantic-index/status").json()["indexed_photos"] == 0


def test_understanding_settings_default_to_legacy_and_change_only_when_sent(client) -> None:
    http, db = client

    before = http.get("/projects/1/semantic-index/understanding-settings").json()
    assert before["understanding_schema_version"] == "legacy"
    assert before["understanding_prompt_variant"] == "standard"
    assert before["available_schema_versions"] == ["legacy", "3.0"]
    assert before["relation_grounding_maturity"] == "实验"

    # An empty body (an older UI that does not know the fields) changes nothing.
    assert http.put("/projects/1/semantic-index/understanding-settings", json={}).json()["understanding_schema_version"] == "legacy"

    switched = http.put(
        "/projects/1/semantic-index/understanding-settings",
        json={"understanding_schema_version": "3.0", "understanding_prompt_variant": "compact"},
    )
    assert switched.status_code == 200
    assert switched.json()["understanding_schema_version"] == "3.0"
    assert switched.json()["understanding_prompt_variant"] == "compact"
    row = db.query(ProjectAISettings).filter_by(project_id=1).one()
    assert (row.understanding_schema_version, row.understanding_prompt_variant) == ("3.0", "compact")

    # Switching never re-analyzes anything by itself.
    assert db.query(AIJob).count() == 0
    assert db.query(PhotoAIAnalysis).filter_by(project_id=1).count() == 1


def test_understanding_settings_reject_unknown_values(client) -> None:
    http, _db = client

    assert http.put("/projects/1/semantic-index/understanding-settings", json={"understanding_schema_version": "2.0"}).status_code == 422
    assert http.put("/projects/1/semantic-index/understanding-settings", json={"understanding_prompt_variant": "turbo"}).status_code == 422


def test_evidence_preview_returns_recall_and_per_condition_evidence(client) -> None:
    http, _db = client
    conditions = [
        {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "year", "year": 2019}},
        {"id": "c4", "kind": "semantic", "facet": "scene", "concept": "海边"},
        {"id": "c5", "kind": "semantic", "facet": "activity", "concept": "放风筝"},
        {"id": "c7", "kind": "text", "target": "ocr", "text": "open"},
        {"id": "c6", "kind": "relation", "predicate": "participates_together", "arguments": {"participants": ["c2"], "activity": "c5"}},
    ]

    with patch("app.services.semantic_index_app_service.resolve_embedding_settings_strict", return_value=dict(CFG)), patch(
        "app.photo_understanding.retrieval.embed_texts", _fake_embed
    ):
        response = http.post(
            "/projects/1/semantic-index/evidence-preview",
            json={"conditions": conditions, "entity_person_ids": {"c2": [15]}},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["unsupported_condition_ids"] == ["c1"]
    assert [hit["condition_id"] for hit in body["recall"]["hits"] if hit["condition_id"] == "c5"] == ["c5"]
    assert body["recall"]["candidate_ids"] == [101]
    evidence = body["evidence"]["101"]
    assert (evidence["c4"]["status"], evidence["c4"]["sources"][0]["type"]) == ("matched", "scenes")
    assert evidence["c5"]["status"] == "matched"
    assert evidence["c7"]["status"] == "matched"
    # "我" is bound to o1 (confirmed below); a1 lists only o1.
    assert evidence["c6"]["status"] == "unknown"
    assert "secret-key" not in response.text  # settings are never echoed


def test_evidence_preview_requires_configured_embedding(client) -> None:
    http, _db = client

    with patch(
        "app.services.semantic_index_app_service.resolve_embedding_settings_strict",
        side_effect=RuntimeError("Embedding is not configured for project_id=2. Create project embedding settings via PUT /projects/{id}/embedding-settings."),
    ):
        response = http.post(
            "/projects/2/semantic-index/evidence-preview",
            json={"conditions": [{"id": "c4", "kind": "semantic", "facet": "scene", "concept": "海边"}]},
        )

    assert response.status_code == 422
    assert "Embedding is not configured" in response.json()["detail"]


def test_evidence_preview_maps_embedding_transport_errors(client) -> None:
    http, _db = client

    with patch("app.services.semantic_index_app_service.resolve_embedding_settings_strict", return_value=dict(CFG)), patch(
        "app.photo_understanding.retrieval.embed_texts",
        side_effect=EmbeddingRequestError("Cannot connect to embedding API", retryable=True, code="connect_error"),
    ):
        response = http.post(
            "/projects/1/semantic-index/evidence-preview",
            json={"conditions": [{"id": "c4", "kind": "semantic", "facet": "scene", "concept": "海边"}]},
        )

    assert response.status_code == 502
    assert "Embedding service error" in response.json()["detail"]


def test_evidence_preview_rejects_empty_or_oversized_plans(client) -> None:
    http, _db = client

    assert http.post("/projects/1/semantic-index/evidence-preview", json={"conditions": []}).status_code == 422
    too_many = [{"id": f"c{index}", "kind": "semantic", "facet": "scene", "concept": "海边"} for index in range(17)]
    assert http.post("/projects/1/semantic-index/evidence-preview", json={"conditions": too_many}).status_code == 422


def test_object_binding_confirmation_is_the_verified_path(client) -> None:
    http, db = client

    listed = http.get("/projects/1/photos/101/object-bindings").json()
    assert listed["bindings"] == []
    assert listed["analysis_schema_version"] == "3.0"

    confirmed = http.put(
        "/projects/1/photos/101/object-bindings", json={"object_id": "o1", "face_detection_id": 11}
    )
    assert confirmed.status_code == 200
    assert (confirmed.json()["binding_status"], confirmed.json()["created_by"]) == ("verified", "user")

    # The relation now has a verified object for "我".
    with patch("app.services.semantic_index_app_service.resolve_embedding_settings_strict", return_value=dict(CFG)), patch(
        "app.photo_understanding.retrieval.embed_texts", _fake_embed
    ):
        preview = http.post(
            "/projects/1/semantic-index/evidence-preview",
            json={
                "conditions": [
                    {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "self"},
                    {"id": "c5", "kind": "semantic", "facet": "activity", "concept": "放风筝"},
                    {"id": "c6", "kind": "relation", "predicate": "participates_together", "arguments": {"participants": ["c2"], "activity": "c5"}},
                ],
                "entity_person_ids": {"c2": [15]},
            },
        )
    assert preview.json()["evidence"]["101"]["c6"]["status"] == "matched"

    binding_id = confirmed.json()["id"]
    assert http.delete(f"/projects/1/photos/101/object-bindings/{binding_id}").status_code == 200
    assert http.delete(f"/projects/1/photos/101/object-bindings/{binding_id}").status_code == 404
    assert db.query(PhotoObjectPersonBinding).count() == 0


def test_object_binding_confirmation_validates_object_and_scope(client) -> None:
    http, _db = client

    assert http.put("/projects/1/photos/101/object-bindings", json={"object_id": "o9", "face_detection_id": 11}).status_code == 422
    assert http.put("/projects/1/photos/101/object-bindings", json={"object_id": "o1", "face_detection_id": 999}).status_code == 422
    # Photo 201 belongs to project 2: not reachable through project 1.
    assert http.get("/projects/1/photos/201/object-bindings").status_code == 404
    assert http.put("/projects/1/photos/201/object-bindings", json={"object_id": "o1", "face_detection_id": 11}).status_code == 404


def test_mutating_routes_require_the_project_manager_role() -> None:
    for name in ("update_understanding_settings", "preview_evidence", "confirm_object_binding", "delete_object_binding"):
        dependant = inspect.signature(getattr(project_semantic_index, name)).parameters["project"].default.dependency
        assert dependant is require_project_manager or dependant.__name__ == "require_project_manager", name
    read_dependant = inspect.signature(project_semantic_index.get_semantic_index_status).parameters["project"].default.dependency
    assert read_dependant is require_project
