"""Stage A backfill and Stage C upgrade tooling (Phase 9)."""

from __future__ import annotations

import json
import zlib
from typing import List

import pytest
from sqlalchemy.orm import Session

import v3_test_db
from app.models.ai import AIJob, PhotoAIAnalysis, ProjectAISettings
from app.services.embedding_client import EmbeddingRequestError
from app.services.semantic_index_service import SemanticIndexService
from app.services.semantic_index_tools import (
    UnderstandingUpgradeRefusedError,
    backfill_batch,
    count_queued_upgrades,
    enqueue_understanding_upgrade,
    mark_stale_analyses,
    prune_orphan_documents,
    run_backfill,
    select_backfill_photo_ids,
)

DIM = 1024
CFG = {
    "endpoint_url": "http://127.0.0.1:9999/v1",
    "api_key": "test",
    "model_name": "text-embed-test",
    "embedding_dimension": DIM,
    "timeout_seconds": 5,
    "input_prefix_document": None,
    "input_prefix_query": None,
    "batch_size": 4,
}


def _tokens(text: str) -> set:
    from app.photo_understanding.contract import normalize_concept

    normalized = normalize_concept(text)
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)} or {normalized}


class TokenEmbedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def __call__(self, texts, **kwargs):
        if self.fail:
            raise EmbeddingRequestError("embedding service down", retryable=True, code="connect_error")
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text: str) -> List[float]:
        values = [0.0] * DIM
        for token in _tokens(text):
            values[zlib.crc32(token.encode("utf-8")) % DIM] += 1.0
        return values


def _legacy(db: Session, photo_id: int, project_id: int = 1, **overrides) -> PhotoAIAnalysis:
    v3_test_db.add_photo(db, photo_id, project_id=project_id)
    values = {
        "id": photo_id if project_id == 1 else photo_id + 10000,
        "project_id": project_id,
        "photo_id": photo_id,
        "caption": f"照片 {photo_id}",
        "scene_tags": ["海边"],
        "object_tags": ["人物"],
        "activity_tags": ["放风筝"],
        "source_file_hash": f"hash-{photo_id}",
    }
    values.update(overrides)
    row = PhotoAIAnalysis(**values)
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def db() -> Session:
    session = v3_test_db.make_session()
    v3_test_db.add_project(session, 1)
    v3_test_db.add_project(session, 2)
    for photo_id in (101, 102, 103, 104, 105, 106):
        _legacy(session, photo_id)
    _legacy(session, 201, project_id=2)
    try:
        yield session
    finally:
        session.close()


def test_backfill_scope_selection_is_cursor_based_and_project_scoped(db: Session) -> None:
    assert select_backfill_photo_ids(db, project_id=1, scope="missing", limit=2) == [101, 102]
    assert select_backfill_photo_ids(db, project_id=1, scope="missing", after_photo_id=104) == [105, 106]
    assert select_backfill_photo_ids(db, project_id=1, scope="missing", after_photo_id=106) == []
    assert select_backfill_photo_ids(db, project_id=2) == [201]
    with pytest.raises(ValueError):
        select_backfill_photo_ids(db, project_id=1, scope="everything")


def test_stage_a_backfills_everything_without_a_vision_model(db: Session) -> None:
    commits = []

    report = run_backfill(
        db, project_id=1, scope="missing", batch_size=2, embed_cfg=CFG, commit=lambda: commits.append(1),
        embed_fn=TokenEmbedder(),
    )

    assert report.complete is True and report.stopped_on_error is False
    assert (report.batches, report.scanned, report.indexed) == (3, 6, 6)
    assert report.documents_created == 4 * 6 and report.embeddings_created == 4 * 6
    assert report.embeddings_reused == 3 * 5  # identical facet texts across photos
    assert report.embeddings_failed == 0
    assert len(commits) == 3  # one commit per batch
    assert select_backfill_photo_ids(db, project_id=1, scope="missing") == []
    status = SemanticIndexService(db).get_status(1)
    assert status["indexed_photos"] == 6 and status["analyzed_photos_v3"] == 0
    # Another project is untouched.
    assert select_backfill_photo_ids(db, project_id=2) == [201]
    assert db.query(AIJob).count() == 0  # a backfill never queues analysis jobs


def test_backfill_is_idempotent_and_cheap_when_repeated(db: Session) -> None:
    run_backfill(db, project_id=1, scope="all", batch_size=3, embed_cfg=CFG, embed_fn=TokenEmbedder())
    second = run_backfill(db, project_id=1, scope="all", batch_size=3, embed_cfg=CFG, embed_fn=TokenEmbedder())

    assert (second.documents_created, second.embeddings_created) == (0, 0)
    assert (second.documents_unchanged, second.embeddings_unchanged) == (24, 24)


def test_dry_run_reports_without_writing(db: Session) -> None:
    report = run_backfill(db, project_id=1, scope="missing", batch_size=2, dry_run=True, embed_fn=TokenEmbedder())

    assert report.scanned == 6 and report.indexed == 0
    assert db.query(v3_test_db.semantic_models.PhotoSemanticDocument).count() == 0
    assert db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).count() == 0


def test_changed_and_failed_scopes_reindex_only_what_needs_it(db: Session) -> None:
    run_backfill(db, project_id=1, scope="missing", batch_size=10, embed_cfg=CFG, embed_fn=TokenEmbedder())
    db.query(PhotoAIAnalysis).filter_by(photo_id=103).one().analysis_revision = 5
    db.flush()

    assert select_backfill_photo_ids(db, project_id=1, scope="changed") == [103]
    changed = run_backfill(db, project_id=1, scope="changed", batch_size=10, embed_cfg=CFG, embed_fn=TokenEmbedder())
    assert (changed.indexed, changed.embeddings_unchanged, changed.embeddings_created) == (1, 4, 0)
    assert select_backfill_photo_ids(db, project_id=1, scope="changed") == []

    db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).filter_by(photo_id=104).update(
        {"status": "failed"}, synchronize_session=False
    )
    db.flush()
    assert select_backfill_photo_ids(db, project_id=1, scope="failed") == [104]
    assert select_backfill_photo_ids(db, project_id=1, scope="all") == [101, 102, 103, 104, 105, 106]


def test_stale_sources_are_skipped_and_flagged(db: Session) -> None:
    db.get(v3_test_db.photo_models.Photo, 102).file_hash = "hash-102-v2"
    db.flush()

    report = run_backfill(db, project_id=1, scope="missing", batch_size=10, embed_cfg=CFG, embed_fn=TokenEmbedder())

    assert report.skipped_stale == 1 and report.indexed == 5
    assert db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).filter_by(photo_id=102).count() == 0
    assert mark_stale_analyses(db, project_id=1) == 1
    assert db.query(PhotoAIAnalysis).filter_by(photo_id=102).one().analysis_status == "stale"


def test_embedding_outage_stops_instead_of_failing_the_whole_library(db: Session) -> None:
    commits = []

    report = run_backfill(
        db, project_id=1, scope="missing", batch_size=2, embed_cfg=dict(CFG, batch_size=2),
        commit=lambda: commits.append(1), sleep_seconds=0, embed_fn=TokenEmbedder(),
    )
    assert report.complete  # sanity: the healthy path finishes

    db.flush()  # the in-test commit hook does not flush; persist the first run
    db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).delete(synchronize_session=False)
    db.query(v3_test_db.semantic_models.PhotoSemanticDocument).delete(synchronize_session=False)
    db.flush()
    db.expunge_all()  # bulk deletes bypass the identity map; SQLite reuses rowids

    class Outage(TokenEmbedder):
        def __init__(self) -> None:
            super().__init__(fail=True)

    stopped = run_backfill(
        db, project_id=1, scope="missing", batch_size=2, embed_cfg=CFG,
        commit=lambda: commits.append(1), embed_fn=Outage(),
    )

    assert stopped.stopped_on_error is True and stopped.complete is False
    assert stopped.batches == 1 and stopped.indexed == 2
    assert "embedding service down" in stopped.embedding_error
    assert len(commits) == 4  # three healthy batches + the stopped one
    statuses = {row.status for row in db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).all()}
    assert statuses == {"failed"}  # never "ready" without a vector
    # Resume: the stopped batch left failed (non-ready) vectors, the rest was
    # never touched. Neither group is ever reported as ready.
    db.flush()  # the real CLI commits after each batch
    failed_selection = select_backfill_photo_ids(db, project_id=1, scope="failed")
    rows = sorted({(row.photo_id, row.status) for row in db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).all()})
    assert failed_selection == [101, 102], (failed_selection, rows)
    assert select_backfill_photo_ids(db, project_id=1, scope="missing") == [103, 104, 105, 106]


def test_max_photos_bounds_a_run(db: Session) -> None:
    report = run_backfill(db, project_id=1, scope="missing", batch_size=2, max_photos=3, embed_cfg=CFG, embed_fn=TokenEmbedder())

    assert (report.scanned, report.complete, report.next_after_photo_id) == (3, False, 103)


def test_orphaned_documents_are_pruned(db: Session) -> None:
    run_backfill(db, project_id=1, scope="missing", batch_size=10, embed_cfg=CFG, embed_fn=TokenEmbedder())
    db.query(PhotoAIAnalysis).filter_by(photo_id=105).delete(synchronize_session=False)
    db.flush()

    assert prune_orphan_documents(db, project_id=1) == 4
    assert db.query(v3_test_db.semantic_models.PhotoSemanticDocument).filter_by(photo_id=105).count() == 0
    assert db.query(v3_test_db.semantic_models.PhotoSemanticEmbedding).filter_by(photo_id=105).count() == 0
    assert prune_orphan_documents(db, project_id=1) == 0


# ── Stage C ──────────────────────────────────────────────────────────────────


def test_upgrade_refuses_a_legacy_project_and_empty_selection(db: Session) -> None:
    with pytest.raises(UnderstandingUpgradeRefusedError) as raised:
        enqueue_understanding_upgrade(db, project_id=1, photo_ids=[101])
    assert "refusing to queue re-analysis" in str(raised.value)

    db.add(ProjectAISettings(project_id=1, provider="llama-server", endpoint_url="http://x", model_name="m", understanding_schema_version="3.0"))
    db.flush()
    with pytest.raises(ValueError):
        enqueue_understanding_upgrade(db, project_id=1, photo_ids=[])


def test_upgrade_queues_only_the_listed_legacy_photos(db: Session) -> None:
    db.add(ProjectAISettings(project_id=1, provider="llama-server", endpoint_url="http://x", model_name="m", understanding_schema_version="3.0"))
    db.add(PhotoAIAnalysis(id=9001, project_id=1, photo_id=101, caption="v3", schema_version="3.0", analysis_revision=2))
    db.query(PhotoAIAnalysis).filter_by(photo_id=101, schema_version="legacy").delete(synchronize_session=False)
    v3_test_db.add_photo(db, 301)
    db.flush()
    selection = [101, 102, 201, 301, 103, 102]

    plan = enqueue_understanding_upgrade(db, project_id=1, photo_ids=selection, dry_run=True)

    assert plan.candidates == [102, 103]
    assert plan.already_v3 == [101]
    assert plan.not_in_project == [201] and plan.not_analyzed == [301]
    assert plan.jobs_created == 0 and db.query(AIJob).count() == 0

    report = enqueue_understanding_upgrade(db, project_id=1, photo_ids=selection)

    assert (report.jobs_created, report.skipped_active_jobs) == (2, 0)
    jobs = db.query(AIJob).filter(AIJob.job_type == "reanalyze").all()
    assert sorted(job.photo_id for job in jobs) == [102, 103]
    assert {job.status for job in jobs} == {"queued"}
    assert count_queued_upgrades(db, project_id=1) == 2

    again = enqueue_understanding_upgrade(db, project_id=1, photo_ids=[102, 103])
    assert (again.jobs_created, again.skipped_active_jobs) == (0, 2)  # idempotent while jobs are active


def test_upgrade_limit_defers_the_rest(db: Session) -> None:
    db.add(ProjectAISettings(project_id=1, provider="llama-server", endpoint_url="http://x", model_name="m", understanding_schema_version="3.0"))
    db.flush()

    report = enqueue_understanding_upgrade(db, project_id=1, photo_ids=[101, 102, 103, 104], limit=2)

    assert report.candidates == [101, 102] and report.deferred_over_limit == 2


# ── CLI ──────────────────────────────────────────────────────────────────────


def test_cli_status_and_backfill_print_json_reports(db: Session, capsys) -> None:
    import backfill_semantic_index as cli

    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "SessionLocal", lambda: _SessionContext(db))
        # Never touch a real embedding service from a test.
        patcher.setattr("app.services.semantic_index_tools.resolve_embedding_settings_strict", lambda _db, _project_id: dict(CFG))
        patcher.setattr("app.services.semantic_index_service.embed_texts", TokenEmbedder())
        assert cli.main(["status", "--project-id", "1"]) == 0
        assert cli.main(["backfill", "--project-id", "1", "--scope", "missing", "--batch-size", "4", "--max-photos", "5"]) == 0
        assert cli.main(["backfill", "--project-id", "1", "--dry-run"]) == 0

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    status = next(line for line in lines if line["command"] == "status")
    assert status["analyzed_photos"] == 6
    backfills = [line for line in lines if line["command"] == "backfill"]
    assert (backfills[0]["scanned"], backfills[0]["complete"], backfills[0]["indexed"]) == (5, False, 5)
    assert backfills[0]["elapsed_seconds"] >= 0.0  # incremental-update cost is measured, not estimated
    assert (backfills[1]["scanned"], backfills[1]["dry_run"]) == (1, True)
    hint = next(line for line in lines if line["command"] == "resume-hint")
    assert hint["next_args"] == "--after-photo-id 105"


def test_cli_upgrade_is_a_dry_run_without_yes(db: Session, capsys) -> None:
    import backfill_semantic_index as cli

    db.add(ProjectAISettings(project_id=1, provider="llama-server", endpoint_url="http://x", model_name="m", understanding_schema_version="3.0"))
    db.flush()
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "SessionLocal", lambda: _SessionContext(db))
        assert cli.main(["upgrade", "--project-id", "1", "--photo-ids", "101,102"]) == 0
        assert db.query(AIJob).count() == 0
        assert cli.main(["upgrade", "--project-id", "1", "--photo-ids", "101,102", "--yes"]) == 0

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    plans = [line for line in lines if line["command"] == "upgrade"]
    assert plans[0]["dry_run"] is True and plans[0]["candidates"] == [101, 102]
    assert plans[1]["jobs_created"] == 2
    assert db.query(AIJob).count() == 2


def test_cli_refuses_to_upgrade_without_explicit_project(db: Session, capsys) -> None:
    import backfill_semantic_index as cli

    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "SessionLocal", lambda: _SessionContext(db))
        with pytest.raises(SystemExit) as raised:
            cli.main(["upgrade", "--photo-ids", "1"])
    assert raised.value.code == 2  # argparse: --project-id is required
    assert "--project-id" in capsys.readouterr().err
    assert cli._parse_photo_ids(["1, 2", "3"], None) == [1, 2, 3]


class _SessionContext:
    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *exc_info) -> None:
        return None
