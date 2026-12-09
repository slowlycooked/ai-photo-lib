from __future__ import annotations

"""Operator tools for the semantic index migration (Phase 9).

Three explicit stages, none of which runs by itself:

* Stage A — ``run_backfill``: build facet documents + vectors for photos that
  already have an analysis (legacy tag columns or a V3 payload). No vision
  model is called.
* Stage B — new photos are analyzed with the V3 prompt once a project's
  understanding switch is on (see the semantic-index settings route).
* Stage C — ``enqueue_understanding_upgrade``: queue re-analysis jobs for an
  *explicit* list of photos. It refuses to run for a project that is not on
  the V3 contract, so nothing here can trigger a full-library re-scan.

Every stage is resumable through a photo-id cursor and commits per batch.
"""

import logging
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session, aliased

from ..models.ai import AIJob, PhotoAIAnalysis
from ..models.photo import Photo
from ..models.semantic_index import (
    PhotoObjectPersonBinding,
    PhotoSemanticDocument,
    PhotoSemanticEmbedding,
)
from ..photo_understanding.constants import (
    DOCUMENT_VERSION,
    EMBEDDING_STATUS_FAILED,
    EMBEDDING_STATUS_STALE,
)
from ..photo_understanding.pipeline import resolve_understanding_mode
from ..repositories.aijob_repository import AIJobRepository
from ..services.project_embedding_settings_service import resolve_embedding_settings_strict
from .semantic_index_service import IndexingResult, SemanticIndexService

logger = logging.getLogger(__name__)

BACKFILL_SCOPES = ("missing", "changed", "failed", "all")
DEFAULT_BATCH_SIZE = 50
MAX_BATCH_SIZE = 500
DEFAULT_UPGRADE_LIMIT = 100
MAX_UPGRADE_LIMIT = 1000
UPGRADE_JOB_TYPE = "reanalyze"


class UnderstandingUpgradeRefusedError(RuntimeError):
    """Stage C was requested for a project that is not on the V3 contract."""


@dataclass
class BackfillReport:
    project_id: int
    scope: str
    dry_run: bool
    after_photo_id: int = 0
    batches: int = 0
    scanned: int = 0
    indexed: int = 0
    skipped_stale: int = 0
    documents_created: int = 0
    documents_updated: int = 0
    documents_unchanged: int = 0
    documents_removed: int = 0
    embeddings_created: int = 0
    embeddings_updated: int = 0
    embeddings_reused: int = 0
    embeddings_unchanged: int = 0
    embeddings_failed: int = 0
    failed_facets: List[str] = field(default_factory=list)
    embedding_error: Optional[str] = None
    stopped_on_error: bool = False
    next_after_photo_id: int = 0
    complete: bool = False
    #: Wall-clock time of the whole run (incremental-update cost, measured).
    elapsed_seconds: float = 0.0

    def absorb(self, result: IndexingResult) -> None:
        for name in (
            "documents_created",
            "documents_updated",
            "documents_unchanged",
            "documents_removed",
            "embeddings_created",
            "embeddings_updated",
            "embeddings_reused",
            "embeddings_unchanged",
            "embeddings_failed",
        ):
            setattr(self, name, getattr(self, name) + getattr(result, name))
        self.failed_facets.extend(result.failed_facets)
        if result.embedding_error and not self.embedding_error:
            self.embedding_error = result.embedding_error

    def summary(self) -> Dict[str, Any]:
        data = asdict(self)
        data["failed_facets"] = sorted(set(self.failed_facets))
        return data


@dataclass
class UpgradeReport:
    project_id: int
    dry_run: bool
    requested: int = 0
    candidates: List[int] = field(default_factory=list)
    already_v3: List[int] = field(default_factory=list)
    not_analyzed: List[int] = field(default_factory=list)
    not_in_project: List[int] = field(default_factory=list)
    deferred_over_limit: int = 0
    jobs_created: int = 0
    skipped_active_jobs: int = 0
    job_type: str = UPGRADE_JOB_TYPE

    def summary(self) -> Dict[str, Any]:
        return asdict(self)


# ── Stage A ──────────────────────────────────────────────────────────────────


def _analyzed_photo_query(db: Session, *, project_id: int, after_photo_id: int):
    return (
        db.query(PhotoAIAnalysis.photo_id, PhotoAIAnalysis.id)
        .join(
            Photo,
            (Photo.id == PhotoAIAnalysis.photo_id)
            & (Photo.project_id == PhotoAIAnalysis.project_id),
        )
        .filter(
            PhotoAIAnalysis.project_id == project_id,
            Photo.deleted_at.is_(None),
            PhotoAIAnalysis.photo_id > int(after_photo_id),
        )
        .order_by(PhotoAIAnalysis.photo_id.asc())
    )


def select_backfill_photo_ids(
    db: Session,
    *,
    project_id: int,
    scope: str = "missing",
    after_photo_id: int = 0,
    limit: int = DEFAULT_BATCH_SIZE,
) -> List[int]:
    """Photo ids of a project that need (re)indexing, ordered for a cursor."""
    if scope not in BACKFILL_SCOPES:
        raise ValueError(f"scope must be one of {', '.join(BACKFILL_SCOPES)}")
    query = _analyzed_photo_query(db, project_id=project_id, after_photo_id=after_photo_id)
    document = aliased(PhotoSemanticDocument)
    embedding = aliased(PhotoSemanticEmbedding)
    same_photo = and_(
        document.project_id == PhotoAIAnalysis.project_id,
        document.photo_id == PhotoAIAnalysis.photo_id,
    )
    if scope == "missing":
        query = query.filter(
            ~exists().where(
                same_photo,
                document.document_version == DOCUMENT_VERSION,
            )
        )
    elif scope == "changed":
        query = query.filter(
            exists().where(same_photo, document.source_revision != PhotoAIAnalysis.analysis_revision)
        )
    elif scope == "failed":
        query = query.filter(
            exists().where(
                embedding.project_id == PhotoAIAnalysis.project_id,
                embedding.photo_id == PhotoAIAnalysis.photo_id,
                embedding.status.in_((EMBEDDING_STATUS_FAILED, EMBEDDING_STATUS_STALE)),
            )
        )
    return [int(photo_id) for (photo_id, _analysis_id) in query.limit(max(1, int(limit))).all()]


def backfill_batch(
    db: Session,
    *,
    project_id: int,
    scope: str = "missing",
    after_photo_id: int = 0,
    batch_size: int = DEFAULT_BATCH_SIZE,
    embed_cfg: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    embed_fn: Optional[Any] = None,
) -> BackfillReport:
    """Index one batch of photos. The caller owns the transaction."""
    batch_size = max(1, min(int(batch_size), MAX_BATCH_SIZE))
    report = BackfillReport(project_id=int(project_id), scope=scope, dry_run=dry_run, after_photo_id=int(after_photo_id))
    photo_ids = select_backfill_photo_ids(
        db, project_id=project_id, scope=scope, after_photo_id=after_photo_id, limit=batch_size
    )
    if not photo_ids:
        report.next_after_photo_id = int(after_photo_id)
        report.complete = True
        return report

    pairs = (
        db.query(PhotoAIAnalysis, Photo)
        .join(
            Photo,
            (Photo.id == PhotoAIAnalysis.photo_id)
            & (Photo.project_id == PhotoAIAnalysis.project_id),
        )
        .filter(PhotoAIAnalysis.project_id == project_id, PhotoAIAnalysis.photo_id.in_(photo_ids))
        .order_by(PhotoAIAnalysis.photo_id.asc())
        .all()
    )
    report.batches = 1
    report.scanned = len(pairs)
    report.next_after_photo_id = max(photo_ids)
    report.complete = len(photo_ids) < batch_size
    if dry_run or not pairs:
        return report

    config = embed_cfg
    if config is None:
        config = resolve_embedding_settings_strict(db, int(project_id))
    service = SemanticIndexService(db, embed_fn=embed_fn)
    result = service.index_batch(project_id=int(project_id), pairs=pairs, embed_cfg=config)
    report.absorb(result)
    report.skipped_stale = result.skipped_stale
    report.indexed = len(pairs) - result.skipped_stale
    produced = result.embeddings_created + result.embeddings_updated + result.embeddings_reused
    if result.embedding_error and result.embeddings_failed and not produced:
        # The embedding service is unavailable: stop instead of marking the
        # whole library as failed. The cursor makes this safe to resume.
        report.stopped_on_error = True
        report.complete = False
    return report


def run_backfill(
    db: Session,
    *,
    project_id: int,
    scope: str = "missing",
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_photos: Optional[int] = None,
    after_photo_id: int = 0,
    dry_run: bool = False,
    embed_cfg: Optional[Dict[str, Any]] = None,
    commit: Optional[Callable[[], None]] = None,
    sleep_seconds: float = 0.0,
    should_stop: Optional[Callable[[], bool]] = None,
    embed_fn: Optional[Any] = None,
) -> BackfillReport:
    """Loop batches until the scope is exhausted. Resumable, never re-analyzes."""
    started = time.monotonic()
    total = BackfillReport(project_id=int(project_id), scope=scope, dry_run=dry_run, after_photo_id=int(after_photo_id))
    cursor = int(after_photo_id)
    config = embed_cfg
    if config is None and not dry_run:
        config = resolve_embedding_settings_strict(db, int(project_id))
    while True:
        budget = None
        if max_photos is not None:
            budget = max(1, int(max_photos) - total.scanned)
        batch = backfill_batch(
            db,
            project_id=int(project_id),
            scope=scope,
            after_photo_id=cursor,
            batch_size=min(int(batch_size), budget) if budget is not None else int(batch_size),
            embed_cfg=config,
            dry_run=dry_run,
            embed_fn=embed_fn,
        )
        batch.after_photo_id = cursor
        total.batches += batch.batches
        total.scanned += batch.scanned
        total.indexed += batch.indexed
        total.skipped_stale += batch.skipped_stale
        for name in (
            "documents_created",
            "documents_updated",
            "documents_unchanged",
            "documents_removed",
            "embeddings_created",
            "embeddings_updated",
            "embeddings_reused",
            "embeddings_unchanged",
            "embeddings_failed",
        ):
            setattr(total, name, getattr(total, name) + getattr(batch, name))
        total.failed_facets.extend(batch.failed_facets)
        if batch.embedding_error and not total.embedding_error:
            total.embedding_error = batch.embedding_error
        cursor = batch.next_after_photo_id
        total.next_after_photo_id = cursor
        if commit is not None and not dry_run and batch.scanned:
            # One commit per batch that did work; an empty batch is the end.
            commit()
        if batch.stopped_on_error:
            total.stopped_on_error = True
            break
        if batch.complete:
            total.complete = True
            break
        if not batch.scanned:
            total.complete = True
            break
        if max_photos is not None and total.scanned >= int(max_photos):
            break
        if should_stop is not None and should_stop():
            break
        if sleep_seconds > 0:
            time.sleep(float(sleep_seconds))
    total.elapsed_seconds = round(time.monotonic() - started, 3)
    return total


def mark_stale_analyses(db: Session, *, project_id: int, limit: int = 500) -> int:
    """Flag analyses whose source file changed and retire their vectors."""
    return SemanticIndexService(db).mark_stale_for_changed_sources(project_id=int(project_id), limit=limit)


def prune_orphan_documents(db: Session, *, project_id: int, limit: int = 1000) -> int:
    """Drop documents whose analysis no longer exists."""
    return SemanticIndexService(db).prune_orphan_documents(project_id=int(project_id), limit=limit)


# ── Stage C ──────────────────────────────────────────────────────────────────


def enqueue_understanding_upgrade(
    db: Session,
    *,
    project_id: int,
    photo_ids: Sequence[int],
    limit: int = DEFAULT_UPGRADE_LIMIT,
    dry_run: bool = False,
) -> UpgradeReport:
    """Queue re-analysis for explicitly listed photos (never a whole library).

    The project must already use the V3 contract for new analyses, otherwise
    the jobs would just reproduce legacy tag output.
    """
    limit = max(1, min(int(limit), MAX_UPGRADE_LIMIT))
    requested = list(dict.fromkeys(int(value) for value in photo_ids))
    report = UpgradeReport(project_id=int(project_id), dry_run=bool(dry_run), requested=len(requested))
    if not requested:
        raise ValueError("photo_ids is required: the upgrade never selects photos on its own.")
    mode = resolve_understanding_mode(db, int(project_id))
    if not mode.is_v3:
        raise UnderstandingUpgradeRefusedError(
            f"project_id={project_id} analyzes new photos with the legacy prompt "
            f"(understanding_schema_version='{mode.schema_version}'). Switch the project to the V3 "
            "contract first; refusing to queue re-analysis that would reproduce legacy output."
        )

    in_project = {
        int(photo_id)
        for (photo_id,) in db.query(Photo.id)
        .filter(Photo.project_id == project_id, Photo.id.in_(requested), Photo.deleted_at.is_(None))
        .all()
    }
    report.not_in_project = [value for value in requested if value not in in_project]
    analyses = {
        int(row.photo_id): row
        for row in db.query(PhotoAIAnalysis).filter(
            PhotoAIAnalysis.project_id == project_id, PhotoAIAnalysis.photo_id.in_(requested)
        )
    }
    for photo_id in requested:
        if photo_id not in in_project:
            continue
        analysis = analyses.get(photo_id)
        if analysis is None:
            report.not_analyzed.append(photo_id)
        elif str(getattr(analysis, "schema_version", "") or "") == mode.schema_version:
            report.already_v3.append(photo_id)
        elif len(report.candidates) < limit:
            report.candidates.append(photo_id)
        else:
            report.deferred_over_limit += 1

    if dry_run or not report.candidates:
        return report
    created, skipped = AIJobRepository(db).enqueue_bulk_unique(
        int(project_id), report.candidates, job_type=UPGRADE_JOB_TYPE
    )
    report.jobs_created = len(created)
    report.skipped_active_jobs = len(skipped)
    return report


def count_queued_upgrades(db: Session, *, project_id: int) -> int:
    return int(
        db.query(AIJob)
        .filter(
            AIJob.project_id == project_id,
            AIJob.job_type == UPGRADE_JOB_TYPE,
            AIJob.status.in_(("queued", "running")),
        )
        .count()
        or 0
    )


# ── Consistency invariants (release gates that must stay at zero) ────────────


def index_consistency_report(db: Session, *, project_id: int) -> Dict[str, Any]:
    """Count index invariants that must be zero (design section 11).

    Duplicated documents/vectors, ready vectors without a vector or of a stale
    analysis, automatic bindings marked verified, and V3 analyses whose
    unknown people count was written as 0 or whose payload carries identity.
    """
    from ..photo_understanding.constants import (
        BINDING_CREATED_BY_AUTO,
        BINDING_CREATED_BY_USER,
        BINDING_STATUS_STALE,
        BINDING_STATUS_VERIFIED,
        EMBEDDING_STATUS_READY,
    )
    from ..photo_understanding.contract import _IDENTITY_KEYS, PHOTO_UNDERSTANDING_SCHEMA_VERSION

    v3 = str(PHOTO_UNDERSTANDING_SCHEMA_VERSION)

    def _duplicates(model, *columns) -> int:
        query = (
            db.query(*columns, func.count(model.id))
            .filter(model.project_id == int(project_id))
            .group_by(*columns)
            .having(func.count(model.id) > 1)
        )
        return int(query.count() or 0)

    ready = PhotoSemanticEmbedding.status == EMBEDDING_STATUS_READY
    stale_join = exists().where(
        PhotoAIAnalysis.project_id == PhotoSemanticEmbedding.project_id,
        PhotoAIAnalysis.photo_id == PhotoSemanticEmbedding.photo_id,
        PhotoAIAnalysis.analysis_status == "stale",
    )
    unknown_as_zero = 0
    identity_keys = 0
    v3_rows = db.query(PhotoAIAnalysis).filter(
        PhotoAIAnalysis.project_id == int(project_id),
        PhotoAIAnalysis.schema_version == v3,
        PhotoAIAnalysis.semantic_payload.isnot(None),
    )
    for analysis in v3_rows:
        payload = analysis.semantic_payload or {}
        people = payload.get("people") or {}
        if people.get("count_status") != "observed" and analysis.people_count == 0:
            unknown_as_zero += 1
        for item in payload.get("objects") or []:
            if isinstance(item, dict) and _IDENTITY_KEYS.intersection(item):
                identity_keys += 1

    return {
        "project_id": int(project_id),
        "duplicate_documents": _duplicates(
            PhotoSemanticDocument, PhotoSemanticDocument.photo_id, PhotoSemanticDocument.facet, PhotoSemanticDocument.document_key
        ),
        "duplicate_embeddings": _duplicates(
            PhotoSemanticEmbedding, PhotoSemanticEmbedding.document_id,
            PhotoSemanticEmbedding.embedding_model, PhotoSemanticEmbedding.embedding_version,
        ),
        "ready_embeddings_without_vector": int(
            db.query(PhotoSemanticEmbedding)
            .filter(PhotoSemanticEmbedding.project_id == int(project_id), ready, PhotoSemanticEmbedding.embedding.is_(None))
            .count()
            or 0
        ),
        "ready_embeddings_of_stale_analysis": int(
            db.query(PhotoSemanticEmbedding)
            .filter(PhotoSemanticEmbedding.project_id == int(project_id), ready, stale_join)
            .count()
            or 0
        ),
        "ready_embeddings_wrong_dimension": int(
            db.query(PhotoSemanticEmbedding)
            .filter(
                PhotoSemanticEmbedding.project_id == int(project_id),
                ready,
                PhotoSemanticEmbedding.embedding_dimension != 1024,
            )
            .count()
            or 0
        ),
        "auto_bindings_marked_verified": int(
            db.query(PhotoObjectPersonBinding)
            .filter(
                PhotoObjectPersonBinding.project_id == int(project_id),
                PhotoObjectPersonBinding.created_by == BINDING_CREATED_BY_AUTO,
                PhotoObjectPersonBinding.binding_status == BINDING_STATUS_VERIFIED,
            )
            .count()
            or 0
        ),
        "user_bindings_invalid_status": int(
            db.query(PhotoObjectPersonBinding)
            .filter(
                PhotoObjectPersonBinding.project_id == int(project_id),
                PhotoObjectPersonBinding.created_by == BINDING_CREATED_BY_USER,
                PhotoObjectPersonBinding.binding_status.notin_((BINDING_STATUS_VERIFIED, BINDING_STATUS_STALE)),
            )
            .count()
            or 0
        ),
        "v3_unknown_count_written_as_zero": unknown_as_zero,
        "v3_payload_identity_keys": identity_keys,
    }


def consistency_all_zero(report: Dict[str, Any]) -> bool:
    return all(int(value) == 0 for key, value in report.items() if key != "project_id")


def index_size_report(db: Session, *, project_id: int) -> Dict[str, Any]:
    """Measured index size of a project (raw data, no index/WAL overhead).

    Vector bytes are ``rows × dimension × 4`` (pgvector float4); the HNSW
    indexes, row overhead and WAL are not included. Incremental-update cost is
    reported separately by every backfill run (documents/embeddings changed,
    reused and elapsed time).
    """
    document_row = (
        db.query(func.count(PhotoSemanticDocument.id), func.sum(func.length(PhotoSemanticDocument.content)))
        .filter(PhotoSemanticDocument.project_id == int(project_id))
        .one()
    )
    embedding_rows = (
        db.query(
            PhotoSemanticEmbedding.status,
            PhotoSemanticEmbedding.embedding_dimension,
            func.count(PhotoSemanticEmbedding.id),
            PhotoSemanticEmbedding.embedding.isnot(None),
        )
        .filter(PhotoSemanticEmbedding.project_id == int(project_id))
        .group_by(
            PhotoSemanticEmbedding.status,
            PhotoSemanticEmbedding.embedding_dimension,
            PhotoSemanticEmbedding.embedding.isnot(None),
        )
        .all()
    )
    groups: List[Dict[str, Any]] = []
    vector_bytes = 0
    for status, dimension, count, has_vector in embedding_rows:
        size = int(count) * int(dimension or 0) * 4 if has_vector else 0
        vector_bytes += size
        groups.append(
            {
                "status": str(status),
                "dimension": int(dimension or 0),
                "has_vector": bool(has_vector),
                "rows": int(count),
                "vector_bytes": size,
            }
        )
    return {
        "project_id": int(project_id),
        "document_rows": int(document_row[0] or 0),
        "document_text_chars": int(document_row[1] or 0),
        "embedding_groups": groups,
        "vector_bytes": vector_bytes,
        "vector_mib": round(vector_bytes / (1024 * 1024), 3),
        "note": "raw data only; HNSW indexes, row overhead, JSONB and WAL are not included",
    }


__all__ = [
    "BACKFILL_SCOPES",
    "BackfillReport",
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_UPGRADE_LIMIT",
    "MAX_BATCH_SIZE",
    "MAX_UPGRADE_LIMIT",
    "UnderstandingUpgradeRefusedError",
    "UpgradeReport",
    "UPGRADE_JOB_TYPE",
    "backfill_batch",
    "count_queued_upgrades",
    "consistency_all_zero",
    "enqueue_understanding_upgrade",
    "index_consistency_report",
    "index_size_report",
    "mark_stale_analyses",
    "prune_orphan_documents",
    "run_backfill",
    "select_backfill_photo_ids",
]
