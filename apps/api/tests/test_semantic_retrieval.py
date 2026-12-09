from __future__ import annotations

import zlib
from typing import List

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.models.ai import PhotoAIAnalysis
from app.models.face import FaceDetection, Person, PersonFaceAssignment
from app.photo_understanding.contract import normalize_concept
from app.photo_understanding.evidence import (
    MATCHED,
    UNCERTAIN,
    UNKNOWN,
    EvidenceThresholds,
    clauses_from_plan,
)
from app.photo_understanding.grounding import confirm_binding, refresh_auto_bindings
from app.photo_understanding.retrieval import (
    RetrievalHit,
    SemanticEvidenceService,
    VectorSpaceMismatchError,
    cosine_similarity,
    legacy_composite_scores,
    search_semantic_facets,
)
from app.services.semantic_index_service import SemanticIndexService, build_embedding_identity

DIM = 1024
CFG = {
    "endpoint_url": "http://127.0.0.1:9999/v1",
    "api_key": "test",
    "model_name": "text-embed-test",
    "embedding_dimension": DIM,
    "timeout_seconds": 5,
    "input_prefix_document": None,
    "input_prefix_query": None,
    "batch_size": 8,
}

_PLAN = {
    "conditions": [
        {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "self"},
        {"id": "c3", "kind": "entity", "entity_type": "person", "reference": "苗苗"},
        {"id": "c4", "kind": "semantic", "facet": "scene", "concept": "海边"},
        {"id": "c5", "kind": "semantic", "facet": "activity", "concept": "放风筝"},
        {"id": "c7", "kind": "text", "target": "ocr", "text": "open"},
        {"id": "c8", "kind": "semantic", "facet": "object", "concept": "风筝"},
        {"id": "c9", "kind": "semantic", "facet": "attribute", "concept": "红色"},
        {
            "id": "c6",
            "kind": "relation",
            "predicate": "participates_together",
            "arguments": {"participants": ["c2", "c3"], "activity": "c5"},
        },
    ]
}


def _tokens(text: str) -> set:
    normalized = normalize_concept(text)
    if len(normalized) < 2:
        return {normalized}
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)}


class TokenEmbedder:
    """Deterministic character-bigram embedding: enough to rank facets."""

    def __init__(self) -> None:
        self.calls: List[List[str]] = []

    def __call__(self, texts, **kwargs):
        assert kwargs["expected_dim"] == DIM
        self.calls.append(list(texts))
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text: str) -> List[float]:
        values = [0.0] * DIM
        for token in _tokens(text):
            values[zlib.crc32(token.encode("utf-8")) % DIM] += 1.0
        return values

    @property
    def texts(self) -> List[str]:
        return [text for call in self.calls for text in call]


def _kite_payload(participants=("o1",)) -> dict:
    return {
        "caption": "两人在海边沙滩上放风筝。",
        "scenes": [{"concept": "海边", "status": "observed", "confidence": 0.96}],
        "objects": [
            {"id": "o1", "concept": "人物", "kind": "person", "attributes": [{"name": "衣服颜色", "value": "红色"}]},
            {"id": "o2", "concept": "人物", "kind": "person", "attributes": []},
            {"id": "o3", "concept": "风筝"},
        ],
        "activities": [
            {"id": "a1", "concept": "放风筝", "status": "observed", "participants": list(participants), "objects": ["o3"]}
        ],
        "relations": [{"subject": "o1", "predicate": "操控", "object": "o3", "status": "observed"}],
        "people": {"visible_count": 2, "count_status": "observed"},
        "ocr": {"status": "not_detected", "items": []},
    }


def _legacy(photo_id: int, project_id: int = 1, **overrides) -> PhotoAIAnalysis:
    values = {
        "id": photo_id,
        "project_id": project_id,
        "photo_id": photo_id,
        "caption": "两个人在户外活动",
        "scene_tags": ["海边"],
        "object_tags": ["人物", "风筝"],
        "activity_tags": ["放风筝"],
        "ocr_text": "OPEN",
        "analysis_status": "ready",
    }
    values.update(overrides)
    return PhotoAIAnalysis(**values)


def _v3(photo_id: int, payload: dict, project_id: int = 1) -> PhotoAIAnalysis:
    return PhotoAIAnalysis(
        id=photo_id,
        project_id=project_id,
        photo_id=photo_id,
        caption=payload["caption"],
        scene_tags=[],
        object_tags=[],
        activity_tags=[],
        schema_version="3.0",
        analysis_revision=2,
        semantic_payload=payload,
    )


@pytest.fixture()
def world() -> dict:
    db = v3_test_db.make_session()
    v3_test_db.add_project(db, 1)
    v3_test_db.add_project(db, 2)
    v3_test_db.add_photo(db, 101)
    v3_test_db.add_photo(db, 102)
    v3_test_db.add_photo(db, 103)
    v3_test_db.add_photo(db, 104)
    v3_test_db.add_photo(db, 105)
    v3_test_db.add_photo(db, 106)
    v3_test_db.add_photo(db, 107, width=1000, height=1000)
    v3_test_db.add_photo(db, 108)
    v3_test_db.add_photo(db, 109)
    v3_test_db.add_photo(db, 201, project_id=2)
    rows = [
        _legacy(101),
        _legacy(102, caption="城市夜景", scene_tags=["夜景"], object_tags=[], activity_tags=[], ocr_text=""),
        _v3(103, _kite_payload()),
        _legacy(104, activity_tags=[]),
        _legacy(105, analysis_status="stale"),
        _legacy(106, caption="海边", scene_tags=[], object_tags=[], activity_tags=[], ocr_text=""),
        _v3(107, _kite_payload(participants=("o1", "o2"))),
        _legacy(108, caption="穿红色衣服的人在室内", scene_tags=["室内"], object_tags=["人物"], activity_tags=[], ocr_text=""),
        _legacy(109, caption="x", scene_tags=[], object_tags=[], activity_tags=[], ocr_text=""),
        _legacy(201, project_id=2),
    ]
    for row in rows:
        db.add(row)
    db.flush()
    embedder = TokenEmbedder()
    indexer = SemanticIndexService(db, embed_fn=embedder)
    for project_id in (1, 2):
        indexer.index_batch(
            project_id=project_id,
            pairs=indexer.list_analysis_pairs(project_id=project_id),
            embed_cfg=CFG,
        )
    db.flush()

    # People evidence for the relation tests (photos 103 and 107).
    db.add(Person(id=15, project_id=1, display_name="我"))
    db.add(Person(id=28, project_id=1, display_name="苗苗"))
    for photo_id, analysis in ((103, 103), (107, 107)):
        db.add(FaceDetection(id=photo_id * 10 + 1, project_id=1, photo_id=photo_id, bbox_x=100, bbox_y=100, bbox_w=150, bbox_h=150, status="embedded"))
        db.add(FaceDetection(id=photo_id * 10 + 2, project_id=1, photo_id=photo_id, bbox_x=700, bbox_y=100, bbox_w=150, bbox_h=150, status="embedded"))
    db.flush()
    for face_id in (1031, 1071):
        db.add(PersonFaceAssignment(project_id=1, person_id=15, face_detection_id=face_id, assignment_status="human_confirmed", assignment_source="test"))
    for face_id in (1032, 1072):
        db.add(PersonFaceAssignment(project_id=1, person_id=28, face_detection_id=face_id, assignment_status="human_confirmed", assignment_source="test"))
    db.flush()
    analyses = {row.photo_id: row for row in db.query(PhotoAIAnalysis).filter_by(project_id=1)}
    photos = {photo.id: photo for photo in db.query(v3_test_db.photo_models.Photo).filter_by(project_id=1)}
    # 103: only "me" is confirmed by a user; 107: both are.
    confirm_binding(db, project_id=1, photo_id=103, analysis=analyses[103], object_id="o1", face_detection_id=1031)
    confirm_binding(db, project_id=1, photo_id=107, analysis=analyses[107], object_id="o1", face_detection_id=1071)
    confirm_binding(db, project_id=1, photo_id=107, analysis=analyses[107], object_id="o2", face_detection_id=1072)
    for photo_id in (103, 107):
        refresh_auto_bindings(db, project_id=1, photo_id=photo_id, analysis=analyses[photo_id], photo=photos[photo_id])
    db.flush()
    try:
        yield {"db": db, "embedder": embedder, "analyses": analyses}
    finally:
        db.close()


def _service(world, **overrides) -> SemanticEvidenceService:
    options = {"thresholds": EvidenceThresholds(), "embed_fn": TokenEmbedder()}
    options.update(overrides)
    return SemanticEvidenceService(world["db"], project_id=1, embed_cfg=CFG, **options)


def test_recall_is_per_condition_and_never_intersects_candidates(world) -> None:
    clauses = clauses_from_plan(_PLAN)

    result = _service(world).recall(clauses, limit_per_condition=10)

    scene = result.hits_for("c4")
    assert [(hit.photo_id, hit.source) for hit in scene] == [
        (101, "semantic_index:scene"),
        (103, "semantic_index:scene"),
        (104, "semantic_index:scene"),
        (106, "semantic_index:global"),
        (107, "semantic_index:scene"),
    ]
    assert scene[3].evidence["fallback_facet"] is True and scene[0].evidence["fallback_facet"] is False
    assert [hit.rank for hit in scene] == [1, 2, 3, 4, 5]
    activity = result.hits_for("c5")
    assert [hit.photo_id for hit in activity] == [101, 103]
    # The candidate set is the union, ordered by each photo's best rank.
    assert result.candidate_ids == [101, 103, 104, 106, 107]
    assert result.to_dict()["stats"]["semantic_conditions"] == 4
    # One hit per photo and condition: never two ranks for the same photo.
    assert len({(hit.condition_id, hit.photo_id) for hit in result.hits}) == len(result.hits)
    assert all(isinstance(hit, RetrievalHit) for hit in result.hits)


def test_stale_other_project_and_unrelated_photos_are_not_retrieved(world) -> None:
    result = _service(world).recall(clauses_from_plan(_PLAN), limit_per_condition=50)

    retrieved = {hit.photo_id for hit in result.hits}

    assert 105 not in retrieved  # stale analysis
    assert 201 not in retrieved  # another project
    assert 102 not in retrieved  # unrelated night photo (similarity below the floor)
    assert 109 not in retrieved


def test_the_general_facet_supplements_when_the_facet_threshold_is_lower(world) -> None:
    service = _service(world, thresholds=EvidenceThresholds(match_similarity=0.2, uncertain_similarity=0.1))

    result = service.recall(clauses_from_plan(_PLAN), limit_per_condition=50)
    scene = {hit.photo_id: hit for hit in result.hits_for("c4")}

    # 103 has a real scene document, so it is served by the primary facet.
    assert scene[103].source == "semantic_index:scene" and scene[103].evidence["fallback_facet"] is False
    assert 103 in result.candidate_ids


def test_unindexed_facet_falls_back_to_labelled_legacy_vectors(world) -> None:
    calls = []

    def legacy_lookup(field, vector, limit, allowed_photo_ids=None):
        calls.append(field)
        return {101: 0.7, 108: 0.65}

    service = _service(world, legacy_lookup=legacy_lookup)
    clauses = clauses_from_plan({"conditions": [_PLAN["conditions"][6]]})  # attribute 红色

    result = service.recall(clauses, limit_per_condition=5)
    hits = result.hits_for("c9")

    assert calls == ["content_embedding"]  # attribute has no dedicated legacy field
    assert [(hit.photo_id, hit.source) for hit in hits] == [(101, "legacy_composite_embedding"), (108, "legacy_composite_embedding")]
    assert "path, time and GPS" in hits[0].evidence["limitation"]
    assert result.stats["legacy_fallback_hits"] == 2


def test_only_the_current_vector_space_is_searched(world) -> None:
    from app.models.semantic_index import PhotoSemanticEmbedding

    db: Session = world["db"]
    identity = build_embedding_identity(CFG)
    other_space = build_embedding_identity(dict(CFG, model_name="other-model"))
    scene_row = (
        db.query(PhotoSemanticEmbedding)
        .filter_by(project_id=1, photo_id=101, facet="scene", embedding_version=identity.version)
        .one()
    )
    # Rows of another space and failed rows exist for the same document.
    db.add(
        PhotoSemanticEmbedding(
            document_id=scene_row.document_id,
            project_id=1,
            photo_id=101,
            facet="scene",
            embedding_model=other_space.model,
            embedding_version=other_space.version,
            embedding_dimension=DIM,
            content_hash=scene_row.content_hash,
            embedding=TokenEmbedder.vector("海边"),
            status="ready",
        )
    )
    db.add(
        PhotoSemanticEmbedding(
            document_id=scene_row.document_id,
            project_id=1,
            photo_id=101,
            facet="scene",
            embedding_model=identity.model,
            embedding_version="failed-space",
            embedding_dimension=DIM,
            content_hash=scene_row.content_hash,
            status="failed",
        )
    )
    db.flush()
    vector = TokenEmbedder.vector("海边")

    neighbors = search_semantic_facets(db, project_id=1, facets=("scene",), identity=identity, query_vector=vector, limit=10)

    # Exact matches first; rows of another space or failed rows never appear.
    assert [(photo_id, facet) for photo_id, facet, _score in neighbors][:4] == [(101, "scene"), (103, "scene"), (104, "scene"), (107, "scene")]
    assert neighbors[0][2] == pytest.approx(1.0)
    other_space_hits = search_semantic_facets(
        db, project_id=1, facets=("scene",), identity=other_space, query_vector=vector, limit=10
    )
    assert [(photo_id, facet) for photo_id, facet, _score in other_space_hits] == [(101, "scene")]
    with pytest.raises(VectorSpaceMismatchError):
        search_semantic_facets(db, project_id=1, facets=("scene",), identity=identity, query_vector=[0.1] * 8, limit=10)


def test_evaluate_reports_one_evidence_record_per_photo_and_condition(world) -> None:
    clauses = clauses_from_plan(_PLAN)

    evidence = _service(world).evaluate([101, 102, 103, 104, 105, 108], clauses)
    payloads = _service(world).evidence_dicts(evidence)

    assert set(evidence) == {101, 102, 103, 104, 105, 108}
    assert (evidence[101]["c4"].status, evidence[101]["c4"].sources[0].type) == (MATCHED, "scene_tags")
    assert (evidence[101]["c5"].status, evidence[101]["c5"].sources[0].type) == (MATCHED, "activity_tags")
    assert evidence[101]["c8"].status == MATCHED
    assert evidence[101]["c7"].status == MATCHED  # OCR "OPEN"
    assert (evidence[103]["c4"].status, evidence[103]["c4"].sources[0].type) == (MATCHED, "scenes")
    assert evidence[103]["c5"].sources[0].type == "activities"
    assert evidence[103]["c8"].status == MATCHED
    assert evidence[104]["c5"].status == UNKNOWN
    assert evidence[102]["c4"].status == UNKNOWN
    assert evidence[108]["c9"].status == UNCERTAIN  # caption mention only
    # A stale analysis supplies no evidence at all, even though its vectors exist.
    assert {item.status for item in evidence[105].values()} == {UNKNOWN}
    # No semantic condition is ever "contradicted" by a low similarity.
    assert all(item.status != "contradicted" for conditions in evidence.values() for item in conditions.values())
    assert payloads[101]["c4"] == evidence[101]["c4"].to_dict()


def test_relation_evidence_needs_bindings_for_every_participant(world) -> None:
    clauses = clauses_from_plan(_PLAN)
    service = _service(world)

    without_grounding = service.evaluate([101, 103, 107], clauses)
    grounded = service.evaluate([101, 103, 107], clauses, entity_person_ids={"c2": [15], "c3": [28]})

    assert without_grounding[107]["c6"].status == UNKNOWN
    assert without_grounding[107]["c6"].reason.startswith("no verified or probable object")
    assert grounded[107]["c6"].status == MATCHED
    assert [source.type for source in grounded[107]["c6"].sources] == [
        "object_person_binding",
        "object_person_binding",
        "activities",
    ]
    # 103: "苗苗" has no confirmed object, and a1 lists o1 only.
    assert grounded[103]["c6"].status == UNKNOWN
    assert grounded[101]["c6"].status == UNKNOWN  # legacy photo: no payload


def test_automatic_binding_caps_a_grounded_relation_at_uncertain(world) -> None:
    db: Session = world["db"]
    # Drop the user confirmation for 苗苗 on photo 107: only the automatic
    # (probable) binding remains.
    db.query(PersonFaceAssignment).filter_by(face_detection_id=1072).delete(synchronize_session=False)
    db.add(
        PersonFaceAssignment(
            project_id=1, person_id=28, face_detection_id=1072, assignment_status="auto_assigned", assignment_source="test"
        )
    )
    db.flush()
    clauses = clauses_from_plan(_PLAN)

    evidence = _service(world).evaluate([107], clauses, entity_person_ids={"c2": [15], "c3": [28]})

    assert evidence[107]["c6"].status == UNCERTAIN
    assert "automatic binding" in evidence[107]["c6"].reason


def test_evaluate_uses_labelled_legacy_vectors_only_without_structured_or_semantic_evidence(world) -> None:
    lookups = []

    def legacy_lookup(field, vector, limit, allowed_photo_ids=None):
        lookups.append((field, tuple(round(value, 3) for value in vector[:3]), limit, allowed_photo_ids))
        return {101: 0.99, 109: 0.7}

    clauses = clauses_from_plan({"conditions": [_PLAN["conditions"][3]]})  # activity 放风筝

    evidence = _service(world, legacy_lookup=legacy_lookup).evaluate([101, 109], clauses)

    # 101 has real activity evidence; the legacy vector is not consulted for it.
    assert (evidence[101]["c5"].status, evidence[101]["c5"].sources[0].type) == (MATCHED, "activity_tags")
    assert (evidence[109]["c5"].status, evidence[109]["c5"].sources[0].type) == (MATCHED, "legacy_composite_embedding")
    assert "path, time and GPS" in evidence[109]["c5"].sources[0].detail["limitation"]
    assert lookups and lookups[0][0] == "tag_embedding"
    # The fallback is computed for the candidates only, never the whole project.
    assert [(limit, sorted(ids)) for _f, _v, limit, ids in lookups] == [(2, [101, 109])]


def test_low_similarity_without_any_evidence_stays_unknown(world) -> None:
    clauses = clauses_from_plan({"conditions": [_PLAN["conditions"][3]]})

    evidence = _service(world).evaluate([102, 109], clauses)

    assert evidence[102]["c5"].status == UNKNOWN and evidence[109]["c5"].status == UNKNOWN


def test_query_texts_are_embedded_once_per_unique_text(world) -> None:
    clauses = clauses_from_plan(
        {
            "conditions": [
                {"id": "a", "kind": "semantic", "facet": "scene", "concept": "海边", "retrieval_queries": ["海边", "海滩"]},
                {"id": "b", "kind": "semantic", "facet": "general", "concept": "海边"},
                {"id": "c", "kind": "semantic", "facet": "object", "concept": "风筝"},
            ]
        }
    )
    embedder = TokenEmbedder()
    service = _service(world, embed_fn=embedder)

    service.recall(clauses)
    service.evaluate([101], clauses)

    assert sorted(embedder.texts) == sorted(["海边", "海滩", "风筝"])


def test_query_prefix_is_applied_to_query_vectors(world) -> None:
    embedder = TokenEmbedder()
    service = SemanticEvidenceService(
        world["db"], project_id=1, embed_cfg=dict(CFG, input_prefix_query="query:"), embed_fn=embedder
    )

    service.recall(clauses_from_plan({"conditions": [_PLAN["conditions"][2]]}))

    assert embedder.texts == ["query:\n海边"]


def test_cosine_similarity_handles_degenerate_vectors() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([], [1.0]) == 0.0
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0


def test_empty_candidate_set_short_circuits(world) -> None:
    service = _service(world, embed_fn=TokenEmbedder())

    assert service.evaluate([], clauses_from_plan(_PLAN)) == {}


# ── PostgreSQL-only SQL shape (cannot execute on SQLite; must at least build) ──


def test_postgresql_branches_build_ranked_ann_sql(monkeypatch) -> None:
    """Regression for two defects that only show on a real PostgreSQL server:

    * ``text(...).label()`` raised NotImplementedError on the first pgvector
      call (SQLite never enters these branches).
    * With the analysis join inside the ranking statement the planner fell back
      to an exact scan of every vector; the ranking must be bounded in a
      subquery before the join.

    The queries are built for the PostgreSQL dialect and compiled without
    connecting."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Query, Session as ORMSession

    captured: List[object] = []
    executed: List[str] = []
    monkeypatch.setattr(Query, "all", lambda self: captured.append(self) or [])
    monkeypatch.setattr(ORMSession, "execute", lambda self, statement, *args, **kwargs: executed.append(" ".join(str(statement).split())))
    engine = create_engine("postgresql+psycopg://user:pass@127.0.0.1:1/never")  # never connects
    db = ORMSession(engine)
    identity = build_embedding_identity(dict(CFG))  # the schema fixes 1024 dimensions
    vector = [0.0] * DIM
    vector[0] = 1.0
    try:
        assert (
            search_semantic_facets(
                db, project_id=1, facets=("scene", "global"), identity=identity, query_vector=vector, limit=5
            )
            == []
        )
        semantic = captured[-1]
        assert executed == ["SET LOCAL hnsw.iterative_scan = relaxed_order"]
        assert (
            legacy_composite_scores(
                db, project_id=1, field="tag_embedding", identity=identity, query_vector=vector, limit=5
            )
            == {}
        )
        legacy = captured[-1]
        assert len(executed) == 1  # the legacy ranking keeps the default scan mode
    finally:
        db.close()
        engine.dispose()

    semantic_compiled = semantic.statement.compile(dialect=engine.dialect)
    legacy_compiled = legacy.statement.compile(dialect=engine.dialect)
    semantic_sql, legacy_sql = str(semantic_compiled), str(legacy_compiled)
    for sql in (semantic_sql, legacy_sql):
        assert "<=> CAST(" in sql and ") AS similarity" in sql
        assert "ORDER BY" in sql and "LIMIT" in sql
    literal = semantic_compiled.params["query_vector"]
    assert literal.startswith("[1.00000000,") and literal.count(",") == DIM - 1
    assert "photo_semantic_embeddings.embedding" in semantic_sql
    assert "photo_embeddings.tag_embedding" in legacy_sql
    assert 20 in semantic_compiled.params.values()  # 5 neighbours x over-fetch factor 4
    assert 20 in legacy_compiled.params.values()
    # The ranking is bounded inside its own subquery, before the analysis join.
    assert semantic_sql.index("ORDER BY") < semantic_sql.index(") AS ranked_facets") < semantic_sql.index("JOIN photo_ai_analysis")
    assert "JOIN photo_ai_analysis" not in legacy_sql


def test_postgresql_evidence_scores_candidates_in_one_grouped_statement(monkeypatch) -> None:
    """R8: on PostgreSQL the candidate vectors are scored by pgvector, never shipped to Python.

    Built for the PostgreSQL dialect and compiled without connecting."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Query, Session as ORMSession

    captured: List[object] = []
    monkeypatch.setattr(Query, "all", lambda self: captured.append(self) or [])
    engine = create_engine("postgresql+psycopg://user:pass@127.0.0.1:1/never")  # never connects
    db = ORMSession(engine)
    service = SemanticEvidenceService(db, project_id=1, embed_cfg=CFG, thresholds=EvidenceThresholds(), embed_fn=TokenEmbedder())
    first = [0.0] * DIM
    first[0] = 1.0
    second = [0.0] * DIM
    second[1] = 1.0
    try:
        assert service._sql_similarities([101, 102], ("global", "scene"), [("a", first), ("b", second)]) == {}
        assert service._sql_similarities([], ("scene",), [("a", first)]) == {}
        assert service._sql_similarities([101], ("scene",), []) == {}
        with pytest.raises(VectorSpaceMismatchError):
            service._sql_similarities([101], ("scene",), [("a", [1.0, 0.0])])
    finally:
        db.close()
        engine.dispose()

    assert len(captured) == 1  # one statement for both query texts; empty inputs issue none
    compiled = captured[0].statement.compile(dialect=engine.dialect)
    sql = " ".join(str(compiled).split())
    assert sql.count("<=> CAST(") == 2 and "greatest(" in sql and "max(" in sql
    assert "GROUP BY photo_semantic_embeddings.photo_id, photo_semantic_embeddings.facet" in sql
    assert "ORDER BY" not in sql and "LIMIT" not in sql  # exact scores for the candidates, no ANN cut
    assert "photo_semantic_embeddings.embedding," not in sql  # the raw vectors are not selected
    literals = [value for value in compiled.params.values() if isinstance(value, str) and value.startswith("[")]
    assert len(literals) == 2 and all(value.count(",") == DIM - 1 for value in literals)


def test_postgresql_recall_sends_every_facet_ranking_in_one_union_statement(monkeypatch) -> None:
    # R10: one statement per condition; each (facet, query text) keeps its own
    # ORDER BY ... LIMIT so the per-facet HNSW index still serves it.
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Query, Session as ORMSession
    from app.photo_understanding.retrieval import search_semantic_facets_batch

    captured: List[object] = []
    executed: List[str] = []
    monkeypatch.setattr(Query, 'all', lambda self: captured.append(self) or [])
    monkeypatch.setattr(ORMSession, 'execute', lambda self, statement, *args, **kwargs: executed.append(' '.join(str(statement).split())))
    engine = create_engine("postgresql+psycopg://user:pass@127.0.0.1:1/never")  # never connects
    db = ORMSession(engine)
    identity = build_embedding_identity(dict(CFG))
    first = [0.0] * DIM
    first[0] = 1.0
    second = [0.0] * DIM
    second[1] = 1.0
    queries = [('scene', first), ('scene', second), ('global', first)]
    try:
        assert search_semantic_facets_batch(db, project_id=1, queries=queries, identity=identity, limit=5) == []
        assert search_semantic_facets_batch(db, project_id=1, queries=[], identity=identity, limit=5) == []
        with pytest.raises(VectorSpaceMismatchError):
            search_semantic_facets_batch(db, project_id=1, queries=[('scene', [1.0])], identity=identity, limit=5)
    finally:
        db.close()
        engine.dispose()

    assert len(captured) == 1  # three rankings, one round trip; empty / invalid input issues none
    assert executed == ['SET LOCAL hnsw.iterative_scan = relaxed_order']
    compiled = captured[0].statement.compile(dialect=engine.dialect)
    sql = ' '.join(str(compiled).split())
    assert sql.count('UNION ALL') == len(queries) - 1
    assert sql.count('ORDER BY') == len(queries) and sql.count('LIMIT') == len(queries)
    assert sql.count('<=> CAST(') >= len(queries)
    assert sql.count('JOIN photo_ai_analysis') == 1
    assert sql.rindex('LIMIT') < sql.index('JOIN photo_ai_analysis')  # bounded rankings first, join after
    assert 20 in compiled.params.values()  # 5 neighbours x over-fetch factor 4
