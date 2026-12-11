from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import os
from typing import Literal, Optional

from ..config import settings
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..models.ai import AIBackfillCampaign, AIBackfillCampaignItem, AIJob
from ..models.project_task import ProjectTask
from .project_task_service import (
    TASK_TYPE_FACE_REMATCH_UNKNOWN,
    TASK_TYPE_FACE_SCAN_PROJECT,
    TASK_TYPE_LIBRARY_REINDEX,
    TASK_TYPE_LIBRARY_SCAN,
    TASK_TYPE_PHOTO_QUARANTINE_ANALYSIS,
    TASK_TYPE_UNKNOWN_FACE_CLUSTERING,
)

ClaimedTaskKind = Literal["project_task", "ai_job"]


@dataclass(frozen=True)
class ClaimedTask:
    kind: ClaimedTaskKind
    item: ProjectTask | AIJob


@dataclass(frozen=True)
class _QueueCandidate:
    kind: ClaimedTaskKind
    id: int
    created_at: datetime
    task_type: Optional[str] = None  # project_task candidates only


class TaskClaimService:
    """Centralize worker queue ordering and row locking."""

    def __init__(
        self,
        db: Session,
        *,
        worker_id: Optional[str] = None,
        lease_seconds: Optional[int] = None,
    ) -> None:
        self._db = db
        self._worker_id = worker_id or f"worker-{os.getpid()}"
        # Reuse existing timeout settings to avoid introducing new config keys.
        base_timeout = max(int(settings.embedding_timeout_seconds or 60), 180)
        self._lease_seconds = int(lease_seconds or (base_timeout * 4))
        self.index_backpressure_paused = False

    def claim_next(self) -> ClaimedTask | None:
        candidates = sorted(
            [
                candidate
                for candidate in (
                    self._peek_next_project_task(),
                    self._peek_next_ai_job(),
                )
                if candidate is not None
            ],
            # Photo-quarantine analysis tasks run their own synchronous VLM
            # loop and are user-facing (e.g. a manual rescan from the
            # quarantine page). Give them priority over the generic ai_jobs
            # FIFO; otherwise a large backlogged ai_jobs queue starves the
            # task and the UI stays on waiting-for-worker for days.
            key=lambda candidate: (
                0
                if candidate.kind == "project_task"
                and candidate.task_type == TASK_TYPE_PHOTO_QUARANTINE_ANALYSIS
                else 1,
                candidate.created_at,
            ),
        )

        for candidate in candidates:
            if candidate.kind == "project_task":
                project_task = self._claim_project_task(candidate.id)
                if project_task is not None:
                    self._mark_project_task_claimed(project_task)
                    self._db.commit()
                    return ClaimedTask(kind="project_task", item=project_task)
                continue

            job = self._claim_ai_job(candidate.id)
            if job is not None:
                self._mark_ai_job_claimed(job)
                self._db.commit()
                return ClaimedTask(kind="ai_job", item=job)

        return None

    def recover_stuck_running_tasks(self) -> dict[str, int]:
        now = datetime.utcnow()
        recovered_project_tasks = 0
        recovered_ai_jobs = 0

        running_project_tasks = (
            self._db.query(ProjectTask)
            .filter(
                ProjectTask.status == "running",
            )
            .all()
        )
        for task in running_project_tasks:
            if not _lease_expired(task.lease_expires_at, now):
                continue
            recovery_action = _project_task_recovery_action(task)
            _clear_project_task_lease(task)
            task.retry_count = int(task.retry_count or 0) + 1
            task.last_error_code = "lease_expired"
            task.last_error_at = now
            task.updated_at = now
            progress = dict(task.progress_payload or {})
            progress["running"] = False
            progress["lease_expired"] = True
            progress["recovery_policy"] = recovery_action
            progress["message"] = (
                "Task lease expired while running"
                if recovery_action == "fail"
                else "Task lease expired; queued for retry"
                if recovery_action == "retry"
                else "Task lease expired; resume from checkpoint"
            )
            task.progress_payload = progress
            task.result_payload = None
            if recovery_action == "fail":
                task.status = "failed"
                task.error_message = "Task lease expired while running"
                task.finished_at = now
            elif recovery_action == "pause_for_review":
                task.status = "paused"
                task.error_message = None
                task.finished_at = None
            else:
                task.status = "queued"
                task.error_message = None
                task.finished_at = None
            recovered_project_tasks += 1

        running_ai_jobs = (
            self._db.query(AIJob)
            .filter(
                AIJob.status == "running",
            )
            .all()
        )
        for job in running_ai_jobs:
            if not _lease_expired(job.lease_expires_at, now):
                continue
            job.retry_count = int(job.retry_count or 0) + 1
            job.error_message = "Task lease expired while running"
            job.parse_error = "Task lease expired while running"
            job.finished_at = now
            job.updated_at = now
            job.locked_by = None
            job.locked_at = None
            job.heartbeat_at = None
            job.lease_expires_at = None
            job.last_error_code = "lease_expired"
            job.last_error_at = now
            if job.retry_count < int(settings.ai_max_retries):
                job.status = "queued"
            else:
                job.status = "failed"
            recovered_ai_jobs += 1

        if recovered_project_tasks or recovered_ai_jobs:
            self._db.commit()

        return {
            "project_tasks": recovered_project_tasks,
            "ai_jobs": recovered_ai_jobs,
        }

    def touch_project_task_lease(self, task: ProjectTask) -> None:
        now = datetime.utcnow()
        task.heartbeat_at = now
        task.lease_expires_at = now + timedelta(seconds=self._lease_seconds)
        task.updated_at = now
        self._db.flush()

    def touch_ai_job_lease(self, job: AIJob) -> None:
        now = datetime.utcnow()
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=self._lease_seconds)
        job.updated_at = now
        self._db.flush()

    def _mark_project_task_claimed(self, task: ProjectTask) -> None:
        now = datetime.utcnow()
        task.status = "running"
        if task.started_at is None:
            task.started_at = now
        task.updated_at = now
        task.locked_by = self._worker_id
        task.locked_at = now
        task.heartbeat_at = now
        task.lease_expires_at = now + timedelta(seconds=self._lease_seconds)
        task.last_error_code = None

    def _mark_ai_job_claimed(self, job: AIJob) -> None:
        now = datetime.utcnow()
        job.status = "running"
        job.claim_generation = int(job.claim_generation or 0) + 1
        if job.started_at is None:
            job.started_at = now
        job.updated_at = now
        job.locked_by = self._worker_id
        job.locked_at = now
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=self._lease_seconds)
        job.last_error_code = None
        if job.campaign_item_id is not None:
            item = self._db.get(AIBackfillCampaignItem, int(job.campaign_item_id))
            if item is not None and item.campaign_id == job.campaign_id:
                item.status = "running"
                item.updated_at = now

    def _peek_next_project_task(self) -> _QueueCandidate | None:
        # Prefer the oldest photo-quarantine task so claim_next can give it
        # priority over the ai_jobs FIFO; otherwise an older non-quarantine
        # queued task would shadow it indefinitely.
        row = (
            self._db.query(ProjectTask.id, ProjectTask.created_at, ProjectTask.task_type)
            .filter(
                ProjectTask.status == "queued",
                ProjectTask.task_type == TASK_TYPE_PHOTO_QUARANTINE_ANALYSIS,
            )
            .order_by(ProjectTask.created_at)
            .first()
        )
        if row is None:
            row = (
                self._db.query(ProjectTask.id, ProjectTask.created_at, ProjectTask.task_type)
                .filter(ProjectTask.status == "queued")
                .order_by(ProjectTask.created_at)
                .first()
            )
        if row is None:
            return None
        return _QueueCandidate(
            kind="project_task",
            id=row.id,
            created_at=row.created_at,
            task_type=row.task_type,
        )

    def _peek_next_ai_job(self) -> _QueueCandidate | None:
        # Alternate projects after preserving interactive priority. The window
        # minimum gives every project one turn before any project gets a second.
        oldest_per_project = func.min(AIJob.created_at).over(
            partition_by=AIJob.project_id
        )
        query = (
            self._db.query(
                AIJob.id,
                AIJob.created_at,
                AIJob.priority,
                oldest_per_project.label("oldest_per_project"),
            )
            .outerjoin(AIBackfillCampaign, AIJob.campaign_id == AIBackfillCampaign.id)
            .filter(
                AIJob.status == "queued",
                or_(
                    AIJob.campaign_id.is_(None),
                    AIBackfillCampaign.status.in_(["created", "running"]),
                ),
            )
        )
        if self.index_backpressure_paused:
            query = query.filter(AIJob.priority > 20)
        row = query.order_by(
            AIJob.priority,
            oldest_per_project,
            AIJob.created_at,
        ).first()
        if row is None:
            return None
        return _QueueCandidate(kind="ai_job", id=row.id, created_at=row.created_at)

    def _claim_project_task(self, task_id: int) -> ProjectTask | None:
        return (
            self._db.query(ProjectTask)
            .filter(ProjectTask.id == task_id, ProjectTask.status == "queued")
            .with_for_update(skip_locked=True)
            .first()
        )

    def _claim_ai_job(self, job_id: int) -> AIJob | None:
        return (
            self._db.query(AIJob)
            .filter(AIJob.id == job_id, AIJob.status == "queued")
            .with_for_update(skip_locked=True)
            .first()
        )


def _project_task_recovery_action(task: ProjectTask) -> str:
    if task.task_type in (TASK_TYPE_LIBRARY_SCAN, TASK_TYPE_LIBRARY_REINDEX):
        return "resume_from_checkpoint"
    if task.task_type in (TASK_TYPE_FACE_SCAN_PROJECT, TASK_TYPE_FACE_REMATCH_UNKNOWN):
        return "retry"
    if task.task_type == TASK_TYPE_UNKNOWN_FACE_CLUSTERING:
        return "fail"
    return "fail"


def _clear_project_task_lease(task: ProjectTask) -> None:
    task.locked_by = None
    task.locked_at = None
    task.heartbeat_at = None
    task.lease_expires_at = None


def _lease_expired(value: object, now: datetime) -> bool:
    if value is None:
        return False
    if isinstance(value, datetime):
        return value < now
    if isinstance(value, str):
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return True
        # Convert aware datetime to naive UTC for comparison consistency.
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(tz=None).replace(tzinfo=None)
        return parsed < now
    return True
