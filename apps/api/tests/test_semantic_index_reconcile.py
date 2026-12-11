"""Project-scoped reconciliation from consistency findings to index jobs."""

from __future__ import annotations

import zlib

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

import v3_test_db
from app.models.ai import AIJob, PhotoAIAnalysis
from app.services.semantic_index_reconcile_service import (
    SemanticIndexReconcileService,
)
from app.services.semantic_index_tools import run_backfill

DIM = 1024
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


class TokenEmbedder:
    def __call__(self, texts, **kwargs):
        from app.photo_understanding.contract import normalize_concept

        vectors = []
        for text in texts:
            normalized = normalize_concept(text)
            tokens = (
                {normalized[index : index + 2] for index in range(len(normalized) - 1)}
                if len(normalized) >= 2
                else {normalized}
            )
            vector = [0.0] * DIM
            for token in tokens:
                vector[zlib.crc32(token.encode("utf-8")) % DIM] += 1.0
            vectors.append(vector)
        return vectors


def _analysis(db: Session, photo_id: int, *, project_id: int = 1) -> PhotoAIAnalysis:
    v3_test_db.add_photo(db, photo_id, project_id=project_id)
    analysis = PhotoAIAnalysis(
        project_id=project_id,
        photo_id=photo_id,
        caption=f"photo {photo_id}",
        scene_tags=["海边"],
        object_tags=["风筝"],
        activity_tags=["放风筝"],
        source_file_hash=f"hash-{photo_id}",
    )
    db.add(analysis)
    db.flush()
    return analysis


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    v3_test_db.add_project(session, 2)
    try:
        yield session
    finally:
        session.close()


def test_reconcile_missing_analyses_and_is_project_scoped(db: Session) -> None:
    own = [_analysis(db, photo_id) for photo_id in (301, 302)]
    _analysis(db, 901, project_id=2)

    result = SemanticIndexReconcileService(db).reconcile(
        1,
        scope="missing",
        dry_run=True,
    )
    assert result.selected_photo_ids == [301, 302]
    assert result.jobs_created == 0 and result.dry_run is True
    assert db.query(AIJob).count() == 0

    result = SemanticIndexReconcileService(db).reconcile(1, scope="missing")
    assert result.selected_photo_ids == [301, 302]
    assert result.jobs_created == 2 and result.reused_active == 0
    jobs = db.query(AIJob).filter(AIJob.job_type == "semantic_index").all()
    assert sorted(job.photo_id for job in jobs) == [301, 302]
    assert all(job.priority == 40 for job in jobs)
    assert all(job.project_id == 1 for job in jobs)
    assert [job.model_params["analysis_revision"] for job in sorted(jobs, key=lambda item: item.photo_id)] == [
        own[0].analysis_revision,
        own[1].analysis_revision,
    ]


def test_failed_index_scope_queues_without_a_vlm_request(db: Session) -> None:
    analysis = _analysis(db, 303)
    run_backfill(db, project_id=1, scope="missing", embed_cfg=EMBED_CFG, embed_fn=TokenEmbedder())
    db.commit()
    db.expunge_all()
    db.execute(text("update photo_semantic_embeddings set status = 'failed' where photo_id = 303"))
    db.commit()
    print("raw_statuses", [tuple(row) for row in db.execute(text("select photo_id,status from photo_semantic_embeddings"))])

    service = SemanticIndexReconcileService(db)
    result = service.reconcile(1, scope="failed", limit=10)

    assert result.selected_photo_ids == [303]
    assert result.jobs_created == 1
    job = db.query(AIJob).filter(AIJob.job_type == "semantic_index").one()
    assert job.photo_id == 303
    assert job.model_params["analysis_revision"] == analysis.analysis_revision

    result = service.reconcile(1, scope="failed", limit=10)
    assert result.jobs_created == 0 and result.reused_active == 1
    assert db.query(AIJob).filter(AIJob.job_type == "semantic_index").count() == 1


def test_status_reports_consistency_and_pending_reconcile_work(db: Session) -> None:
    _analysis(db, 304)
    status = SemanticIndexReconcileService(db).status(1)

    assert status["project_id"] == 1
    assert status["pending"]["missing"] == [304]
    assert status["pending"]["changed"] == []
    assert status["pending"]["failed"] == []
    assert status["consistency"] == {}

    detailed = SemanticIndexReconcileService(db).status(1, include_consistency=True)
    assert detailed["consistency"]["duplicate_documents"] == 0
