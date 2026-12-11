"""Aggregated runtime status for the V3.1 processing pipeline."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import settings
from ..models.ai import AIJob
from ..models.photo import Photo
from ..models.semantic_index import PhotoSemanticEmbedding


class PipelineMonitoringService:
    def __init__(self, db: Session) -> None:
        self._db = db

    @staticmethod
    def _naive_utc_now() -> datetime:
        """Return UTC in the same representation as TIMESTAMP WITHOUT TIME ZONE."""
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def get_status(self, project_id: int) -> dict[str, Any]:
        now = self._naive_utc_now()
        analysis_counts = self._status_counts(
            project_id, job_types=("analyze", "reanalyze")
        )
        index_counts = self._status_counts(project_id, job_types=("semantic_index",))
        embedding_counts = {
            str(status): int(count)
            for status, count in self._db.query(
                PhotoSemanticEmbedding.status,
                func.count(PhotoSemanticEmbedding.id),
            )
            .filter(PhotoSemanticEmbedding.project_id == project_id)
            .group_by(PhotoSemanticEmbedding.status)
            .all()
        }
        total_photos = int(
            self._db.query(func.count(Photo.id))
            .filter(Photo.project_id == project_id, Photo.deleted_at.is_(None))
            .scalar()
            or 0
        )
        search_ready_photos = int(
            self._db.query(func.count(func.distinct(PhotoSemanticEmbedding.photo_id)))
            .filter(
                PhotoSemanticEmbedding.project_id == project_id,
                PhotoSemanticEmbedding.status == "ready",
            )
            .scalar()
            or 0
        )
        analysis_throughput = self._throughput(
            project_id,
            job_types=("analyze", "reanalyze"),
            statuses=("success",),
            window_hours=1,
            now=now,
        )
        index_throughput = self._throughput(
            project_id,
            job_types=("semantic_index",),
            statuses=("success",),
            window_hours=1,
            now=now,
        )
        remaining = max(0, total_photos - search_ready_photos)
        effective_throughput = index_throughput or analysis_throughput
        estimated_hours = (
            remaining / effective_throughput
            if effective_throughput and effective_throughput > 0
            else None
        )
        return {
            "project_id": int(project_id),
            "pipeline_version": "3.1",
            "analysis": analysis_counts,
            "indexing": {
                "jobs": index_counts,
                "embeddings": embedding_counts,
                "ready_photos": search_ready_photos,
            },
            "throughput": {
                "analysis_per_hour": analysis_throughput,
                "search_ready_per_hour": index_throughput,
            },
            "total_photos": total_photos,
            "remaining_photos": remaining,
            "estimated_hours_remaining": estimated_hours,
            "configuration": self.worker_configuration(),
        }

    def get_metrics(self, project_id: int, *, window_hours: int = 24) -> dict[str, Any]:
        cutoff = self._naive_utc_now() - timedelta(hours=window_hours)
        jobs = (
            self._db.query(AIJob)
            .filter(
                AIJob.project_id == project_id,
                AIJob.job_type.in_(["analyze", "reanalyze"]),
                AIJob.status.in_(["success", "failed"]),
                AIJob.finished_at >= cutoff,
            )
            .order_by(AIJob.finished_at.desc())
            .limit(5000)
            .all()
        )
        success = sum(job.status == "success" for job in jobs)
        failed = sum(job.status == "failed" for job in jobs)
        metric_rows = []
        request_rows = []
        prompt_tokens = []
        completion_tokens = []
        parse_attempt_rows = []
        for job in jobs:
            metrics = (job.model_params or {}).get("performance_metrics")
            if not isinstance(metrics, dict):
                continue
            metric_rows.append(metrics)
            inference = metrics.get("inference")
            if isinstance(inference, dict):
                if inference.get("request_ms") is not None:
                    request_rows.append(float(inference["request_ms"]))
                if inference.get("prompt_tokens") is not None:
                    prompt_tokens.append(int(inference["prompt_tokens"]))
                if inference.get("completion_tokens") is not None:
                    completion_tokens.append(int(inference["completion_tokens"]))
            if metrics.get("parse_attempts") is not None:
                parse_attempt_rows.append(int(metrics["parse_attempts"]))
        total_ms = [
            float(metrics.get("processing_total_ms"))
            for metrics in metric_rows
            if metrics.get("processing_total_ms") is not None
        ]
        return {
            "project_id": int(project_id),
            "window_hours": int(window_hours),
            "job_count": len(jobs),
            "success_count": success,
            "failed_count": failed,
            "metrics_row_count": len(metric_rows),
            "success_rate": success / len(jobs) if jobs else None,
            "processing_total_ms": self._percentiles(total_ms),
            "vlm_request_ms": self._percentiles(request_rows),
            "parse_attempts": self._percentiles(parse_attempt_rows),
            "prompt_tokens": {
                "avg": sum(prompt_tokens) / len(prompt_tokens) if prompt_tokens else None,
                "max": max(prompt_tokens) if prompt_tokens else None,
            },
            "completion_tokens": {
                "avg": sum(completion_tokens) / len(completion_tokens)
                if completion_tokens
                else None,
                "max": max(completion_tokens) if completion_tokens else None,
            },
        }

    def worker_configuration(self) -> dict[str, Any]:
        return {
            "pipeline_v31_enabled": settings.pipeline_v31_enabled,
            "vision_concurrency": settings.ai_worker_concurrency,
            "maintenance_scheduler_v2_enabled": settings.maintenance_scheduler_v2_enabled,
            "async_semantic_index_enabled": settings.async_semantic_index_enabled,
            "backfill_campaign_enabled": settings.backfill_campaign_enabled,
            "revision_fencing_enabled": settings.revision_fencing_enabled,
            "ai_input_profile": settings.ai_input_profile,
            "index_queue_high_watermark": settings.index_queue_high_watermark,
            "index_queue_low_watermark": settings.index_queue_low_watermark,
            "heartbeat_interval_seconds": settings.job_heartbeat_interval_seconds,
        }

    def _status_counts(
        self,
        project_id: int,
        *,
        job_types: tuple[str, ...],
    ) -> dict[str, int]:
        return {
            str(status): int(count)
            for status, count in self._db.query(AIJob.status, func.count(AIJob.id))
            .filter(
                AIJob.project_id == project_id,
                AIJob.job_type.in_(job_types),
            )
            .group_by(AIJob.status)
            .all()
        }

    def _throughput(
        self,
        project_id: int,
        *,
        job_types: tuple[str, ...],
        statuses: tuple[str, ...],
        window_hours: int,
        now: datetime,
    ) -> float | None:
        cutoff = now - timedelta(hours=window_hours)
        finished = (
            self._db.query(AIJob.finished_at)
            .filter(
                AIJob.project_id == project_id,
                AIJob.job_type.in_(job_types),
                AIJob.status.in_(statuses),
                AIJob.finished_at >= cutoff,
            )
            .order_by(AIJob.finished_at)
            .all()
        )
        timestamps = [row[0] for row in finished if row[0] is not None]
        if len(timestamps) < 2:
            return None
        active_hours = (timestamps[-1] - timestamps[0]).total_seconds() / 3600
        if active_hours <= 0:
            return None
        return len(timestamps) / active_hours

    @staticmethod
    def _percentiles(values: list[float]) -> dict[str, float | None]:
        if not values:
            return {"p50": None, "p95": None, "p99": None, "avg": None}
        ordered = sorted(values)

        def percentile(percent: float) -> float:
            position = (len(ordered) - 1) * percent / 100
            lower = int(position)
            upper = min(lower + 1, len(ordered) - 1)
            weight = position - lower
            return ordered[lower] * (1 - weight) + ordered[upper] * weight

        return {
            "p50": percentile(50),
            "p95": percentile(95),
            "p99": percentile(99),
            "avg": sum(values) / len(values),
        }
