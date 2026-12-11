"""Turn semantic-index consistency findings into safe derived-index jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.orm import Session

from ..models.ai import AIJob, PhotoAIAnalysis
from ..models.photo import Photo
from ..repositories.aijob_repository import AIJobRepository
from ..repositories.unit_of_work import UnitOfWork
from ..services.semantic_index_service import SemanticIndexService
from ..services.semantic_index_tools import (
    consistency_all_zero,
    index_consistency_report,
    select_backfill_photo_ids,
)

ReconcileScope = Literal["missing", "changed", "failed"]
RECONCILE_SCOPES = ("missing", "changed", "failed")


@dataclass
class SemanticIndexReconcileResult:
    project_id: int
    scope: str
    dry_run: bool
    selected_photo_ids: list[int]
    jobs_created: int = 0
    reused_active: int = 0
    superseded_stale: int = 0
    skipped_stale: int = 0
    consistency: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "scope": self.scope,
            "dry_run": self.dry_run,
            "selected_photo_ids": self.selected_photo_ids,
            "jobs_created": self.jobs_created,
            "reused_active": self.reused_active,
            "superseded_stale": self.superseded_stale,
            "skipped_stale": self.skipped_stale,
            "consistency": self.consistency,
        }


class SemanticIndexReconcileService:
    """Queue only derivable index work; never call the vision model."""

    def __init__(self, db: Session) -> None:
        self._db = db
        self._uow = UnitOfWork(db)

    def status(
        self,
        project_id: int,
        *,
        include_consistency: bool = False,
    ) -> dict[str, Any]:
        pending = {
            scope: select_backfill_photo_ids(
                self._db,
                project_id=project_id,
                scope=scope,
                limit=1000,
            )
            for scope in RECONCILE_SCOPES
        }
        consistency: dict[str, Any] = {}
        if include_consistency:
            consistency = index_consistency_report(self._db, project_id=project_id)
            consistency["all_zero"] = consistency_all_zero(consistency)
        return {
            "project_id": int(project_id),
            "semantic_index": SemanticIndexService(self._db).get_status(project_id),
            "pending": pending,
            "pending_photo_ids": sorted({photo_id for values in pending.values() for photo_id in values}),
            "active_semantic_index_jobs": int(
                self._db.query(AIJob)
                .filter(
                    AIJob.project_id == project_id,
                    AIJob.job_type == "semantic_index",
                    AIJob.status.in_(["queued", "running"]),
                )
                .count()
                or 0
            ),
            "consistency": consistency,
        }

    def reconcile(
        self,
        project_id: int,
        *,
        scope: ReconcileScope,
        limit: int = 100,
        dry_run: bool = False,
    ) -> SemanticIndexReconcileResult:
        if scope not in RECONCILE_SCOPES:
            raise ValueError(f"scope must be one of {', '.join(RECONCILE_SCOPES)}")
        selected_photo_ids = select_backfill_photo_ids(
            self._db,
            project_id=project_id,
            scope=scope,
            limit=max(1, min(int(limit), 1000)),
        )
        result = SemanticIndexReconcileResult(
            project_id=int(project_id),
            scope=scope,
            dry_run=bool(dry_run),
            selected_photo_ids=selected_photo_ids,
            consistency=index_consistency_report(self._db, project_id=project_id),
        )
        if dry_run or not selected_photo_ids:
            return result

        repository = AIJobRepository(self._db)
        pairs = (
            self._db.query(PhotoAIAnalysis, Photo)
            .join(
                Photo,
                (Photo.id == PhotoAIAnalysis.photo_id)
                & (Photo.project_id == PhotoAIAnalysis.project_id),
            )
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.photo_id.in_(selected_photo_ids),
            )
            .all()
        )
        by_photo_id = {analysis.photo_id: (analysis, photo) for analysis, photo in pairs}

        for photo_id in selected_photo_ids:
            pair = by_photo_id.get(photo_id)
            if pair is None:
                continue
            analysis, photo = pair
            if is_source_stale(analysis, photo):
                result.skipped_stale += 1
                continue

            active_jobs = (
                self._db.query(AIJob)
                .filter(
                    AIJob.project_id == project_id,
                    AIJob.photo_id == photo_id,
                    AIJob.job_type == "semantic_index",
                    AIJob.status.in_(["queued", "running"]),
                )
                .all()
            )
            current_revision = int(analysis.analysis_revision or 0)
            if any(
                int((job.model_params or {}).get("analysis_revision") or 0) == current_revision
                for job in active_jobs
            ):
                result.reused_active += 1
                continue

            job = repository.enqueue_semantic_index(project_id, photo_id, analysis=analysis)
            result.jobs_created += 1
            if active_jobs:
                result.superseded_stale += 1
            assert job is not None

        self._uow.commit()
        return result


def is_source_stale(analysis: PhotoAIAnalysis, photo: Photo) -> bool:
    if getattr(analysis, "analysis_status", "") == "stale":
        return True
    source_hash = getattr(photo, "file_hash", None)
    return bool(source_hash and analysis.source_file_hash and analysis.source_file_hash != source_hash)
