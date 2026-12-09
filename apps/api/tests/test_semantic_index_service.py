from __future__ import annotations

import random
from typing import List

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.models.ai import PhotoAIAnalysis
from app.models.semantic_index import (
    PhotoObjectPersonBinding,
    PhotoSemanticDocument,
    PhotoSemanticEmbedding,
)
from app.models.photo import Photo
from app.photo_understanding.constants import (
    EMBEDDED_FACETS,
    EMBEDDING_STATUS_FAILED,
    EMBEDDING_STATUS_READY,
    EMBEDDING_STATUS_STALE,
    SOURCE_KIND_LEGACY,
    SOURCE_KIND_V3,
)
from app.services.embedding_client import EmbeddingRequestError
from app.services.semantic_index_service import (
    SemanticEmbeddingConfigError,
    SemanticIndexService,
    build_embedding_identity,
    is_analysis_source_stale,
)

DIM = 1024
EMBED_CFG = {
    "endpoint_url": "http://127.0.0.1:9999/v1",
    "api_key": "test",
    "model_name": "text-embed-test",
    "embedding_dimension": DIM,
    "timeout_seconds": 5,
    "input_prefix_document": "doc:",
    "input_prefix_query": "query:",
    "batch_size": 2,
}


class FakeEmbedder:
    """Deterministic fake of ``embed_texts`` that records what it was asked."""

    def __init__(self, dimension: int = DIM, fail: bool = False) -> None:
        self.dimension = dimension
        self.fail = fail
        self.calls: List[List[str]] = []

    def __call__(self, texts, **kwargs):
        assert kwargs["expected_dim"] == self.dimension
        self.calls.append(list(texts))
        if self.fail:
            raise EmbeddingRequestError("embedding service down", retryable=True, code="connect_error")
        return [self.vector(text) for text in texts]

    def vector(self, text: str) -> List[float]:
        rng = random.Random(text)
        return [rng.random() for _ in range(self.dimension)]

    @property
    def texts(self) -> List[str]:
        return [text for call in self.calls for text in call]


def _legacy_analysis(db: Session, photo_id: int, project_id: int = 1, **overrides):
    values = {
        "project_id": project_id,
        "photo_id": photo_id,
        "caption": "两个人在户外活动",
        "scene_tags": ["户外", "海边"],
        "object_tags": ["人物", "风筝"],
        "activity_tags": ["放风筝"],
        "quality_tags": [],
        "location_clues": ["上海"],
        "search_keywords": ["上海"],
        "semantic_concepts": [],
        "people_count": 0,
        "confidence": 0.5,
        "raw_result": {},
    }
    values.update(overrides)
    analysis = PhotoAIAnalysis(**values)
    db.add(analysis)
    db.flush()
    return analysis


def _docs(db: Session, project_id: int, photo_id: int):
    return {
        (row.facet, row.document_key): row
        for row in db.query(PhotoSemanticDocument).filter(
            PhotoSemanticDocument.project_id == project_id,
            PhotoSemanticDocument.photo_id == photo_id,
        )
    }


def _embeddings(db: Session, project_id: int, photo_id: int):
    return (
        db.query(PhotoSemanticEmbedding)
        .filter(
            PhotoSemanticEmbedding.project_id == project_id,
            PhotoSemanticEmbedding.photo_id == photo_id,
        )
        .all()
    )


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    v3_test_db.add_project(session, 2)
    try:
        yield session
    finally:
        session.close()


def test_stage_a_indexes_a_legacy_analysis_without_any_model_call(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101, ocr_text="门票 2020")
    embedder = FakeEmbedder()

    result = SemanticIndexService(db, embed_fn=embedder).index_analysis(
        project_id=1, photo_id=101, analysis=analysis, photo=db.get(Photo, 101), embed_cfg=EMBED_CFG
    )
    db.flush()

    docs = _docs(db, 1, 101)
    assert sorted(facet for facet, _ in docs) == ["activity", "global", "object", "ocr", "scene"]
    assert all(row.source_kind == SOURCE_KIND_LEGACY for row in docs.values())
    assert docs[("scene", "legacy:scene_tags")].evidence_refs == [
        {"type": "scene_tags", "value": "户外"},
        {"type": "scene_tags", "value": "海边"},
    ]
    # ocr is text-only; the other four facets get a vector each.
    embeddings = _embeddings(db, 1, 101)
    assert sorted(row.facet for row in embeddings) == ["activity", "global", "object", "scene"]
    assert all(row.status == EMBEDDING_STATUS_READY and row.embedding is not None for row in embeddings)
    assert result.documents_created == 5
    assert result.embeddings_created == 4
    assert all(text.startswith("doc:") for text in embedder.texts)
    # Legacy analyses never produce attributes or relations.
    assert "attribute" not in {facet for facet, _ in docs}


def test_v3_analysis_is_indexed_from_its_payload(db: Session) -> None:
    v3_test_db.add_photo(db, 201)
    payload = {
        "caption": "两人在海边放风筝。",
        "scenes": [{"concept": "海边"}],
        "objects": [{"id": "o1", "concept": "人物", "kind": "person"}, {"id": "o2", "concept": "风筝"}],
        "activities": [{"id": "a1", "concept": "放风筝", "participants": ["o1"], "objects": ["o2"]}],
        "relations": [{"subject": "o1", "predicate": "操控", "object": "o2"}],
        "people": {"visible_count": None, "count_status": "uncertain"},
    }
    analysis = _legacy_analysis(
        db,
        201,
        schema_version="3.0",
        analysis_revision=3,
        semantic_payload=payload,
        scene_tags=[],
        object_tags=[],
        activity_tags=[],
    )

    result = SemanticIndexService(db, embed_fn=FakeEmbedder()).index_analysis(
        project_id=1, photo_id=201, analysis=analysis, embed_cfg=EMBED_CFG
    )
    db.flush()

    docs = _docs(db, 1, 201)
    assert sorted(facet for facet, _ in docs) == ["activity", "global", "object", "relation", "scene"]
    assert all(row.source_kind == SOURCE_KIND_V3 for row in docs.values())
    assert all(row.source_revision == 3 for row in docs.values())
    # No attribute was reported, so there is no attribute document or vector.
    assert result.embeddings_created == 5


def test_reindexing_is_idempotent_and_creates_no_duplicates(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    photo = db.get(Photo, 101)
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())

    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()
    second = service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    assert second.documents_unchanged == 4 and second.documents_created == 0
    assert second.embeddings_unchanged == 4 and second.embeddings_created == 0
    assert len(_docs(db, 1, 101)) == 4
    assert len(_embeddings(db, 1, 101)) == 4


def test_only_the_changed_document_is_re_embedded(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    photo = db.get(Photo, 101)
    embedder = FakeEmbedder()
    service = SemanticIndexService(db, embed_fn=embedder)
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()
    calls_before = len(embedder.texts)

    analysis.caption = "三个人在沙滩上野餐"
    result = service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    assert result.documents_updated == 1 and result.documents_unchanged == 3
    assert result.embeddings_updated == 1 and result.embeddings_unchanged == 3
    assert len(embedder.texts) == calls_before + 1
    assert _docs(db, 1, 101)[("global", "caption")].content == "三个人在沙滩上野餐"


def test_removed_evidence_removes_its_document_and_vectors(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    photo = db.get(Photo, 101)
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    analysis.activity_tags = []
    result = service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    assert result.documents_removed == 1
    assert "activity" not in {facet for facet, _ in _docs(db, 1, 101)}
    assert "activity" not in {row.facet for row in _embeddings(db, 1, 101)}


def test_failed_embedding_never_becomes_ready_and_is_retried(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    photo = db.get(Photo, 101)

    failed = SemanticIndexService(db, embed_fn=FakeEmbedder(fail=True)).index_analysis(
        project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG
    )
    db.flush()

    assert failed.embeddings_failed == 4
    assert failed.embedding_error == "embedding service down"
    assert sorted(failed.failed_facets) == ["activity", "global", "object", "scene"]
    assert all(row.status == EMBEDDING_STATUS_FAILED and row.embedding is None for row in _embeddings(db, 1, 101))
    # The documents themselves are still there: evidence is kept, only the
    # derived vectors are missing.
    assert len(_docs(db, 1, 101)) == 4

    recovered = SemanticIndexService(db, embed_fn=FakeEmbedder()).index_analysis(
        project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG
    )
    db.flush()

    assert recovered.embeddings_updated == 4
    assert all(row.status == EMBEDDING_STATUS_READY for row in _embeddings(db, 1, 101))


def test_identical_text_reuses_an_existing_vector_by_content_hash(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    v3_test_db.add_photo(db, 102)
    first = _legacy_analysis(db, 101)
    second = _legacy_analysis(db, 102, caption="另一张照片", scene_tags=["户外", "海边"])
    embedder = FakeEmbedder()
    service = SemanticIndexService(db, embed_fn=embedder)
    photo_101 = db.get(Photo, 101)
    photo_102 = db.get(Photo, 102)

    service.index_analysis(project_id=1, photo_id=101, analysis=first, photo=photo_101, embed_cfg=EMBED_CFG)
    db.flush()
    calls_before = len(embedder.texts)
    result = service.index_analysis(project_id=1, photo_id=102, analysis=second, photo=photo_102, embed_cfg=EMBED_CFG)
    db.flush()

    # scene / object / activity documents are identical → their vectors are
    # copied instead of re-embedded; the caption is the only new embedding.
    assert result.embeddings_reused == 3
    assert result.embeddings_created == 4 and result.embeddings_updated == 0
    assert len(embedder.texts) == calls_before + 1


def test_vector_reuse_never_crosses_projects(db: Session) -> None:
    v3_test_db.add_photo(db, 101, project_id=1)
    v3_test_db.add_photo(db, 201, project_id=2)
    _legacy_analysis(db, 101, project_id=1)
    _legacy_analysis(db, 201, project_id=2)
    embedder = FakeEmbedder()
    service = SemanticIndexService(db, embed_fn=embedder)

    service.index_analysis(
        project_id=1, photo_id=101, analysis=db.query(PhotoAIAnalysis).filter_by(project_id=1).one(),
        photo=db.query(Photo).filter_by(project_id=1).one(), embed_cfg=EMBED_CFG,
    )
    db.flush()
    result = service.index_analysis(
        project_id=2, photo_id=201, analysis=db.query(PhotoAIAnalysis).filter_by(project_id=2).one(),
        photo=db.query(Photo).filter_by(project_id=2).one(), embed_cfg=EMBED_CFG,
    )
    db.flush()

    assert result.embeddings_reused == 0
    assert len(_embeddings(db, 1, 101)) == 4 and len(_embeddings(db, 2, 201)) == 4


def test_a_new_embedding_model_gets_its_own_rows_and_never_mixes_spaces(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    photo = db.get(Photo, 101)
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    next_cfg = dict(EMBED_CFG, model_name="text-embed-next")
    result = service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=next_cfg)
    db.flush()

    rows = _embeddings(db, 1, 101)
    assert {row.embedding_model for row in rows} == {"text-embed-test", "text-embed-next"}
    assert result.embeddings_created == 4
    identity = build_embedding_identity(next_cfg)
    assert all(
        row.embedding_version == identity.version
        for row in rows
        if row.embedding_model == "text-embed-next"
    )

    # A later text change invalidates the other space's vector for that document only.
    analysis.caption = "改过的描述"
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=next_cfg)
    db.flush()
    old_model_rows = {row.facet: row.status for row in _embeddings(db, 1, 101) if row.embedding_model == "text-embed-test"}
    assert old_model_rows["global"] == EMBEDDING_STATUS_STALE
    assert old_model_rows["scene"] == EMBEDDING_STATUS_READY


def test_a_changed_document_prefix_is_a_new_vector_space(db: Session) -> None:
    plain = build_embedding_identity(dict(EMBED_CFG, input_prefix_document=None))
    prefixed = build_embedding_identity(dict(EMBED_CFG, input_prefix_document="doc:"))
    other_prefix = build_embedding_identity(dict(EMBED_CFG, input_prefix_document="另一前缀:"))

    assert plain.version != prefixed.version != other_prefix.version
    assert plain.model == prefixed.model
    assert prefixed.document_prefix == "doc:" and prefixed.query_prefix == "query:"


def test_embedding_identity_rejects_unusable_configuration() -> None:
    with pytest.raises(SemanticEmbeddingConfigError):
        build_embedding_identity(dict(EMBED_CFG, model_name=""))
    with pytest.raises(SemanticEmbeddingConfigError):
        build_embedding_identity(dict(EMBED_CFG, embedding_dimension=768))
    # An unset dimension falls back to the schema dimension.
    assert build_embedding_identity({"model_name": "m"}).dimension == 1024


def test_stale_source_file_retires_vectors_instead_of_indexing_old_evidence(db: Session) -> None:
    v3_test_db.add_photo(db, 101, file_hash="hash-v1")
    analysis = _legacy_analysis(db, 101, source_file_hash="hash-v1")
    photo = db.get(Photo, 101)
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    photo.file_hash = "hash-v2"  # the original file changed on disk
    embedder = FakeEmbedder()
    result = SemanticIndexService(db, embed_fn=embedder).index_analysis(
        project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG
    )
    db.flush()

    assert result.skipped_stale == 1
    assert embedder.calls == []
    assert {row.status for row in _embeddings(db, 1, 101)} == {EMBEDDING_STATUS_STALE}


def test_unknown_source_hash_is_unknown_not_stale() -> None:
    class _Obj:
        def __init__(self, **values):
            self.__dict__.update(values)

    assert is_analysis_source_stale(_Obj(source_file_hash=None), _Obj(file_hash="x")) is False
    assert is_analysis_source_stale(_Obj(source_file_hash="x"), _Obj(file_hash=None)) is False
    assert is_analysis_source_stale(_Obj(source_file_hash="x"), _Obj(file_hash="y")) is True
    assert is_analysis_source_stale(None, _Obj(file_hash="y")) is False


def test_mark_stale_for_changed_sources_flags_the_analysis(db: Session) -> None:
    v3_test_db.add_photo(db, 101, file_hash="hash-v1")
    analysis = _legacy_analysis(db, 101, source_file_hash="hash-v1")
    v3_test_db.add_photo(db, 102)
    _legacy_analysis(db, 102, source_file_hash=None)  # legacy rows: unknown source
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, embed_cfg=EMBED_CFG)
    db.flush()
    db.get(Photo, 101).file_hash = "hash-v2"

    flagged = service.mark_stale_for_changed_sources(project_id=1)
    db.flush()

    assert flagged == 1
    assert analysis.analysis_status == "stale"
    assert {row.status for row in _embeddings(db, 1, 101)} == {EMBEDDING_STATUS_STALE}
    assert db.query(PhotoAIAnalysis).filter_by(photo_id=102).one().analysis_status == "ready"


def test_clearing_the_analysis_removes_its_documents(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    photo = db.get(Photo, 101)
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())
    service.index_analysis(project_id=1, photo_id=101, analysis=analysis, photo=photo, embed_cfg=EMBED_CFG)
    db.flush()

    result = service.index_analysis(project_id=1, photo_id=101, analysis=None)
    db.flush()

    assert result.documents_removed == 4
    assert _docs(db, 1, 101) == {} and _embeddings(db, 1, 101) == []


def test_prune_orphan_documents_removes_documents_without_analysis(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    v3_test_db.add_photo(db, 102)
    first = _legacy_analysis(db, 101)
    second = _legacy_analysis(db, 102)
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())
    service.index_analysis(project_id=1, photo_id=101, analysis=first, embed_cfg=EMBED_CFG)
    service.index_analysis(project_id=1, photo_id=102, analysis=second, embed_cfg=EMBED_CFG)
    db.flush()
    # Simulate "clear existing analysis" performed elsewhere.
    db.query(PhotoAIAnalysis).filter_by(photo_id=101).delete(synchronize_session=False)
    db.flush()

    removed = service.prune_orphan_documents(project_id=1)
    db.flush()

    assert removed == 4
    assert set(_docs(db, 1, 102)) and not _docs(db, 1, 101)
    assert not _embeddings(db, 1, 101)


def test_list_analysis_pairs_is_a_resumable_project_scoped_cursor(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    v3_test_db.add_photo(db, 102, deleted_at=__import__("datetime").datetime(2026, 1, 1))
    v3_test_db.add_photo(db, 103)
    v3_test_db.add_photo(db, 104, project_id=2)
    for photo_id in (101, 102, 103):
        _legacy_analysis(db, photo_id)
    _legacy_analysis(db, 104, project_id=2)
    service = SemanticIndexService(db)

    first_page = service.list_analysis_pairs(project_id=1, limit=2)
    second_page = service.list_analysis_pairs(project_id=1, after_photo_id=first_page[-1][0].photo_id, limit=2)

    assert [analysis.photo_id for analysis, _ in first_page] == [101, 103]
    assert second_page == []
    assert [analysis.photo_id for analysis, _ in service.list_analysis_pairs(project_id=2)] == [104]


def test_index_batch_and_status_report(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    v3_test_db.add_photo(db, 102)
    v3_test_db.add_photo(db, 103)
    _legacy_analysis(db, 101)
    _legacy_analysis(db, 102, caption="只有描述", scene_tags=[], object_tags=[], activity_tags=[])
    _legacy_analysis(db, 103, schema_version="3.0", semantic_payload={"caption": "x", "scenes": [{"concept": "夜市"}]})
    service = SemanticIndexService(db, embed_fn=FakeEmbedder())

    pairs = service.list_analysis_pairs(project_id=1)
    total = service.index_batch(project_id=1, pairs=pairs, embed_cfg=EMBED_CFG)
    db.flush()
    status = service.get_status(1)

    # 101: global/scene/object/activity · 102: global only · 103: global/scene
    assert total.documents_created == 4 + 1 + 2
    assert total.skipped_stale == 0
    assert status["analyzed_photos"] == 3
    assert status["analyzed_photos_v3"] == 1
    assert status["indexed_photos"] == 3
    assert status["embeddings_by_status"] == {"ready": 4 + 1 + 2}
    assert set(status["ready_facets"]) == {"activity", "global", "object", "scene"}
    assert status["documents_by_facet"]["scene"] == {SOURCE_KIND_LEGACY: 1, SOURCE_KIND_V3: 1}
    assert status["documents_by_facet"]["global"] == {SOURCE_KIND_LEGACY: 2, SOURCE_KIND_V3: 1}
    assert SemanticIndexService(db).get_status(2)["analyzed_photos"] == 0


def test_embeddings_are_requested_in_project_batches(db: Session) -> None:
    v3_test_db.add_photo(db, 101)
    analysis = _legacy_analysis(db, 101)
    embedder = FakeEmbedder()

    SemanticIndexService(db, embed_fn=embedder).index_analysis(
        project_id=1, photo_id=101, analysis=analysis, embed_cfg=dict(EMBED_CFG, batch_size=3)
    )

    assert [len(call) for call in embedder.calls] == [3, 1]


def test_bindings_table_is_reachable_and_empty_by_default(db: Session) -> None:
    assert db.query(PhotoObjectPersonBinding).count() == 0
