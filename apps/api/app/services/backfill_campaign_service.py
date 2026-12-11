"""Durable lifecycle for controlled Photo Understanding V3 re-analysis."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import settings
from ..models.ai import AIBackfillCampaign, AIBackfillCampaignItem, AIJob, PhotoAIAnalysis
from ..models.photo import Photo
from ..repositories.unit_of_work import UnitOfWork


class BackfillCampaignDisabledError(RuntimeError):
    pass


class BackfillCampaignNotFoundError(LookupError):
    pass


class BackfillCampaignService:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._uow = UnitOfWork(db)

    def create(
        self,
        project_id: int,
        *,
        name: str,
        scope: str,
        photo_ids: list[int] | None = None,
        config_snapshot: dict[str, Any] | None = None,
    ) -> AIBackfillCampaign:
        if not settings.backfill_campaign_enabled:
            raise BackfillCampaignDisabledError("Backfill campaigns are disabled")
        if scope == "selected" and not photo_ids:
            raise ValueError("A selected campaign requires at least one photo_id")

        photos = self._target_photos(project_id, scope=scope, photo_ids=photo_ids or [])
        campaign = AIBackfillCampaign(
            project_id=project_id,
            name=name.strip(),
            scope=scope,
            target_schema_version="3.0",
            status="running" if photos else "created",
            total_photos=len(photos),
            pipeline_version="3.1",
            config_snapshot=self._default_config_snapshot(config_snapshot),
            started_at=datetime.now(timezone.utc) if photos else None,
        )
        self._db.add(campaign)
        self._db.flush()

        for photo in photos:
            item = AIBackfillCampaignItem(
                campaign_id=campaign.id,
                project_id=project_id,
                photo_id=photo.id,
                status="queued",
            )
            self._db.add(item)
            self._db.flush()

            active = (
                self._db.query(AIJob)
                .filter(
                    AIJob.project_id == project_id,
                    AIJob.photo_id == photo.id,
                    AIJob.job_type == "reanalyze",
                    AIJob.status.in_(["queued", "running"]),
                )
                .first()
            )
            if active is not None:
                item.status = "running" if active.status == "running" else "queued"
                item.last_job_id = active.id
                continue
            job = AIJob(
                project_id=project_id,
                photo_id=photo.id,
                job_type="reanalyze",
                status="queued",
                retry_count=0,
                priority=20,
                campaign_id=campaign.id,
                campaign_item_id=item.id,
            )
            self._db.add(job)
            self._db.flush()
            item.last_job_id = job.id

        self._uow.commit()
        return campaign

    def get(self, project_id: int, campaign_id: int) -> AIBackfillCampaign:
        campaign = (
            self._db.query(AIBackfillCampaign)
            .filter(
                AIBackfillCampaign.id == campaign_id,
                AIBackfillCampaign.project_id == project_id,
            )
            .first()
        )
        if campaign is None:
            raise BackfillCampaignNotFoundError(f"Campaign {campaign_id} not found")
        return campaign

    def list(self, project_id: int, *, limit: int = 50, offset: int = 0) -> list[AIBackfillCampaign]:
        return (
            self._db.query(AIBackfillCampaign)
            .filter(AIBackfillCampaign.project_id == project_id)
            .order_by(AIBackfillCampaign.created_at.desc())
            .offset(max(0, offset))
            .limit(max(1, min(limit, 200)))
            .all()
        )

    def pause(self, project_id: int, campaign_id: int) -> AIBackfillCampaign:
        campaign = self._transition(project_id, campaign_id, "paused")
        campaign.paused_at = datetime.now(timezone.utc)
        self._uow.commit()
        return campaign

    def resume(self, project_id: int, campaign_id: int) -> AIBackfillCampaign:
        campaign = self._transition(project_id, campaign_id, "running")
        campaign.paused_at = None
        self._uow.commit()
        return campaign

    def drain(self, project_id: int, campaign_id: int) -> AIBackfillCampaign:
        campaign = self._transition(project_id, campaign_id, "draining")
        campaign.paused_at = datetime.now(timezone.utc)
        self._uow.commit()
        return campaign

    def cancel(self, project_id: int, campaign_id: int) -> AIBackfillCampaign:
        campaign = self.get(project_id, campaign_id)
        now = datetime.now(timezone.utc)
        queued_jobs = (
            self._db.query(AIJob)
            .filter(
                AIJob.campaign_id == campaign.id,
                AIJob.status == "queued",
            )
            .all()
        )
        for job in queued_jobs:
            job.status = "failed"
            job.error_message = "backfill_campaign_cancelled"
            job.last_error_code = "backfill_campaign_cancelled"
            job.last_error_at = now
            job.finished_at = now
            job.updated_at = now

        (
            self._db.query(AIBackfillCampaignItem)
            .filter(
                AIBackfillCampaignItem.campaign_id == campaign.id,
                AIBackfillCampaignItem.status == "queued",
            )
            .update({"status": "cancelled", "updated_at": now}, synchronize_session=False)
        )
        campaign.status = "cancelled"
        campaign.paused_at = now
        campaign.completed_at = now
        campaign.updated_at = now
        self._uow.commit()
        return campaign

    def retry_failed(self, project_id: int, campaign_id: int) -> AIBackfillCampaign:
        campaign = self.get(project_id, campaign_id)
        if campaign.status not in ("running", "paused", "completed_with_errors"):
            raise ValueError(f"Campaign status {campaign.status} cannot retry failed work")
        retried = (
            self._db.query(AIJob)
            .filter(
                AIJob.campaign_id == campaign.id,
                AIJob.status == "failed",
                AIJob.retry_count < int(settings.ai_max_retries),
            )
            .update(
                {
                    "status": "queued",
                    "error_message": None,
                    "parse_error": None,
                    "updated_at": datetime.now(timezone.utc),
                },
                synchronize_session=False,
            )
        )
        if retried:
            campaign.status = "running"
            campaign.completed_at = None
            self._db.query(AIBackfillCampaignItem).filter(
                AIBackfillCampaignItem.campaign_id == campaign.id,
                AIBackfillCampaignItem.status == "failed",
            ).update(
                {"status": "queued", "updated_at": datetime.now(timezone.utc)},
                synchronize_session=False,
            )
        campaign.updated_at = datetime.now(timezone.utc)
        self._uow.commit()
        return campaign

    def status(self, project_id: int, campaign_id: int) -> dict[str, Any]:
        campaign = self.get(project_id, campaign_id)
        item_counts: dict[str, int] = {}
        for status, count in (
            self._db.query(
                AIBackfillCampaignItem.status,
                func.count(AIBackfillCampaignItem.id),
            )
            .filter(AIBackfillCampaignItem.campaign_id == campaign.id)
            .group_by(AIBackfillCampaignItem.status)
            .all()
        ):
            item_counts[str(status)] = int(count)
        job_counts = {
            str(status): int(count)
            for status, count in self._db.query(AIJob.status, func.count(AIJob.id))
            .filter(AIJob.campaign_id == campaign.id)
            .group_by(AIJob.status)
            .all()
        }
        return {
            "campaign": campaign,
            "item_counts": item_counts,
            "job_counts": job_counts,
        }

    def _transition(self, project_id: int, campaign_id: int, status: str) -> AIBackfillCampaign:
        campaign = self.get(project_id, campaign_id)
        if campaign.status in ("completed", "cancelled"):
            raise ValueError(f"Campaign status {campaign.status} is final")
        campaign.status = status
        campaign.updated_at = datetime.now(timezone.utc)
        return campaign

    def mark_job_outcome(self, job: AIJob, outcome: str) -> None:
        """Mirror a terminal AI job outcome onto its campaign membership row."""
        if job.campaign_item_id is None:
            return
        item = self._db.get(AIBackfillCampaignItem, int(job.campaign_item_id))
        if item is None or item.campaign_id != job.campaign_id:
            return
        item.status = outcome
        item.updated_at = datetime.now(timezone.utc)
        self._db.flush()
        self._refresh_campaign_completion(int(job.campaign_id))

    def _refresh_campaign_completion(self, campaign_id: int) -> None:
        campaign = self._db.get(AIBackfillCampaign, campaign_id)
        if campaign is None or campaign.status in ("completed", "cancelled"):
            return
        status_counts = {
            str(status): int(count)
            for status, count in self._db.query(
                AIBackfillCampaignItem.status,
                func.count(AIBackfillCampaignItem.id),
            )
            .filter(AIBackfillCampaignItem.campaign_id == campaign_id)
            .group_by(AIBackfillCampaignItem.status)
            .all()
        }
        active_count = sum(
            status_counts.get(status, 0)
            for status in ("queued", "running", "analyzed")
        )
        if active_count:
            return
        campaign.status = (
            "completed_with_errors"
            if (status_counts.get("failed", 0) + status_counts.get("cancelled", 0)) > 0
            else "completed"
        )
        campaign.completed_at = datetime.now(timezone.utc)
        campaign.updated_at = campaign.completed_at

    def _target_photos(
        self,
        project_id: int,
        *,
        scope: str,
        photo_ids: list[int],
    ) -> list[Photo]:
        query = self._db.query(Photo).filter(
            Photo.project_id == project_id,
            Photo.deleted_at.is_(None),
            Photo.status != "quarantined",
        )
        if scope == "selected":
            query = query.filter(Photo.id.in_(photo_ids))
        elif scope == "legacy":
            query = query.outerjoin(
                PhotoAIAnalysis,
                (PhotoAIAnalysis.photo_id == Photo.id)
                & (PhotoAIAnalysis.project_id == project_id),
            ).filter(
                or_(
                    PhotoAIAnalysis.id.is_(None),
                    PhotoAIAnalysis.schema_version != "3.0",
                )
            )
        elif scope != "all":
            raise ValueError("scope must be one of all, legacy, or selected")
        return query.order_by(Photo.id).all()

    @staticmethod
    def _default_config_snapshot(config_snapshot: dict[str, Any] | None) -> dict[str, Any]:
        return {
            "pipeline_version": "3.1",
            "schema_version": "3.0",
            "prompt_variant": "standard",
            "input_profile": settings.ai_input_profile,
            "vision_concurrency": settings.ai_worker_concurrency,
            "async_semantic_index_enabled": settings.async_semantic_index_enabled,
            **(config_snapshot or {}),
        }
