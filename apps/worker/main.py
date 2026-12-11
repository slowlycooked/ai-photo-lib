#!/usr/bin/env python3
"""
AI Worker — processes queued ai_jobs, calls llama-server / OpenAI-compatible VLM,
writes results to photo_ai_analysis.

Usage:
    python main.py

Environment variables (see .env.example):
    DATABASE_URL, OPENAI_BASE_URL, OPENAI_MODEL,
    AI_MAX_RETRIES, THUMBNAIL_PATH
"""
from __future__ import annotations

import logging
import os
import socket
import signal
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from sqlalchemy import func
from pathlib import Path
from typing import Optional, Set

# ---------------------------------------------------------------------------
# Make `app` package importable by adding the project root to sys.path.
# The worker shares models/services with the API.
# ---------------------------------------------------------------------------
_WORKER_DIR = Path(__file__).resolve().parent
_API_DIR = _WORKER_DIR.parent / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.logging_config import (
    photo_id_ctx,
    project_id_ctx,
    setup_logging,
    task_id_ctx,
)
from app.models.ai import AIJob  # noqa: F401 — registers 'ai_jobs' table in metadata
from app.models.folder import ProjectFolder  # noqa: F401 — registers 'project_folders' table in metadata
from app.models.project_task import ProjectTask  # noqa: F401 — registers 'project_tasks' table in metadata
from app.models.project import Project  # noqa: F401 — registers 'projects' table in metadata
from app.schemas.debug_config import build_default_debug_config
from app.services.aijob_app_service import AIJobAppService
from app.services.project_task_app_service import ProjectTaskAppService
from app.services.embedding_client import close_all as close_all_embedding_clients
from app.services.face_auto_rematch_scheduler import FaceAutoRematchScheduler
from app.services.library_scan_scheduler import LibraryScanScheduler
from app.services.job_heartbeat_service import JobHeartbeat
from app.services.photo_quarantine_scheduler import PhotoQuarantineScheduler
from app.services.preview_cache_cleanup import PreviewCacheCleanup
from app.services.runtime_settings_service import (
    RuntimeSettingsService,
    RuntimeSettingsStorageUnavailableError,
)
from app.services.task_claim_service import TaskClaimService

# ---------------------------------------------------------------------------
setup_logging(build_default_debug_config())
logger = logging.getLogger("worker")

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    hide_parameters=True,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

_shutdown = False

# Debug config refresh: only reload every 60 seconds to avoid per-cycle DB hits.
_DEBUG_CONFIG_REFRESH_INTERVAL = 60
_last_debug_config_refresh: float = 0.0
_last_debug_matrix: Optional[dict] = None
_RECOVERY_SCAN_INTERVAL = 30
_last_recovery_scan: float = 0.0
_last_auto_rematch_scan: float = 0.0
_last_photo_quarantine_schedule_scan: float = 0.0
_last_library_scan_schedule_scan: float = 0.0
_last_preview_cache_cleanup: float = 0.0
_maintenance_stop = threading.Event()


def _handle_signal(signum, frame):
    global _shutdown
    logger.info("Received signal %s, shutting down gracefully…", signum)
    _shutdown = True


signal.signal(signal.SIGINT, _handle_signal)
signal.signal(signal.SIGTERM, _handle_signal)


# ---------------------------------------------------------------------------
# Debug config refresh — throttled
# ---------------------------------------------------------------------------


def _maybe_refresh_debug_config(db) -> None:
    global _last_debug_config_refresh, _last_debug_matrix
    now = time.monotonic()
    if now - _last_debug_config_refresh < _DEBUG_CONFIG_REFRESH_INTERVAL:
        return
    _last_debug_config_refresh = now
    try:
        config = RuntimeSettingsService.get_debug_config(db)
        new_matrix = config.debug_matrix.model_dump()
        if new_matrix != _last_debug_matrix:
            setup_logging(config)
            _last_debug_matrix = new_matrix
            logger.debug("worker_debug_config_refreshed matrix=%s", new_matrix)
    except RuntimeSettingsStorageUnavailableError as exc:
        logger.warning("Worker debug config unavailable: %s", exc)


# ---------------------------------------------------------------------------
# Core processing — delegated to AIJobAppService
# ---------------------------------------------------------------------------


def _normalize_worker_concurrency(value: object) -> int:
    try:
        parsed = int(value or 1)
    except (TypeError, ValueError):
        parsed = 1
    return max(1, parsed)


def _process_claimed_task(kind: str, item_id: int) -> None:
    with SessionLocal() as db:
        if kind == "project_task":
            project_task = db.query(ProjectTask).filter(ProjectTask.id == item_id).first()
            if project_task is None:
                logger.warning("claimed_project_task_missing task_id=%s", item_id)
                return
            tok_proj = project_id_ctx.set(
                str(project_task.project_id) if project_task.project_id else None
            )
            tok_task = task_id_ctx.set(str(project_task.id))
            tok_photo = photo_id_ctx.set(None)
            try:
                ProjectTaskAppService(db).process_task(project_task)
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
                logger.exception(
                    "Unexpected error processing project task. task_id=%s project_id=%s task_type=%s",
                    project_task.id,
                    project_task.project_id,
                    project_task.task_type,
                )
            finally:
                project_id_ctx.reset(tok_proj)
                task_id_ctx.reset(tok_task)
                photo_id_ctx.reset(tok_photo)
            return

        if kind == "ai_job":
            job = db.query(AIJob).filter(AIJob.id == item_id).first()
            if job is None:
                logger.warning("claimed_ai_job_missing job_id=%s", item_id)
                return
            tok_proj = project_id_ctx.set(str(job.project_id) if job.project_id else None)
            tok_task = task_id_ctx.set(str(job.id))
            tok_photo = photo_id_ctx.set(str(job.photo_id) if job.photo_id else None)
            heartbeat: JobHeartbeat | None = None
            if job.locked_by and job.claim_generation:
                heartbeat = JobHeartbeat(
                    SessionLocal,
                    job_id=int(job.id),
                    worker_id=str(job.locked_by),
                    claim_generation=int(job.claim_generation),
                )
                heartbeat.start()
            try:
                AIJobAppService(db).process_job(job)
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
                logger.exception(
                    "AI job processing failed. job_id=%s project_id=%s photo_id=%s",
                    job.id,
                    job.project_id,
                    job.photo_id,
                )
            finally:
                if heartbeat is not None:
                    heartbeat.stop()
                project_id_ctx.reset(tok_proj)
                task_id_ctx.reset(tok_task)
                photo_id_ctx.reset(tok_photo)


def _collect_completed_futures(inflight: Set[Future]) -> None:
    completed = [future for future in inflight if future.done()]
    for future in completed:
        inflight.remove(future)
        try:
            future.result()
        except Exception:  # noqa: BLE001
            logger.exception("worker_task_future_failed")


def _maybe_schedule_auto_face_rematch(db) -> None:
    global _last_auto_rematch_scan
    interval = max(60, int(settings.face_auto_rematch_check_interval_seconds or 3600))
    now = time.monotonic()
    if now - _last_auto_rematch_scan < interval:
        return
    _last_auto_rematch_scan = now
    result = FaceAutoRematchScheduler(db).run_once()
    if result.projects_checked or result.tasks_created or result.tasks_reused:
        logger.info(
            "face_auto_rematch_checked projects=%d created=%d reused=%d skipped_recent=%d",
            result.projects_checked,
            result.tasks_created,
            result.tasks_reused,
            result.skipped_recent,
        )


def _maybe_schedule_photo_quarantine(db) -> None:
    global _last_photo_quarantine_schedule_scan
    interval = max(
        30,
        int(settings.photo_quarantine_scheduler_check_interval_seconds or 60),
    )
    now = time.monotonic()
    if now - _last_photo_quarantine_schedule_scan < interval:
        return
    _last_photo_quarantine_schedule_scan = now
    result = PhotoQuarantineScheduler(db).run_once()
    if result.projects_checked:
        logger.info(
            "photo_quarantine_schedule_checked projects=%d created=%d reused=%d outside_window=%d skipped_today=%d",
            result.projects_checked,
            result.tasks_created,
            result.tasks_reused,
            result.skipped_outside_window,
            result.skipped_today,
        )


def _maybe_schedule_library_scan(db) -> None:
    global _last_library_scan_schedule_scan
    interval = max(
        30,
        int(settings.library_scan_scheduler_check_interval_seconds or 60),
    )
    now = time.monotonic()
    if now - _last_library_scan_schedule_scan < interval:
        return
    _last_library_scan_schedule_scan = now
    result = LibraryScanScheduler(db).run_once()
    if result.projects_checked:
        logger.info(
            "library_scan_schedule_checked projects=%d created=%d reused=%d skipped_day=%d not_due=%d skipped_today=%d",
            result.projects_checked,
            result.tasks_created,
            result.tasks_reused,
            result.skipped_day,
            result.skipped_not_due,
            result.skipped_today,
        )


def _maybe_run_preview_cache_cleanup(db) -> None:
    """Evict preview derivatives whose file has not been served recently.

    Runs at most once per ``preview_cache_cleanup_check_interval_seconds``;
    a no-op when ``preview_cache_max_age_days`` is 0.
    """
    global _last_preview_cache_cleanup
    interval = max(
        60,
        int(settings.preview_cache_cleanup_check_interval_seconds or 86400),
    )
    now = time.monotonic()
    if now - _last_preview_cache_cleanup < interval:
        return
    _last_preview_cache_cleanup = now
    if int(settings.preview_cache_max_age_days or 0) <= 0:
        return
    result = PreviewCacheCleanup(db).run_once()
    if result.deleted or result.errors:
        logger.info(
            "preview_cache_cleanup_done scanned=%d deleted=%d freed_mb=%.1f errors=%d",
            result.scanned,
            result.deleted,
            result.freed_bytes / (1024 * 1024),
            result.errors,
        )


def _count_pending_index_jobs(db) -> int:
    return int(
        db.query(func.count(AIJob.id))
        .filter(
            AIJob.job_type == "semantic_index",
            AIJob.status.in_(["queued", "running"]),
        )
        .scalar()
        or 0
    )


def _maintenance_loop() -> None:
    """Run low-priority work on its own session so claims never wait on it."""
    global _last_debug_config_refresh, _last_recovery_scan
    global _last_auto_rematch_scan, _last_photo_quarantine_schedule_scan
    global _last_library_scan_schedule_scan, _last_preview_cache_cleanup

    while not _maintenance_stop.is_set() and not _shutdown:
        try:
            with SessionLocal() as db:
                _maybe_refresh_debug_config(db)
                claim_service = TaskClaimService(db)
                now = time.monotonic()
                if now - _last_recovery_scan >= _RECOVERY_SCAN_INTERVAL:
                    recovered = claim_service.recover_stuck_running_tasks()
                    _last_recovery_scan = now
                    if recovered["project_tasks"] or recovered["ai_jobs"]:
                        logger.warning(
                            "maintenance_recovered_stuck_tasks project_tasks=%d ai_jobs=%d",
                            recovered["project_tasks"],
                            recovered["ai_jobs"],
                        )
                _maybe_schedule_auto_face_rematch(db)
                _maybe_schedule_photo_quarantine(db)
                _maybe_schedule_library_scan(db)
                _maybe_run_preview_cache_cleanup(db)
        except OperationalError as exc:
            logger.error("Maintenance database connection error: %s", exc)
        except Exception:  # noqa: BLE001
            logger.exception("Maintenance scheduler iteration failed")
        for _ in range(10):
            if _maintenance_stop.is_set() or _shutdown:
                break
            time.sleep(1)


def run() -> None:
    global _last_recovery_scan

    worker_concurrency = _normalize_worker_concurrency(settings.ai_worker_concurrency)
    worker_id = f"worker-{socket.gethostname()}-{os.getpid()}"
    logger.info(
        "worker_started worker_id=%s model=%s base_url=%s max_retries=%d concurrency=%d",
        worker_id,
        settings.openai_vision_model,
        settings.openai_base_url,
        settings.ai_max_retries,
        worker_concurrency,
    )

    idle_polls: int = 0
    idle_report_interval: int = 30
    inflight: Set[Future] = set()
    executor = ThreadPoolExecutor(
        max_workers=worker_concurrency,
        thread_name_prefix="ai-worker",
    )
    maintenance_thread: threading.Thread | None = None
    if settings.maintenance_scheduler_v2_enabled:
        _maintenance_stop.clear()
        maintenance_thread = threading.Thread(
            target=_maintenance_loop,
            name="ai-worker-maintenance",
            daemon=True,
        )
        maintenance_thread.start()

    try:
        while not _shutdown:
            _collect_completed_futures(inflight)
            available_slots = worker_concurrency - len(inflight)
            claimed_count = 0

            if available_slots > 0:
                try:
                    with SessionLocal() as db:
                        claim_service = TaskClaimService(db, worker_id=worker_id)
                        if not settings.maintenance_scheduler_v2_enabled:
                            _maybe_refresh_debug_config(db)
                            now = time.monotonic()
                            if now - _last_recovery_scan >= _RECOVERY_SCAN_INTERVAL:
                                recovered = claim_service.recover_stuck_running_tasks()
                                _last_recovery_scan = now
                                if recovered["project_tasks"] or recovered["ai_jobs"]:
                                    logger.warning(
                                        "worker_recovered_stuck_tasks project_tasks=%d ai_jobs=%d",
                                        recovered["project_tasks"],
                                        recovered["ai_jobs"],
                                    )
                            _maybe_schedule_auto_face_rematch(db)
                            _maybe_schedule_photo_quarantine(db)
                            _maybe_schedule_library_scan(db)
                            _maybe_run_preview_cache_cleanup(db)

                        pending_index_jobs = _count_pending_index_jobs(db)
                        if pending_index_jobs >= max(
                            1, int(settings.index_queue_high_watermark)
                        ):
                            claim_service.index_backpressure_paused = True
                        elif pending_index_jobs <= max(
                            0, int(settings.index_queue_low_watermark)
                        ):
                            claim_service.index_backpressure_paused = False

                        for _ in range(available_slots):
                            claimed = claim_service.claim_next()
                            if claimed is None:
                                break
                            claimed_count += 1
                            inflight.add(
                                executor.submit(
                                    _process_claimed_task,
                                    claimed.kind,
                                    int(claimed.item.id),
                                )
                            )
                except OperationalError as exc:
                    logger.error("Database connection error: %s — retrying in 30s", exc)
                    for _ in range(30):
                        if _shutdown:
                            break
                        time.sleep(1)
                    continue

            if claimed_count > 0:
                idle_polls = 0
                continue

            if inflight:
                time.sleep(0.2)
                continue

            idle_polls += 1
            if idle_polls % idle_report_interval == 0:
                logger.debug(
                    "worker_idle polls=%d duration_sec=%d",
                    idle_polls,
                    idle_polls,
                )

            if _shutdown:
                break
            time.sleep(1)
    finally:
        _maintenance_stop.set()
        if maintenance_thread is not None and maintenance_thread.is_alive():
            maintenance_thread.join(timeout=3)
        executor.shutdown(wait=True)
        close_all_embedding_clients()
        logger.info("Worker shut down cleanly.")


if __name__ == "__main__":
    run()
