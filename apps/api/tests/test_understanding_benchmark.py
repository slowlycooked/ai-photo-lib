"""Photo Understanding benchmark + index consistency gates (Phase 10)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.models.ai import PhotoAIAnalysis, ProjectAISettings
from app.models.semantic_index import PhotoObjectPersonBinding, PhotoSemanticDocument, PhotoSemanticEmbedding
from app.photo_understanding.benchmark import (
    AblationQuery,
    evaluate_understanding,
    ranking_metrics,
    required_condition_conflict_rate,
    run_index_ablation,
    token_similarity,
)
from app.photo_understanding.grounding import PersonObject
from app.services.semantic_index_tools import consistency_all_zero, index_consistency_report, index_size_report

_KITE_PAYLOAD = {
    "caption": "两个人在海边沙滩上放风筝。",
    "scenes": [{"concept": "海边"}],
    "objects": [
        {"id": "o1", "concept": "人物", "kind": "person", "attributes": [{"name": "衣服颜色", "value": "红色"}]},
        {"id": "o2", "concept": "风筝"},
    ],
    "activities": [{"id": "a1", "concept": "放风筝", "participants": ["o1"], "objects": ["o2"]}],
    "relations": [{"subject": "o1", "predicate": "操控", "object": "o2"}],
    "people": {"visible_count": 2, "count_status": "observed"},
}

_LABELS = [
    {
        "photo_id": 101,
        "people_count": 2,
        "scenes": ["海边"],
        "objects": ["人物", "风筝"],
        "activities": ["放风筝"],
        "attributes": [{"subject": "人物", "value": "红色"}],
        "relations": [{"subject": "人物", "predicate": "操控", "object": "风筝"}],
        "payload": _KITE_PAYLOAD,
    },
    {
        "photo_id": 102,
        "people_count": None,
        "scenes": ["夜市"],
        "objects": ["人物"],
        "activities": [],
        "payload": {
            "caption": "夜市里的行人。",
            "scenes": [{"concept": "夜市"}],
            "objects": [{"id": "o1", "concept": "人物", "kind": "person"}],
            "people": {"visible_count": None, "count_status": "uncertain"},
        },
    },
    {"photo_id": 103, "people_count": 0, "scenes": ["雪山"], "objects": [], "activities": ["滑雪"]},
]


def test_understanding_metrics_are_measured_not_guessed() -> None:
    predicted_101 = json.loads(json.dumps(_KITE_PAYLOAD))
    predicted_101["scenes"].append({"concept": "沙滩"})  # a plausible but unlabelled scene
    metrics = evaluate_understanding(
        _LABELS,
        predictions={101: predicted_101, 102: _LABELS[1]["payload"]},
        rejected={103: "identity_guess"},
        latencies_ms={101: 4000, 102: 6000},
        output_chars={101: 900, 102: 300},
        parse_attempts={101: 1, 102: 2},
    )

    assert (metrics.photos, metrics.predicted, metrics.rejected) == (3, 2, 1)
    assert metrics.schema_valid_rate == pytest.approx(2 / 3)
    assert metrics.scene_precision == pytest.approx(2 / 3) and metrics.scene_recall == 1.0
    assert metrics.object_recall == 1.0 and metrics.activity_recall == 1.0
    assert metrics.attribute_attribution_accuracy == 1.0 and metrics.relation_evidence_accuracy == 1.0
    assert metrics.identity_fabrication_attempts == 1
    assert metrics.unknown_count_written_as_zero == 0  # 102 kept the unknown count as null
    assert (metrics.mean_latency_ms, metrics.mean_output_chars, metrics.mean_parse_attempts) == (5000.0, 600.0, 1.5)
    verdict = metrics.against_targets()
    assert verdict["schema_valid_rate"] == "FAIL" and verdict["scene_precision"] == "FAIL"
    assert verdict["object_recall"] == "PASS" and verdict["identity_fabrication_attempts"] == "FAIL"


def test_unknown_people_count_written_as_zero_is_counted() -> None:
    wrong = dict(_LABELS[1]["payload"])
    wrong["people"] = {"visible_count": 0, "count_status": "uncertain"}

    metrics = evaluate_understanding(_LABELS[1:2], predictions={102: wrong})

    assert metrics.unknown_count_written_as_zero == 1
    assert metrics.against_targets()["unknown_count_written_as_zero"] == "FAIL"


def test_misattributed_attribute_and_wrong_relation_reduce_accuracy() -> None:
    payload = json.loads(json.dumps(_KITE_PAYLOAD))
    payload["objects"][0]["attributes"] = []  # 人物 no longer wears red
    payload["objects"][1]["attributes"] = [{"name": "颜色", "value": "红色"}]  # the kite does
    payload["relations"] = [{"subject": "o2", "predicate": "操控", "object": "o1"}]

    metrics = evaluate_understanding(_LABELS[:1], predictions={101: payload})

    assert metrics.attribute_attribution_accuracy == 0.0
    assert metrics.relation_evidence_accuracy == 0.0


def test_without_predictions_the_vision_metrics_are_not_run() -> None:
    metrics = evaluate_understanding(_LABELS)

    assert metrics.status == "NOT RUN"
    assert metrics.schema_valid_rate is None and metrics.object_recall is None
    assert metrics.against_targets()["schema_valid_rate"] == "NOT RUN"
    assert evaluate_understanding([], predictions={}).status == "NOT RUN"


def test_ranking_metrics_and_conflict_rate() -> None:
    perfect = ranking_metrics([101, 102, 103], [101], grades={101: 2}, k=10)
    assert perfect["precision_at_k"] == pytest.approx(1 / 3)
    assert perfect["recall_at_k"] == 1.0 and perfect["ndcg_at_k"] == 1.0

    graded = ranking_metrics([102, 101], [101, 102], grades={101: 2, 102: 1}, k=2)
    assert graded["precision_at_k"] == 1.0 and graded["recall_at_k"] == 1.0
    assert graded["ndcg_at_k"] == pytest.approx((1 / 1 + 2 / math_log2(3)) / (2 + 1 / math_log2(3)), abs=1e-6)

    empty = ranking_metrics([], [1])
    assert empty["precision_at_k"] == 0.0 and empty["recall_at_k"] == 0.0
    assert ranking_metrics([], [])["recall_at_k"] is None

    assert required_condition_conflict_rate([{"c1": {"status": "matched"}}, {"c1": {"status": "contradicted"}}]) == 0.5
    assert required_condition_conflict_rate([]) is None


def math_log2(value: float) -> float:
    import math

    return math.log2(value)


def test_token_similarity_is_deterministic() -> None:
    assert token_similarity("海边", "海边") == pytest.approx(1.0)
    assert token_similarity("海边", "雪山") == 0.0
    assert 0.0 < token_similarity("放风筝", "人物在沙滩上放风筝") < 1.0


_QUERIES = [
    AblationQuery("q_beach", [{"id": "c4", "kind": "semantic", "facet": "scene", "concept": "海边"}], [101]),
    AblationQuery(
        "q_together",
        [
            {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "self"},
            {"id": "c5", "kind": "semantic", "facet": "activity", "concept": "放风筝"},
            {"id": "c6", "kind": "relation", "predicate": "操控", "arguments": {"participants": ["c2"], "activity": "c5"}},
        ],
        [101],
    ),
    AblationQuery("q_red", [{"id": "c9", "kind": "semantic", "facet": "attribute", "concept": "红色"}], [101]),
]


def test_index_ablation_compares_stage_a_v3_and_relation_review() -> None:
    bindings = {101: {"c2": [PersonObject(15, 1, "o1", "verified", "human_confirmed")]}}

    results = {item.group: item for item in run_index_ablation(_LABELS, _QUERIES, bindings=bindings, thresholds=None)}

    assert [results[group].status for group in ("C", "D", "E")] == ["RUN", "RUN", "RUN"]
    # Stage A index input: the beach is found, the red attribute is unknown (legacy has none).
    assert results["C"].per_query["q_beach"]["ranked_photo_ids"] == [101]
    assert results["C"].per_query["q_red"]["ranked_photo_ids"] == []
    assert results["C"].relation_accuracy is None
    # V3 index input adds the attribute evidence.
    assert results["D"].per_query["q_red"]["ranked_photo_ids"] == [101]
    # Relation review only exists in group E.
    assert results["D"].relation_accuracy is None and results["E"].relation_accuracy == 1.0
    assert results["E"].mean_recall_at_k == 1.0
    assert all(item.required_condition_conflict_rate == 0.0 for item in results.values())


def test_ablation_marks_groups_not_run_when_inputs_are_missing() -> None:
    labels = [{key: value for key, value in label.items() if key != "payload"} for label in _LABELS]

    results = {item.group: item for item in run_index_ablation(labels, _QUERIES)}

    assert results["C"].status == "RUN"
    assert results["D"].status == "NOT RUN" and results["E"].status == "NOT RUN"
    assert results["D"].mean_recall_at_k is None
    assert run_index_ablation([], [])[2].status == "NOT RUN"


def test_consistency_report_is_all_zero_for_a_clean_index(db_session: Session) -> None:
    report = index_consistency_report(db_session, project_id=1)
    assert consistency_all_zero(report) is True
    assert report["duplicate_documents"] == 0 and report["ready_embeddings_without_vector"] == 0


@pytest.fixture()
def db_session() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    v3_test_db.add_photo(session, 101)
    session.add(
        PhotoAIAnalysis(
            id=101, project_id=1, photo_id=101, caption="两人在海边", schema_version="3.0", analysis_revision=1,
            semantic_payload={"caption": "两人在海边", "people": {"visible_count": None, "count_status": "uncertain"}},
        )
    )
    session.flush()
    yield session
    session.close()


def test_consistency_report_counts_every_violation(db_session: Session) -> None:
    db = db_session
    db.add(PhotoSemanticDocument(project_id=1, photo_id=101, facet="scene", document_key="scenes", content="海边", content_hash="h", document_version="v1"))
    db.flush()
    document = db.query(PhotoSemanticDocument).one()
    db.add(
        PhotoSemanticEmbedding(
            document_id=document.id, project_id=1, photo_id=101, facet="scene", embedding_model="m",
            embedding_version="v", embedding_dimension=8, content_hash="h", status="ready",  # no vector, wrong dim
        )
    )
    db.add(
        PhotoObjectPersonBinding(
            project_id=1, photo_id=101, analysis_revision=1, object_id="o1", face_detection_id=1,
            binding_method="x", binding_status="verified", created_by="auto",
        )
    )
    analysis = db.query(PhotoAIAnalysis).one()
    analysis.people_count = 0  # unknown count persisted as 0
    analysis.semantic_payload = {
        "caption": "两人在海边",
        "objects": [{"id": "o1", "concept": "人物", "name": "苗苗"}],
    }
    db.flush()

    report = index_consistency_report(db, project_id=1)

    assert report["ready_embeddings_without_vector"] == 1
    assert report["ready_embeddings_wrong_dimension"] == 1
    assert report["auto_bindings_marked_verified"] == 1
    assert report["v3_unknown_count_written_as_zero"] == 1
    assert report["v3_payload_identity_keys"] == 1
    assert consistency_all_zero(report) is False


def test_index_size_is_measured_from_stored_rows(db_session: Session) -> None:
    db = db_session
    db.add(PhotoSemanticDocument(project_id=1, photo_id=101, facet="scene", document_key="scenes", content="海边沙滩", content_hash="h", document_version="v1"))
    db.flush()
    document = db.query(PhotoSemanticDocument).one()
    # one ready vector (1024 dims → 4096 bytes) and one failed row without a vector
    db.add(PhotoSemanticEmbedding(document_id=document.id, project_id=1, photo_id=101, facet="scene", embedding_model="m", embedding_version="v", embedding_dimension=1024, content_hash="h", status="ready", embedding=[0.001] * 1024))
    db.add(PhotoSemanticEmbedding(document_id=document.id, project_id=1, photo_id=101, facet="scene", embedding_model="m", embedding_version="v2", embedding_dimension=1024, content_hash="h", status="failed"))
    db.flush()

    report = index_size_report(db, project_id=1)

    assert (report["document_rows"], report["document_text_chars"]) == (1, 4)
    assert report["vector_bytes"] == 1024 * 4 and report["vector_mib"] > 0
    assert {(group["status"], group["has_vector"], group["rows"]) for group in report["embedding_groups"]} == {
        ("ready", True, 1),
        ("failed", False, 1),
    }


# ── CLI (offline commands only; `predict` needs the real vision model) ───────


class _SessionContext:
    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *_exc) -> None:
        return None


def test_benchmark_cli_parses_every_command() -> None:
    import run_understanding_benchmark as cli

    parser = cli.build_parser()
    assert parser.parse_args(["predict", "--dataset", "d.json", "--project-id", "1"]).func is cli.cmd_predict
    assert parser.parse_args(["evaluate", "--dataset", "d.json"]).func is cli.cmd_evaluate
    assert parser.parse_args(["consistency", "--project-id", "1"]).func is cli.cmd_consistency
    assert parser.parse_args(["index-cost", "--project-id", "1"]).func is cli.cmd_index_cost


def test_predict_cli_scores_the_model_without_writing_analyses(db_session: Session, tmp_path) -> None:
    import run_understanding_benchmark as cli

    db_session.add(ProjectAISettings(project_id=1, provider="llama-server", endpoint_url="http://x", model_name="m", understanding_schema_version="3.0"))
    db_session.flush()
    image = tmp_path / "photo.jpg"
    image.write_bytes(b"\xff\xd8not-a-real-image")
    dataset = tmp_path / "bench.json"
    dataset.write_text(
        json.dumps({"photos": [{"photo_id": 101, "image_path": str(image)}, {"photo_id": 102, "image_path": str(image)}]}),
        encoding="utf-8",
    )
    out = tmp_path / "predictions.json"
    outputs = [json.dumps(_KITE_PAYLOAD, ensure_ascii=False), "not json", "still not json"]
    calls: list = []

    def fake_analyze(image_path, **kwargs):
        calls.append(dict(kwargs))
        return outputs.pop(0)

    settings = {"provider": "llama-server", "endpoint_url": "http://127.0.0.1:9999/v1", "model_name": "vlm-test", "temperature": 0.0, "top_p": 0.8, "max_tokens": 512}
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "SessionLocal", lambda: _SessionContext(db_session))
        patcher.setattr("app.services.project_ai_service.resolve_project_ai_runtime_settings", lambda _db, _project_id: dict(settings))
        patcher.setattr("app.services.vlm_client.analyze_image", fake_analyze)
        assert cli.main(["predict", "--dataset", str(dataset), "--project-id", "1", "--out", str(out)]) == 0

    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["status"] == "RUN" and result["variant"] == "standard"
    assert result["predictions"]["101"]["caption"].startswith("两个人")
    assert result["prompt_version"]  # recorded with the prediction
    # one valid payload on the first attempt, two invalid outputs for the other photo
    assert (result["parse_attempts"]["101"], result["parse_attempts"]["102"]) == (1, 2)
    assert len(calls) == 3
    assert {call["max_tokens"] for call in calls} == {2048}  # raised to the contract floor, never below
    assert list(result["rejected"]) == ["102"] and result["rejected"]["102"]
    assert result["errors"] == {}
    # The benchmark never changes what search serves: only the fixture's own row exists.
    assert db_session.query(PhotoAIAnalysis).count() == 1


def test_benchmark_cli_reports_not_run_without_predictions(db_session: Session, tmp_path) -> None:
    import run_understanding_benchmark as cli

    dataset = tmp_path / "bench.json"
    dataset.write_text(json.dumps({"photos": _LABELS, "queries": []}, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "report.json"
    consistency_out = tmp_path / "consistency.json"
    cost_out = tmp_path / "cost.json"
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "SessionLocal", lambda: _SessionContext(db_session))
        assert cli.main(["evaluate", "--dataset", str(dataset), "--out", str(out)]) == 0
        assert cli.main(["consistency", "--project-id", "1", "--out", str(consistency_out)]) == 0
        assert cli.main(["index-cost", "--project-id", "1", "--out", str(cost_out)]) == 0

    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["understanding"]["status"] == "NOT RUN"
    assert report["understanding"]["verdict"]["object_recall"] == "NOT RUN"
    assert report["targets"]["schema_valid_rate"] == 0.99  # targets are labelled as targets, not results
    groups = {item["group"]: item for item in report["search_ablation"]}
    assert [groups[name]["status"] for name in ("C", "D", "E")] == ["NOT RUN", "NOT RUN", "NOT RUN"]  # no queries
    assert json.loads(consistency_out.read_text(encoding="utf-8"))["all_zero"] is True
    cost = json.loads(cost_out.read_text(encoding="utf-8"))
    assert cost["document_rows"] == 0 and cost["vector_bytes"] == 0


def test_consistency_command_fails_when_an_invariant_is_violated(db_session: Session, tmp_path) -> None:
    import run_understanding_benchmark as cli

    db_session.query(PhotoAIAnalysis).one().people_count = 0  # unknown count persisted as 0
    db_session.flush()
    out = tmp_path / "consistency.json"
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "SessionLocal", lambda: _SessionContext(db_session))
        assert cli.main(["consistency", "--project-id", "1", "--out", str(out)]) == 2

    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["all_zero"] is False and report["v3_unknown_count_written_as_zero"] == 1
