"""Independent, committed leases for long-running AI job executions."""

from __future__ import annotations

import logging
import threading
from typing import Callable

from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..models.ai import AIJob
from .task_claim_service import TaskClaimService

logger = logging.getLogger(__name__)


class JobHeartbeat:
    """Keep one job's lease alive only while this exact execution owns it.

    The renew transaction is separate from the analysis transaction, so the
    model request no longer has to finish before another connection can see a
    fresh lease. Every renewal rechecks worker identity and claim generation.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session] | Callable[[], Session],
        *,
        job_id: int,
        worker_id: str,
        claim_generation: int,
        interval_seconds: int | None = None,
        lease_seconds: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._job_id = int(job_id)
        self._worker_id = str(worker_id)
        self._claim_generation = int(claim_generation)
        self._interval_seconds = max(
            5,
            int(interval_seconds or settings.job_heartbeat_interval_seconds),
        )
        self._lease_seconds = lease_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def renew_once(self) -> bool:
        with self._session_factory() as db:
            job = (
                db.query(AIJob)
                .filter(
                    AIJob.id == self._job_id,
                    AIJob.status == "running",
                    AIJob.locked_by == self._worker_id,
                    AIJob.claim_generation == self._claim_generation,
                )
                .first()
            )
            if job is None:
                logger.info(
                    "job_lease_lost job_id=%d worker_id=%s claim_generation=%d",
                    self._job_id,
                    self._worker_id,
                    self._claim_generation,
                )
                return False
            TaskClaimService(
                db,
                worker_id=self._worker_id,
                lease_seconds=self._lease_seconds,
            ).touch_ai_job_lease(job)
            db.commit()
            return True

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop_event.clear()

        def _run() -> None:
            while not self._stop_event.wait(self._interval_seconds):
                try:
                    if not self.renew_once():
                        self._stop_event.set()
                except Exception:  # noqa: BLE001
                    logger.exception(
                        "job_heartbeat_failed job_id=%d claim_generation=%d",
                        self._job_id,
                        self._claim_generation,
                    )

        self._thread = threading.Thread(
            target=_run,
            name=f"ai-job-heartbeat-{self._job_id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)
        self._thread = None
