"""Analysis-job pipeline for Photo Understanding V3 (Phase 2, 3 and 8)."""

from __future__ import annotations

import json
import tempfile
import zlib
from typing import List
from unittest.mock import patch

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.config import settings
from app.models.ai import AIJob, PhotoAIAnalysis, ProjectAISettings, ProjectPromptTemplate
from app.models.semantic_index import PhotoObjectPersonBinding, PhotoSemanticDocument, PhotoSemanticEmbedding
from app.photo_understanding.contract import normalize_concept
from app.services.aijob_app_service import AIJobAppService
from app.services.embedding_client import EmbeddingRequestError
from app.services.semantic_index_service import SemanticIndexService

DIM = 1024
AI_SETTINGS = {
    "provider": "llama-server",
    "endpoint_url": "http://127.0.0.1:9999/v1/chat/completions",
    "api_key": "test",
    "model_name": "vision-test",
    "temperature": 0.1,
    "top_p": 0.8,
    "max_tokens": 1200,
    "retry_count": 1,
    "output_language": "zh-CN",
    "json_parse_strategy": "auto_extract",
    "active_prompt_template_id": None,
    "ai_service_profile_id": None,
}
EMBED_CFG = {
    "endpoint_url": "http://127.0.0.1:9999/v1",
    "api_key": "test",
    "model_name": "text-embed-test",
    "embedding_dimension": DIM,
    "timeout_seconds": 5,
    "input_prefix_document": None,
    "input_prefix_query": None,
    "batch_size": 8,
}

_V3_OUTPUT = json.dumps(
    {
        "schema_version": "3.0",
        "caption": "两个人在海边沙滩上放风筝。",
        "scenes": [{"concept": "海边", "confidence": 0.95}],
        "objects": [
            {"id": "o1", "concept": "人物", "kind": "person", "attributes": [{"name": "衣服颜色", "value": "红色"}]},
            {"id": "o2", "concept": "人物", "kind": "person", "attributes": []},
            {"id": "o3", "concept": "风筝"},
        ],
        "activities": [{"id": "a1", "concept": "放风筝", "participants": ["o1"], "objects": ["o3"], "confidence": 0.9}],
        "relations": [{"subject": "o1", "predicate": "操控", "object": "o3"}],
        "people": {"visible_count": None, "count_status": "uncertain"},
        "ocr": {"status": "not_detected", "items": []},
    },
    ensure_ascii=False,
)

_LEGACY_OUTPUT = json.dumps(
    {
        "caption": "夜市里的小吃摊",
        "scene_tags": ["夜市", "街道"],
        "object_tags": ["人物", "摊位"],
        "activity_tags": ["逛街"],
        "people_count": 2,
        "ocr_text": [],
        "location_clues": [],
        "quality_tags": ["清晰"],
        "search_keywords": ["夜市"],
        "confidence": 0.8,
    },
    ensure_ascii=False,
)


def _tokens(text: str) -> set:
    normalized = normalize_concept(text)
    if len(normalized) < 2:
        return {normalized}
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)}


class TokenEmbedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.attempts = 0
        self.texts: List[str] = []

    def __call__(self, texts, **kwargs):
        self.attempts += 1
        if self.fail:
            raise EmbeddingRequestError("embedding service down", retryable=True, code="connect_error")
        self.texts.extend(texts)
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text: str) -> List[float]:
        values = [0.0] * DIM
        for token in _tokens(text):
            values[zlib.crc32(token.encode("utf-8")) % DIM] += 1.0
        return values


class FakeVLM:
    def __init__(self, outputs: List[str], hook=None) -> None:
        self.outputs = list(outputs)
        self.hook = hook
        self.calls: List[dict] = []

    def __call__(self, image_path, **kwargs):
        self.calls.append(dict(kwargs))
        if self.hook is not None:
            self.hook()
        return self.outputs.pop(0)


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    try:
        yield session
    finally:
        session.close()


def _enable(db: Session, schema_version: str = "3.0", variant: str = "standard") -> None:
    db.add(
        ProjectAISettings(
            project_id=1,
            provider="llama-server",
            endpoint_url="http://127.0.0.1:9999/v1/chat/completions",
            model_name="vision-test",
            understanding_schema_version=schema_version,
            understanding_prompt_variant=variant,
        )
    )
    db.add(
        ProjectPromptTemplate(
            project_id=1, name="默认图片分析模板", task_type="image_analysis", user_prompt="分析", is_active=True, version=1
        )
    )
    db.flush()


def _job(db: Session, photo_id: int = 101) -> AIJob:
    v3_test_db.add_photo(db, photo_id)
    job = AIJob(id=photo_id, project_id=1, photo_id=photo_id, job_type="analyze", status="queued", retry_count=0)
    db.add(job)
    db.flush()
    return job


class _Run:
    """Runs one analysis job with every external dependency faked."""

    def __init__(self, db: Session, vlm: FakeVLM, embedder: TokenEmbedder = None) -> None:
        self.db = db
        self.vlm = vlm
        self.embedder = embedder or TokenEmbedder()
        self.legacy_embedding_calls = []
        self.image = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
        self.image.write(b"jpeg-bytes-for-hash")
        self.image.close()

    def legacy_embedding(self, *args, **kwargs):
        self.legacy_embedding_calls.append(kwargs.get("photo_id"))

    def __enter__(self):
        self._patches = [
            patch("app.services.aijob_app_service.resolve_project_ai_runtime_settings", return_value=dict(AI_SETTINGS)),
            patch("app.services.aijob_app_service.resolve_embedding_settings_strict", return_value=dict(EMBED_CFG)),
            patch("app.services.aijob_app_service.analyze_image", self.vlm),
            patch("app.services.aijob_app_service.upsert_photo_embeddings", self.legacy_embedding),
            patch("app.services.semantic_index_service.embed_texts", self.embedder),
            patch.object(AIJobAppService, "_pick_image_path", return_value=self.image.name),
        ]
        for item in self._patches:
            item.start()
        return self

    def __exit__(self, *exc_info) -> None:
        for item in self._patches:
            item.stop()


def _analysis(db: Session, photo_id: int = 101):
    return db.query(PhotoAIAnalysis).filter_by(project_id=1, photo_id=photo_id).one()


def _analysis_photo_status(db: Session, photo_id: int = 101):
    from app.models.photo import Photo

    return db.get(Photo, photo_id).status


def test_v3_job_stores_evidence_documents_vectors_and_derived_tags(db: Session) -> None:
    _enable(db)
    job = _job(db)
    vlm = FakeVLM([_V3_OUTPUT])

    with _Run(db, vlm) as run:
        AIJobAppService(db).process_job(job)
        db.flush()

    analysis = _analysis(db)
    assert job.status == "success" and job.last_error_code is None
    assert analysis.schema_version == "3.0" and analysis.analysis_revision == 1
    assert analysis.analysis_status == "ready"
    assert analysis.semantic_payload["activities"][0]["concept"] == "放风筝"
    assert analysis.analysis_completeness["people"] == {"count": None, "status": "uncertain"}
    assert analysis.prompt_version.startswith("pu_v3.0.0+standard+schema:")
    assert analysis.source_file_hash == "hash-101"
    assert len(analysis.input_image_hash) == 64  # the image actually sent to the model
    # Legacy display columns are a derived view of the payload.
    assert analysis.scene_tags == ["海边"] and analysis.activity_tags == ["放风筝"]
    assert analysis.object_tags == ["人物", "风筝"]
    assert analysis.people_count is None  # unknown people count is never written as 0
    assert "海边" in analysis.search_keywords and analysis.raw_result["semantic_concepts"]
    # Derived layers were built in the same job.
    facets = {row.facet for row in db.query(PhotoSemanticDocument).filter_by(project_id=1, photo_id=101)}
    assert facets == {"global", "scene", "activity", "object", "attribute", "relation"}
    embeddings = db.query(PhotoSemanticEmbedding).filter_by(project_id=1, photo_id=101).all()
    assert len(embeddings) == 6 and {row.status for row in embeddings} == {"ready"}
    assert run.legacy_embedding_calls == [101]  # the V2 composite vectors are still built
    assert job.model_params["understanding_schema_version"] == "3.0"
    assert job.model_params["duration_ms"] >= 0 and job.model_params["output_chars"] == len(_V3_OUTPUT)
    metrics = job.model_params["performance_metrics"]
    assert metrics["metrics_version"] == "1.0"
    assert metrics["settings_resolve_ms"] >= 0
    assert metrics["image_hash_ms"] >= 0
    assert metrics["inference"]["attempts"] == 1 and metrics["inference"]["request_ms"] >= 0
    assert metrics["parse_ms"] >= 0 and metrics["analysis_persist_ms"] >= 0
    assert metrics["embedding_ms"] >= 0 and metrics["semantic_index_ms"] >= 0
    assert metrics["cache_invalidate_ms"] >= 0 and metrics["processing_total_ms"] >= 0
    assert metrics["vlm_attempt_metrics"][0]["max_tokens"] >= 2048
    # Prompt: the real JSON contract is injected and no file/path/time facts are sent.
    system_text = vlm.calls[0]["system_text"]
    assert '"PhotoUnderstandingV3"' in system_text and "people" in system_text
    assert "IMG" not in system_text and "hash-101" not in system_text and "101.jpg" not in system_text
    assert job.prompt_template_id is None  # default V3 prompt, no project template


def test_v3_job_output_budget_is_raised_to_the_contract_floor(db: Session) -> None:
    _enable(db)
    job = _job(db)
    vlm = FakeVLM([_V3_OUTPUT])

    with _Run(db, vlm):
        AIJobAppService(db).process_job(job)

    assert vlm.calls[0]["max_tokens"] >= 2048  # project default is 1200


def test_compact_variant_uses_the_same_contract_with_a_shorter_prompt(db: Session) -> None:
    _enable(db, variant="compact")
    job = _job(db)

    with _Run(db, FakeVLM([_V3_OUTPUT])) as run:
        AIJobAppService(db).process_job(job)

    system_text = run.vlm.calls[0]["system_text"]
    assert "JSON Schema（必须严格遵守）" not in system_text and "数据结构（shape" in system_text
    assert run.vlm.calls[0]["max_tokens"] >= 1024
    assert _analysis(db).prompt_version.startswith("pu_v3.0.0+compact")


def test_project_template_can_add_instructions_but_not_the_contract(db: Session) -> None:
    _enable(db)
    db.add(
        ProjectPromptTemplate(
            project_id=1,
            name="V3 补充要求",
            task_type="photo_understanding_v3",
            system_prompt="重点描述服装与动作。文件 {{filename}} 拍摄于 {{taken_at}}",
            user_prompt="请特别注意风筝的颜色 {{gps_text}}",
            is_active=True,
            version=2,
        )
    )
    db.flush()
    job = _job(db)
    vlm = FakeVLM([_V3_OUTPUT])

    with _Run(db, vlm):
        AIJobAppService(db).process_job(job)

    request = vlm.calls[0]
    assert "重点描述服装与动作" in request["system_text"]
    # Project instructions may not re-introduce file names, time or GPS.
    assert "{{" not in request["system_text"] + request["prompt_text"]
    assert "taken_at" not in request["system_text"] + request["prompt_text"]
    assert "请特别注意风筝的颜色" in request["prompt_text"]
    assert '"PhotoUnderstandingV3"' in request["system_text"]  # contract still injected
    assert job.prompt_template_id is not None
    assert "+tpl:" in _analysis(db).prompt_version


def test_invalid_output_is_retried_once_then_fails_without_touching_the_last_good_analysis(db: Session) -> None:
    _enable(db)
    job = _job(db)
    db.add(
        PhotoAIAnalysis(
            id=9001, project_id=1, photo_id=101, caption="last good analysis", scene_tags=["旧标签"],
            schema_version="3.0", analysis_revision=4, analysis_status="ready",
            semantic_payload={"caption": "last good analysis"},
        )
    )
    db.flush()
    vlm = FakeVLM(["这不是 JSON，只是描述。", '{"caption": "x", "people": {"visible_count": null, "count_status": "observed"}}'])

    with _Run(db, vlm):
        AIJobAppService(db).process_job(job)
        db.flush()

    analysis = _analysis(db)
    assert len(vlm.calls) == 2  # one strict retry with the contract reminder
    assert "people.visible_count" in vlm.calls[1]["prompt_text"] or "完整" in vlm.calls[1]["prompt_text"]
    assert job.status == "queued" and job.last_error_code == "retryable_error"
    assert job.parse_error.startswith("VLMRequestError") and "understanding_schema_invalid" in job.parse_error
    metrics = job.model_params["performance_metrics"]
    assert metrics["inference"]["attempts"] == 2
    assert metrics["parse_attempt_codes"] == ["json_not_found", "schema_invalid"]
    assert len(metrics["vlm_attempt_metrics"]) == 2
    assert metrics["processing_total_ms"] >= 0
    assert analysis.caption == "last good analysis" and analysis.analysis_revision == 4
    assert analysis.semantic_payload == {"caption": "last good analysis"}
    assert db.query(PhotoSemanticDocument).filter_by(photo_id=101).count() == 0


def test_fabricated_identity_is_rejected_and_never_stored(db: Session) -> None:
    _enable(db)
    job = _job(db)
    raw = json.loads(_V3_OUTPUT)
    raw["objects"][0]["name"] = "苗苗"

    with _Run(db, FakeVLM([json.dumps(raw, ensure_ascii=False), json.dumps(raw, ensure_ascii=False)])):
        AIJobAppService(db).process_job(job)
        db.flush()

    assert "understanding_identity_guess" in job.parse_error
    assert db.query(PhotoAIAnalysis).filter_by(photo_id=101).count() == 0


def test_older_job_never_overwrites_a_newer_analysis(db: Session) -> None:
    _enable(db)
    job = _job(db)

    def newer_analysis_lands():
        # Another job finishes while this one is talking to the model.
        db.add(
            PhotoAIAnalysis(
                id=9101, project_id=1, photo_id=101, caption="newer analysis", schema_version="3.0", analysis_revision=3,
                semantic_payload={"caption": "newer analysis"},
            )
        )
        db.flush()

    with _Run(db, FakeVLM([_V3_OUTPUT], hook=newer_analysis_lands)) as run:
        AIJobAppService(db).process_job(job)
        db.flush()

    assert job.status == "failed" and job.last_error_code == "superseded_stale_analysis"
    assert "newer analysis is kept" in job.error_message
    assert _analysis(db).caption == "newer analysis" and _analysis(db).analysis_revision == 3
    assert run.legacy_embedding_calls == []  # nothing derived from the discarded result
    assert db.query(PhotoSemanticDocument).count() == 0


def test_lost_claim_generation_cannot_persist_a_result(db: Session) -> None:
    _enable(db)
    job = _job(db)
    job.status = "running"
    job.locked_by = "worker-a"
    job.claim_generation = 7
    db.flush()

    def another_worker_reclaims():
        job.claim_generation = 8
        job.locked_by = "worker-b"
        db.flush()

    settings.revision_fencing_enabled = True
    try:
        with _Run(db, FakeVLM([_V3_OUTPUT], hook=another_worker_reclaims)):
            AIJobAppService(db).process_job(job)
            db.flush()
    finally:
        settings.revision_fencing_enabled = False

    assert job.status == "running" and job.claim_generation == 8
    assert db.query(PhotoAIAnalysis).count() == 0


def test_reanalysis_replaces_evidence_in_place_and_bumps_the_revision(db: Session) -> None:
    _enable(db)
    first_job = _job(db)
    with _Run(db, FakeVLM([_V3_OUTPUT])):
        AIJobAppService(db).process_job(first_job)
    db.flush()

    changed = json.loads(_V3_OUTPUT)
    changed["caption"] = "黄昏的海边，有人在收风筝。"
    changed["activities"] = []
    second_job = AIJob(id=102, project_id=1, photo_id=101, job_type="reanalyze", status="queued", retry_count=0)
    db.add(second_job)
    db.flush()
    with _Run(db, FakeVLM([json.dumps(changed, ensure_ascii=False)])) as run:
        AIJobAppService(db).process_job(second_job)
        db.flush()

    analysis = _analysis(db)
    facets = {row.facet for row in db.query(PhotoSemanticDocument).filter_by(project_id=1, photo_id=101)}
    assert analysis.analysis_revision == 2 and analysis.caption.startswith("黄昏")
    assert analysis.activity_tags == []
    assert "activity" not in facets  # the activity is gone; the relation is still reported
    assert db.query(PhotoSemanticEmbedding).filter_by(photo_id=101).count() == 5
    # Unchanged documents reuse their vectors; only the caption was re-embedded.
    assert len(run.embedder.texts) == 1


def test_embedding_failure_keeps_the_analysis_and_leaves_vectors_non_ready(db: Session) -> None:
    _enable(db)
    job = _job(db)

    def failing_legacy_embedding(*args, **kwargs):
        raise EmbeddingRequestError("legacy embedding down", retryable=True, code="connect_error")

    with _Run(db, FakeVLM([_V3_OUTPUT]), embedder=TokenEmbedder(fail=True)) as run:
        with patch("app.services.aijob_app_service.upsert_photo_embeddings", failing_legacy_embedding):
            AIJobAppService(db).process_job(job)
            db.flush()

    assert job.status == "success"
    assert _analysis(db).schema_version == "3.0"
    statuses = {row.status for row in db.query(PhotoSemanticEmbedding).filter_by(project_id=1, photo_id=101)}
    assert statuses == {"failed"}
    assert run.embedder.attempts >= 1  # the embedding was attempted


def test_async_mode_persists_an_index_task_and_never_reloads_the_vlm(db: Session) -> None:
    _enable(db)
    job = _job(db)
    settings.pipeline_v31_enabled = True
    settings.async_semantic_index_enabled = True
    try:
        with _Run(db, FakeVLM([_V3_OUTPUT])) as run:
            AIJobAppService(db).process_job(job)
            db.flush()

        assert job.status == "success"
        assert run.vlm.calls and run.legacy_embedding_calls == []
        assert run.embedder.attempts == 0
        assert _analysis(db).analysis_revision == 1
        assert _analysis_photo_status(db) == "ai_analyzed"
        index_jobs = (
            db.query(AIJob)
            .filter(AIJob.job_type == "semantic_index", AIJob.status == "queued")
            .all()
        )
        assert len(index_jobs) == 1
        assert index_jobs[0].model_params["analysis_revision"] == 1
        assert db.query(PhotoSemanticDocument).count() == 0

        # The index worker does not need the VLM: it reads the committed L1.
        with patch(
            "app.services.aijob_app_service.resolve_embedding_settings_strict",
            return_value=dict(EMBED_CFG),
        ), patch(
            "app.services.aijob_app_service.upsert_photo_embeddings",
            run.legacy_embedding,
        ), patch("app.services.semantic_index_service.embed_texts", run.embedder):
            AIJobAppService(db).process_job(index_jobs[0])
            db.flush()
    finally:
        settings.pipeline_v31_enabled = False
        settings.async_semantic_index_enabled = False

    assert index_jobs[0].status == "success"
    assert _analysis_photo_status(db) == "ai_indexed"
    assert db.query(PhotoSemanticDocument).count() > 0
    assert db.query(PhotoSemanticEmbedding).filter_by(photo_id=101).count() > 0


def test_async_embedding_failure_retries_index_without_reloading_the_vlm(db: Session) -> None:
    _enable(db)
    job = _job(db)
    settings.pipeline_v31_enabled = True
    settings.async_semantic_index_enabled = True
    try:
        with _Run(db, FakeVLM([_V3_OUTPUT])) as run:
            AIJobAppService(db).process_job(job)
            db.flush()

        index_job = (
            db.query(AIJob)
            .filter(AIJob.job_type == "semantic_index", AIJob.status == "queued")
            .one()
        )
        with patch(
            "app.services.aijob_app_service.resolve_embedding_settings_strict",
            side_effect=EmbeddingRequestError(
                "embedding service down", retryable=True, code="connect_error"
            ),
        ):
            AIJobAppService(db).process_job(index_job)
            db.flush()
    finally:
        settings.pipeline_v31_enabled = False
        settings.async_semantic_index_enabled = False

    assert job.status == "success"
    assert index_job.status == "queued" and index_job.retry_count == 1
    assert index_job.last_error_code == "retryable_error"
    assert _analysis(db).analysis_revision == 1
    assert db.query(PhotoSemanticDocument).count() == 0


def test_semantic_index_failure_never_fails_a_successful_analysis(db: Session) -> None:
    _enable(db)
    job = _job(db)

    with _Run(db, FakeVLM([_V3_OUTPUT])):
        with patch.object(SemanticIndexService, "index_analysis", side_effect=RuntimeError("index exploded")):
            AIJobAppService(db).process_job(job)
            db.flush()

    assert job.status == "success"
    assert _analysis(db).caption.startswith("两个人在海边")


def test_legacy_project_keeps_the_tag_prompt_and_still_feeds_stage_a_documents(db: Session) -> None:
    _enable(db, schema_version="legacy")
    job = _job(db)

    with _Run(db, FakeVLM([_LEGACY_OUTPUT])):
        AIJobAppService(db).process_job(job)
        db.flush()

    analysis = _analysis(db)
    assert analysis.schema_version == "legacy" and analysis.analysis_revision == 1
    assert analysis.semantic_payload is None and analysis.analysis_completeness is None
    assert analysis.caption == "夜市里的小吃摊" and analysis.scene_tags == ["夜市", "街道"]
    docs = {row.facet: row for row in db.query(PhotoSemanticDocument).filter_by(project_id=1, photo_id=101)}
    assert sorted(docs) == ["activity", "global", "object", "scene"]
    assert docs["scene"].source_kind == "legacy_analysis" and docs["scene"].content == "夜市、街道"


def test_face_scan_job_refreshes_object_bindings_for_a_v3_analysis(db: Session) -> None:
    _enable(db)
    job = _job(db)
    with _Run(db, FakeVLM([_V3_OUTPUT])):
        AIJobAppService(db).process_job(job)
    db.flush()

    scan_job = AIJob(id=103, project_id=1, photo_id=101, job_type="face_scan", status="running", retry_count=0)
    db.add(scan_job)
    db.flush()
    from app.services.face_scan_service import FaceScanResult

    with patch("app.services.aijob_app_service.FaceScanService.scan_photo") as scan, patch(
        "app.services.aijob_app_service.cluster_unknown_faces"
    ), patch("app.services.aijob_app_service.refresh_auto_bindings") as refresh:
        scan.return_value = FaceScanResult(
            project_id=1, photo_id=101, provider="opencv", detector_model="yunet", embedding_model="sface",
            faces_detected=0, detections_created=0, detections_updated=0, embeddings_created=0,
            embeddings_updated=0, auto_assigned=0, review_pending=0, failures=0, message="ok",
        )
        AIJobAppService(db).process_job(scan_job)
        db.flush()

    assert scan_job.status == "success"
    assert refresh.call_count == 1 and refresh.call_args.kwargs["photo_id"] == 101
    assert db.query(PhotoObjectPersonBinding).count() == 0
