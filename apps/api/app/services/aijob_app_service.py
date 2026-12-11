from __future__ import annotations

"""AI Job Application Service (Phase 3).

Encapsulates the full lifecycle of an AI job — analysis and embedding —
so that the worker becomes a thin poller and other callers (e.g. tests,
admin scripts) can reuse the same processing path.

Usage (from worker)::

    service = AIJobAppService(db)
    service.process_job(job)

The ``db`` session must be managed externally (commit / rollback by caller).
"""

import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from ..config import settings as global_settings
from ..models.ai import AIBackfillCampaignItem, AIJob, PhotoAIAnalysis
from ..models.photo import Photo
from ..models.project import Project
from ..repositories.aijob_repository import AIJobRepository
from ..services.embedding_client import EmbeddingRequestError
from ..services.embedding_service import upsert_photo_embeddings
from ..services.face_scan_service import FaceScanDisabledError, FaceScanService
from ..services.unknown_face_clustering_service import cluster_unknown_faces
from ..services.concept_normalizer import (
    attach_semantic_concepts_to_raw_result,
    normalize_concepts_from_payload,
)
from ..services.derivative_service import DerivativeService
from ..services.json_parser import parse_model_json_output
from ..services.project_ai_service import (
    TASK_IMAGE_ANALYSIS,
    analyze_and_parse_with_strict_json_retry,
    get_active_prompt_template_strict,
    render_analysis_prompt_parts,
    resolve_project_ai_runtime_settings,
)
from ..services.project_embedding_settings_service import resolve_embedding_settings_strict
from ..services.search.result_cache import bump_project_search_cache_epoch
from ..services.thumbnail import VIDEO_SUFFIXES, ThumbnailGenerationError, generate_thumbnail
from .task_claim_service import TaskClaimService
from ..photo_understanding.contract import (
    LEGACY_SCHEMA_VERSION,
    PHOTO_UNDERSTANDING_SCHEMA_VERSION,
)
from ..photo_understanding.grounding import refresh_auto_bindings
from ..photo_understanding.pipeline import (
    StaleAnalysisError,
    UnderstandingMode,
    persist_understanding_analysis,
    read_analysis_revision,
    resolve_understanding_mode,
    understand_photo,
)
from ..photo_understanding.prompts import (
    UNDERSTANDING_MIN_MAX_TOKENS,
    build_understanding_system_prompt,
    build_understanding_user_prompt,
    resolve_understanding_token_budget,
)
from .semantic_index_service import SemanticIndexService
from ..services.vlm_client import VLMRequestError, analyze_image
from ..face.providers import FaceRecognitionProviderUnavailableError

logger = logging.getLogger(__name__)

_MAX_ERROR_LEN = 12000


class StaleClaimError(RuntimeError):
    """An older execution lost its claim and must not write its result."""


def _merge_unique_str_list(*values: object) -> list[str]:
    merged: list[str] = []
    for value in values:
        if isinstance(value, (list, tuple)):
            candidates = value
        elif value is None:
            candidates = []
        else:
            candidates = [value]

        for item in candidates:
            text = str(item).strip()
            if text and text not in merged:
                merged.append(text)
    return merged


def _merge_gps_into_location_clues(ai_clues: list[str], photo: Photo) -> list[str]:
    """Merge GPS-derived location fields into AI location_clues.

    The reverse-geocoded location (city, district, admin1, admin2, country_name)
    represents ground-truth GPS data and must be included in keyword-searchable
    location_clues so that photos are always findable by their actual location,
    regardless of what the VLM identified visually.
    """
    merged = list(ai_clues)
    seen = {t.strip() for t in merged if t.strip()}
    for field_val in (
        photo.city,
        photo.district,
        photo.admin2,
        photo.admin1,
        photo.country_name,
    ):
        if field_val:
            token = field_val.strip()
            if token and token not in seen:
                merged.append(token)
                seen.add(token)
    return merged


def _merge_location_into_search_keywords(
    ai_keywords: list[str], location_clues: list[str]
) -> list[str]:
    """Ensure all location_clues tokens also appear in search_keywords."""
    merged = list(ai_keywords)
    seen = {t.strip() for t in merged if t.strip()}
    for token in location_clues:
        t = token.strip()
        if t and t not in seen:
            merged.append(t)
            seen.add(t)
    return merged


def _file_size(path: str | None) -> int | None:
    if not path:
        return None
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def _elapsed_ms(started_at: float) -> int:
    return int((time.perf_counter() - started_at) * 1000)


class AIJobAppService:
    """Application service that processes a single AI job.

    This service is responsible for:
    * Resolving project AI settings and active prompt template
    * Picking the image path (thumbnail → on-the-fly generation → original)
    * Calling the VLM and parsing the result
    * Writing PhotoAIAnalysis and PhotoEmbedding rows
    * Managing job status transitions (running → success / failed / retry)

    The caller (worker) is responsible for:
    * Selecting and locking the job row (SELECT FOR UPDATE SKIP LOCKED)
    * Committing or rolling back the session after ``process_job`` returns
    """

    def __init__(self, db: Session) -> None:
        self._db = db
        self._claim_service = TaskClaimService(db)

    def _ensure_job_claim_fresh(
        self,
        job: AIJob,
        *,
        claim_generation: int,
        worker_id: str | None,
    ) -> None:
        """Atomically recheck ownership before another execution can overwrite it."""
        if not global_settings.revision_fencing_enabled:
            return
        current = (
            self._db.query(AIJob)
            .filter(
                AIJob.id == job.id,
                AIJob.status == "running",
                AIJob.locked_by == worker_id,
                AIJob.claim_generation == claim_generation,
            )
            .with_for_update()
            .first()
        )
        if current is None:
            raise StaleClaimError(
                f"job {job.id} lease or claim generation changed; "
                f"expected generation {claim_generation} owned by {worker_id}"
            )

    def _invalidate_project_search_cache(self, project_id: int, reason: str) -> None:
        bump_project_search_cache_epoch(
            self._db,
            project_id,
            reason=reason,
        )

    @staticmethod
    def _new_performance_metrics(job: AIJob) -> dict[str, Any]:
        return {
            "metrics_version": "1.0",
            "pipeline_version": "3.1.0",
            "campaign_id": None,
            "worker_id": job.locked_by,
            "attempt": int(job.retry_count or 0) + 1,
            "claim_generation": int(job.claim_generation or 0),
            "prompt_variant": None,
            "queue_wait_ms": None,
            "claim_ms": None,
            "settings_resolve_ms": None,
            "image": {
                "source": None,
                "width": None,
                "height": None,
                "bytes": None,
                "load_ms": None,
                "prepare_ms": None,
            },
            "image_hash_ms": None,
            "inference": {
                "request_ms": None,
                "model_load_ms": None,
                "prompt_eval_ms": None,
                "generation_ms": None,
                "prompt_tokens": None,
                "completion_tokens": None,
                "tokens_per_second": None,
                "attempts": None,
            },
            "parse_ms": None,
            "parse_attempts": None,
            "parse_attempt_codes": [],
            "analysis_persist_ms": None,
            "embedding_ms": None,
            "semantic_index_ms": None,
            "object_binding_ms": None,
            "db_commit_ms": None,
            "cache_invalidate_ms": None,
            "processing_total_ms": None,
            "end_to_end_ms": None,
            "error_code": None,
        }

    @staticmethod
    def _record_performance_metrics(job: AIJob, metrics: dict[str, Any]) -> None:
        job.model_params = {
            **(job.model_params or {}),
            "performance_metrics": metrics,
        }

    def _mark_campaign_item_outcome(self, job: AIJob, outcome: str) -> None:
        if job.campaign_item_id is None:
            return
        item = self._db.get(AIBackfillCampaignItem, int(job.campaign_item_id))
        if item is not None and item.campaign_id == job.campaign_id:
            item.status = outcome
            item.updated_at = datetime.now(timezone.utc)

    # ── public entry point ────────────────────────────────────────────────────

    def process_job(self, job: AIJob) -> None:
        """Process a single AI job. The job must already be fetched and locked."""
        # Reject jobs without project context — they cannot be processed safely.
        if job.project_id is None:
            self._reject_no_project(job)
            return

        project_id: int = job.project_id

        # Keep compatibility for direct callers that bypass claim service.
        if job.status != "running":
            now = datetime.now(timezone.utc)
            job.status = "running"
            job.started_at = now
            job.updated_at = now
        self._claim_service.touch_ai_job_lease(job)
        self._db.flush()

        photo = (
            self._db.query(Photo)
            .filter(Photo.id == job.photo_id, Photo.project_id == project_id)
            .first()
        )
        if not photo:
            self._fail_missing_photo(job, project_id)
            return

        if job.job_type == "embed":
            self._process_embedding_job(job, photo, project_id)
        elif job.job_type == "face_scan":
            self._process_face_scan_job(job, photo, project_id)
        elif job.job_type == "semantic_index":
            self._process_semantic_index_job(job, photo, project_id)
        else:
            self._process_analysis_job(job, photo, project_id)

    # ── private: reject helpers ───────────────────────────────────────────────

    def _reject_no_project(self, job: AIJob) -> None:
        now = datetime.now(timezone.utc)
        job.status = "failed"
        job.error_message = (
            f"Job {job.id} has no project_id and cannot be processed. "
            "Re-queue the job with a valid project_id."
        )
        job.last_error_code = "missing_project_id"
        job.last_error_at = now
        job.locked_by = None
        job.locked_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None
        job.finished_at = now
        job.updated_at = now
        self._db.flush()
        logger.error(
            "Job %d rejected: missing project_id (photo_id=%d)", job.id, job.photo_id
        )

    def _fail_missing_photo(self, job: AIJob, project_id: int) -> None:
        now = datetime.now(timezone.utc)
        job.status = "failed"
        job.error_message = f"Photo {job.photo_id} not found in project {project_id}"
        job.last_error_code = "missing_photo"
        job.last_error_at = now
        job.locked_by = None
        job.locked_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None
        job.finished_at = now
        job.updated_at = now
        self._db.flush()

    # ── private: image path resolution ───────────────────────────────────────

    def _pick_image_path(
        self,
        photo: Photo,
        *,
        project_id: Optional[int] = None,
        input_profile: Optional[str] = None,
        metrics: dict[str, Any] | None = None,
    ) -> str:
        """Return the path to send to the VLM.

        Videos always use the original so the VLM can sample multiple frames.
        Images use: existing thumbnail → on-the-fly generation → original file.
        """
        suffix = Path(photo.file_path).suffix.lower()
        is_video = (
            str(getattr(photo, "mime_type", "") or "").startswith("video/")
            or suffix in VIDEO_SUFFIXES
        )
        if is_video:
            if metrics is not None:
                metrics["image"]["source"] = "original"
                metrics["image"]["bytes"] = _file_size(photo.file_path)
                metrics["image"]["prepare_ms"] = 0
            if Path(photo.file_path).exists():
                return photo.file_path
            raise FileNotFoundError(
                f"No accessible video for photo {photo.id}: original={photo.file_path!r}"
            )

        resolved_profile = input_profile or global_settings.ai_input_profile
        if global_settings.ai_input_profiles_enabled and resolved_profile not in ("existing", "original"):
            project = (
                self._db.query(Project).filter(Project.id == int(project_id)).first()
                if project_id is not None
                else None
            )
            try:
                derivative = DerivativeService(
                    self._db,
                    thumbnail_root=project.thumbnail_path if project else None,
                ).get_or_create_ai_input_profile(photo, profile=resolved_profile)
                if metrics is not None:
                    metrics["image"].update(
                        {
                            "source": f"profile:{resolved_profile}",
                            "width": int(derivative.width or 0),
                            "height": int(derivative.height or 0),
                            "bytes": _file_size(derivative.path),
                            "prepare_ms": 0,
                        }
                    )
                return str(derivative.path)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "AI input profile %s failed for photo %s; using the existing input path. error=%s",
                    resolved_profile,
                    photo.id,
                    exc,
                )

        if photo.thumbnail_path and Path(photo.thumbnail_path).exists():
            if metrics is not None:
                metrics["image"]["source"] = "thumbnail"
                metrics["image"]["bytes"] = _file_size(photo.thumbnail_path)
                metrics["image"]["prepare_ms"] = 0
            return photo.thumbnail_path

        prepare_started = time.perf_counter()

        thumbnail_error: ThumbnailGenerationError | None = None
        try:
            new_thumb = generate_thumbnail(
                photo.file_path,
                force=True,
                raise_on_error=True,
            )
        except ThumbnailGenerationError as exc:
            thumbnail_error = exc
            new_thumb = None

        if new_thumb:
            logger.info(
                "Photo %d: generated missing thumbnail on-the-fly: %s",
                photo.id,
                new_thumb,
            )
            photo.thumbnail_path = new_thumb
            self._db.flush()
            if metrics is not None:
                metrics["image"]["source"] = "generated"
                metrics["image"]["bytes"] = _file_size(new_thumb)
                metrics["image"]["prepare_ms"] = _elapsed_ms(prepare_started)
            return new_thumb

        if suffix in (".heic", ".heif"):
            detail = ""
            if thumbnail_error is not None:
                cause = thumbnail_error.cause
                detail = f" 底层错误：{type(cause).__name__}: {cause}"
            raise VLMRequestError(
                f"无法为 HEIC 文件生成缩略图，AI 分析跳过该照片（photo_id={photo.id}）。"
                " 请检查 pillow-heif 安装是否正常、文件是否损坏或服务是否有读取权限后重新扫描。"
                f"{detail}",
                retryable=False,
                code="heic_thumbnail_failed",
            )

        if Path(photo.file_path).exists():
            if metrics is not None:
                metrics["image"]["source"] = "original"
                metrics["image"]["bytes"] = _file_size(photo.file_path)
                metrics["image"]["prepare_ms"] = _elapsed_ms(prepare_started)
            return photo.file_path

        raise FileNotFoundError(
            f"No accessible image for photo {photo.id}: "
            f"original={photo.file_path!r}, thumbnail={photo.thumbnail_path!r}"
        )

    # ── private: analysis job ─────────────────────────────────────────────────

    def _process_analysis_job(
        self, job: AIJob, photo: Photo, project_id: int
    ) -> None:
        metrics = self._new_performance_metrics(job)
        execution_generation = int(job.claim_generation or 0)
        execution_worker_id = job.locked_by
        processing_started = time.perf_counter()
        try:
            settings_started = time.perf_counter()
            ai_settings = resolve_project_ai_runtime_settings(self._db, project_id)
            settings_resolve_ms = _elapsed_ms(settings_started)
            metrics["settings_resolve_ms"] = settings_resolve_ms
            mode_started = time.perf_counter()
            mode = resolve_understanding_mode(self._db, project_id)
            metrics["settings_resolve_ms"] += _elapsed_ms(mode_started)
            # The revision this job starts from. Its result may only replace
            # that analysis; a newer one that lands meanwhile is kept.
            base_revision = read_analysis_revision(self._db, project_id, photo.id)
            self._ensure_job_claim_fresh(
                job,
                claim_generation=execution_generation,
                worker_id=execution_worker_id,
            )
            image_path = self._pick_image_path(
                photo,
                project_id=project_id,
                input_profile=global_settings.ai_input_profile,
                metrics=metrics,
            )

            if mode.is_v3:
                analysis = self._analyze_with_understanding_v3(
                    job, photo, ai_settings, mode, image_path, base_revision, metrics
                )
            else:
                analysis = self._analyze_with_legacy_prompt(
                    job, photo, project_id, ai_settings, image_path, base_revision
                )

            async_index = (
                global_settings.pipeline_v31_enabled
                and global_settings.async_semantic_index_enabled
                and str(analysis.schema_version) == PHOTO_UNDERSTANDING_SCHEMA_VERSION
            )
            if async_index:
                self._enqueue_semantic_index(project_id, photo, analysis, source_job=job)
                metrics["indexing_state"] = "pending"
                self._mark_campaign_item_outcome(job, "analyzed")
                photo.status = "ai_analyzed"
            else:
                embedding_started = time.perf_counter()
                try:
                    embed_cfg = resolve_embedding_settings_strict(self._db, project_id)
                    embed_endpoint = embed_cfg["endpoint_url"]
                    embed_api_key = embed_cfg.get("api_key")
                    embed_model = embed_cfg["model_name"]
                    embed_timeout = embed_cfg.get("timeout_seconds")
                    embed_document_prefix = embed_cfg.get("input_prefix_document")
                    upsert_photo_embeddings(
                        self._db,
                        project_id=project_id,
                        photo_id=photo.id,
                        ai=analysis,
                        endpoint_url=embed_endpoint,
                        api_key=embed_api_key,
                        model_name=embed_model,
                        timeout_seconds=embed_timeout,
                        photo=photo,
                        input_prefix_document=embed_document_prefix,
                    )
                except EmbeddingRequestError as exc:
                    logger.warning(
                        "Embedding generation failed after analysis. "
                        "project_id=%d task_id=%d photo_id=%d error=%s",
                        project_id,
                        job.id,
                        photo.id,
                        exc,
                    )

                metrics["embedding_ms"] = _elapsed_ms(embedding_started)
                self._index_semantic_layers(project_id, photo, analysis, metrics=metrics)

            if not async_index:
                photo.status = "ai_indexed"
                photo.updated_at = datetime.now(timezone.utc)

            job.status = "success"
            job.finished_at = datetime.now(timezone.utc)
            job.updated_at = job.finished_at
            job.error_message = None
            job.parse_error = None
            job.last_error_code = None
            job.last_error_at = None
            job.locked_by = None
            job.locked_at = None
            job.heartbeat_at = None
            job.lease_expires_at = None

            cache_started = time.perf_counter()
            self._invalidate_project_search_cache(project_id, "ai_analysis_completed")
            metrics["cache_invalidate_ms"] = _elapsed_ms(cache_started)
            metrics["processing_total_ms"] = _elapsed_ms(processing_started)
            self._mark_campaign_item_outcome(job, "success")
            self._record_performance_metrics(job, metrics)
            self._db.flush()
            logger.info("Photo %d analyzed successfully.", photo.id)

        except StaleAnalysisError as exc:
            metrics["error_code"] = "superseded_stale_analysis"
            metrics["processing_total_ms"] = _elapsed_ms(processing_started)
            self._mark_job_superseded(job, exc)
            self._mark_campaign_item_outcome(job, "failed")
            self._record_performance_metrics(job, metrics)
            self._db.flush()
        except StaleClaimError as exc:
            logger.warning(
                "Discarding stale execution for job %d without touching the job row: %s",
                job.id,
                exc,
            )
            return
        except Exception as exc:  # noqa: BLE001
            metrics["error_code"] = type(exc).__name__
            if isinstance(exc, VLMRequestError):
                metrics["vlm_attempt_metrics"] = [dict(item) for item in exc.vlm_attempt_metrics]
                metrics["parse_ms"] = exc.parse_ms
                metrics["parse_attempt_codes"] = list(exc.parse_attempt_codes)
                metrics["image_hash_ms"] = exc.input_hash_ms
                metrics["parse_attempts"] = len(exc.vlm_attempt_metrics)
                metrics["inference"].update(
                    {
                        "request_ms": sum(
                            int(item.get("request_ms") or 0) for item in exc.vlm_attempt_metrics
                        ),
                        "attempts": len(exc.vlm_attempt_metrics),
                    }
                )
            metrics["processing_total_ms"] = _elapsed_ms(processing_started)
            self._handle_job_error(job, photo, exc)
            if job.status == "failed":
                self._mark_campaign_item_outcome(job, "failed")
            self._record_performance_metrics(job, metrics)
            self._db.flush()

    def _stamp_job_request(
        self,
        job: AIJob,
        ai_settings: dict,
        *,
        template_id: Optional[int],
        max_tokens: int,
        retry_max_tokens: Optional[int] = None,
        extra: Optional[dict] = None,
    ) -> None:
        job.prompt_template_id = template_id
        job.model_name = ai_settings["model_name"]
        job.model_params = {
            "endpoint_url": ai_settings["endpoint_url"],
            "ai_service_profile_id": ai_settings.get("ai_service_profile_id"),
            "temperature": ai_settings["temperature"],
            "top_p": ai_settings["top_p"],
            "max_tokens": max_tokens,
            "retry_max_tokens": retry_max_tokens,
            "json_parse_strategy": ai_settings["json_parse_strategy"],
            **(extra or {}),
        }

    # ── private: legacy tag prompt (unchanged behaviour) ─────────────────────

    def _analyze_with_legacy_prompt(
        self,
        job: AIJob,
        photo: Photo,
        project_id: int,
        ai_settings: dict,
        image_path: str,
        base_revision: int,
    ) -> PhotoAIAnalysis:
        prompt_template = get_active_prompt_template_strict(
            self._db,
            project_id,
            task_type=TASK_IMAGE_ANALYSIS,
            template_id=ai_settings.get("active_prompt_template_id"),
        )
        system_text, user_text = render_analysis_prompt_parts(
            photo=photo,
            prompt_template=prompt_template,
            output_language=ai_settings["output_language"],
        )
        self._stamp_job_request(
            job,
            ai_settings,
            template_id=prompt_template.id,
            max_tokens=ai_settings["max_tokens"],
        )
        job.prompt_version = prompt_template.version

        logger.info(
            "Analyzing photo. project_id=%d task_id=%d photo_id=%d "
            "file_name=%s prompt_template_id=%s prompt_version=%s image_path=%s",
            project_id,
            job.id,
            photo.id,
            photo.file_name,
            prompt_template.id,
            prompt_template.version,
            image_path,
        )

        raw_text, parsed = analyze_and_parse_with_strict_json_retry(
            analyze_image_fn=analyze_image,
            parse_output_fn=parse_model_json_output,
            image_path=image_path,
            provider=ai_settings["provider"],
            endpoint_url=ai_settings["endpoint_url"],
            model_name=ai_settings["model_name"],
            system_text=system_text,
            user_text=user_text,
            strategy=ai_settings["json_parse_strategy"],
            temperature=ai_settings["temperature"],
            top_p=ai_settings["top_p"],
            max_tokens=ai_settings["max_tokens"],
        )
        self._claim_service.touch_ai_job_lease(job)
        job.raw_model_output = raw_text[:_MAX_ERROR_LEN]

        normalized = normalize_concepts_from_payload(
            caption=parsed.get("caption"),
            scene_tags=parsed.get("scene_tags"),
            object_tags=parsed.get("object_tags"),
            activity_tags=parsed.get("activity_tags"),
            search_keywords=parsed.get("search_keywords"),
            location_clues=parsed.get("location_clues"),
            raw_result=parsed,
            people_count=parsed.get("people_count"),
        )
        semantic_concepts = _merge_unique_str_list(
            parsed.get("semantic_concepts"),
            normalized.semantic_concepts,
        )
        parsed_with_semantic = attach_semantic_concepts_to_raw_result(parsed, normalized)

        # Replace the previous analysis (upsert via delete + insert, scoped by
        # project), guarded by the revision read when the job started.
        previous = (
            self._db.query(PhotoAIAnalysis)
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.photo_id == photo.id,
            )
            .first()
        )
        previous_revision = int(getattr(previous, "analysis_revision", 0) or 0) if previous else 0
        if previous_revision != int(base_revision):
            raise StaleAnalysisError(
                f"photo_id={photo.id}: analysis revision moved from {base_revision} to "
                f"{previous_revision} while this job was running; the newer analysis is kept."
            )
        if previous is not None:
            self._db.query(PhotoAIAnalysis).filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.photo_id == photo.id,
            ).delete()

        analysis = PhotoAIAnalysis(
            project_id=project_id,
            photo_id=photo.id,
            model_name=ai_settings["model_name"],
            model_version=None,
            caption=parsed.get("caption", ""),
            ocr_text="\n".join(parsed.get("ocr_text", [])),
            scene_tags=parsed.get("scene_tags", []),
            object_tags=parsed.get("object_tags", []),
            activity_tags=parsed.get("activity_tags", []),
            quality_tags=parsed.get("quality_tags", []),
            location_clues=_merge_gps_into_location_clues(
                parsed.get("location_clues", []), photo
            ),
            search_keywords=_merge_location_into_search_keywords(
                parsed.get("search_keywords", []),
                _merge_gps_into_location_clues(parsed.get("location_clues", []), photo),
            ),
            semantic_concepts=semantic_concepts,
            people_count=parsed.get("people_count", 0),
            confidence=parsed.get("confidence", 0.0),
            raw_result=parsed_with_semantic,
            schema_version=LEGACY_SCHEMA_VERSION,
            analysis_revision=previous_revision + 1,
            prompt_version=str(prompt_template.version),
            source_file_hash=photo.file_hash,
        )
        self._db.add(analysis)
        self._db.flush()
        return analysis

    # ── private: Photo Understanding V3 ──────────────────────────────────────

    def _analyze_with_understanding_v3(
        self,
        job: AIJob,
        photo: Photo,
        ai_settings: dict,
        mode: UnderstandingMode,
        image_path: str,
        base_revision: int,
        metrics: dict[str, Any],
    ) -> PhotoAIAnalysis:
        template = mode.template
        template_id = template.id if template is not None else None
        template_version = template.version if template is not None else None
        # The JSON contract is always injected by the program; a project
        # template may only add instructions and never receives file names,
        # paths, capture time or GPS.
        system_text = build_understanding_system_prompt(
            mode.variant,
            custom_instructions=(template.system_prompt or "") if template is not None else "",
        )
        user_text = build_understanding_user_prompt(
            custom_instructions=(template.user_prompt or "") if template is not None else ""
        )
        # A V3 payload is larger than the tag JSON; never truncate it silently.
        initial_max_tokens, retry_max_tokens = resolve_understanding_token_budget(
            mode.variant,
            max_tokens=int(ai_settings["max_tokens"]),
        )
        max_tokens = initial_max_tokens
        self._stamp_job_request(
            job,
            ai_settings,
            template_id=template_id,
            max_tokens=initial_max_tokens,
            retry_max_tokens=retry_max_tokens,
            extra={
                "understanding_schema_version": PHOTO_UNDERSTANDING_SCHEMA_VERSION,
                "understanding_prompt_variant": mode.variant,
                "performance_metrics": metrics,
            },
        )

        logger.info(
            "Understanding photo. project_id=%d task_id=%d photo_id=%d variant=%s "
            "prompt_template_id=%s image_path=%s",
            self._project_id_of(job),
            job.id,
            photo.id,
            mode.variant,
            template_id,
            image_path,
        )

        outcome = understand_photo(
            analyze_image_fn=analyze_image,
            image_path=image_path,
            photo=photo,
            provider=ai_settings["provider"],
            endpoint_url=ai_settings["endpoint_url"],
            model_name=ai_settings["model_name"],
            system_text=system_text,
            user_text=user_text,
            temperature=ai_settings["temperature"],
            top_p=ai_settings["top_p"],
            max_tokens=initial_max_tokens,
            max_retry_tokens=retry_max_tokens,
            max_parse_retries=1,
            max_total_vlm_attempts=2,
            variant=mode.variant,
            template_id=template_id,
            template_version=template_version,
        )
        self._claim_service.touch_ai_job_lease(job)
        self._ensure_job_claim_fresh(
            job,
            claim_generation=int(metrics["claim_generation"]),
            worker_id=str(metrics["worker_id"]),
        )
        job.raw_model_output = outcome.raw_text[:_MAX_ERROR_LEN]
        job.model_params = {
            **(job.model_params or {}),
            "output_chars": outcome.output_chars,
            "duration_ms": outcome.duration_ms,
            "parse_attempts": outcome.parse_attempts,
        }
        attempt_metrics = [dict(item) for item in outcome.vlm_attempt_metrics]
        metrics["prompt_variant"] = mode.variant
        metrics["image_hash_ms"] = outcome.input_hash_ms
        metrics["parse_ms"] = outcome.parse_ms
        metrics["parse_attempts"] = outcome.parse_attempts
        metrics["parse_attempt_codes"] = list(outcome.parse_attempt_codes)
        metrics["vlm_attempt_metrics"] = attempt_metrics
        metrics["inference"].update(
            {
                "request_ms": outcome.vlm_request_ms,
                "model_load_ms": None,
                "prompt_eval_ms": None,
                "generation_ms": None,
                "attempts": outcome.parse_attempts,
            }
        )
        if attempt_metrics:
            last_attempt = attempt_metrics[-1]
            metrics["inference"]["prompt_tokens"] = last_attempt.get("prompt_tokens")
            metrics["inference"]["completion_tokens"] = last_attempt.get("completion_tokens")

        persist_started = time.perf_counter()
        analysis = persist_understanding_analysis(
            self._db,
            project_id=int(job.project_id),
            photo_id=photo.id,
            outcome=outcome,
            base_revision=base_revision,
            photo=photo,
            model_name=ai_settings["model_name"],
            location_merger=_merge_gps_into_location_clues,
            keyword_merger=_merge_location_into_search_keywords,
        )
        metrics["analysis_persist_ms"] = _elapsed_ms(persist_started)
        return analysis

    @staticmethod
    def _project_id_of(job: AIJob) -> int:
        return int(job.project_id) if job.project_id is not None else 0

    def _index_semantic_layers(
        self,
        project_id: int,
        photo: Photo,
        analysis: PhotoAIAnalysis,
        *,
        metrics: dict[str, Any] | None = None,
    ) -> bool:
        """Build facet documents + vectors and refresh object↔person links.

        The analysis itself is already stored: a problem here must never turn a
        successful analysis into a failed job. Vectors that could not be built
        simply stay non-ready and are retried by the index tool.
        """
        index_ready = True
        try:
            semantic_started = time.perf_counter()
            embed_cfg = resolve_embedding_settings_strict(self._db, project_id)
            result = SemanticIndexService(self._db).index_analysis(
                project_id=project_id,
                photo_id=photo.id,
                analysis=analysis,
                photo=photo,
                embed_cfg=embed_cfg,
            )
            logger.info(
                "Semantic index updated. project_id=%d photo_id=%d documents=%d "
                "embeddings_created=%d embeddings_updated=%d embeddings_failed=%d",
                project_id,
                photo.id,
                result.documents_total,
                result.embeddings_created,
                result.embeddings_updated,
                result.embeddings_failed,
            )
            if metrics is not None:
                metrics["semantic_index_ms"] = _elapsed_ms(semantic_started)
                index_ready = int(result.embeddings_failed or 0) == 0
        except EmbeddingRequestError as exc:
            logger.warning(
                "Semantic embeddings failed after analysis; they stay non-ready. "
                "project_id=%d photo_id=%d error=%s",
                project_id,
                photo.id,
                exc,
            )
            index_ready = False
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Semantic indexing failed after analysis (legacy search is unaffected). "
                "project_id=%d photo_id=%d error=%s",
                project_id,
                photo.id,
                exc,
            )
            index_ready = False
        finally:
            if metrics is not None and metrics.get("semantic_index_ms") is None:
                metrics["semantic_index_ms"] = _elapsed_ms(semantic_started)

        if str(getattr(analysis, "schema_version", "") or "") == PHOTO_UNDERSTANDING_SCHEMA_VERSION:
            binding_started = time.perf_counter()
            self._refresh_object_bindings(project_id, photo.id, photo=photo, analysis=analysis)
            if metrics is not None:
                metrics["object_binding_ms"] = _elapsed_ms(binding_started)
        self._db.flush()
        return index_ready

    def _enqueue_semantic_index(
        self,
        project_id: int,
        photo: Photo,
        analysis: PhotoAIAnalysis,
        source_job: AIJob,
    ) -> AIJob | None:
        repository = AIJobRepository(self._db)
        index_job = repository.enqueue_semantic_index(
            project_id,
            photo.id,
            analysis=analysis,
            source_job=source_job,
        )
        logger.info(
            "Semantic index queued. project_id=%d photo_id=%d index_job_id=%s revision=%d",
            project_id,
            photo.id,
            index_job.id if index_job is not None else None,
            int(analysis.analysis_revision or 0),
        )
        return index_job

    def _process_semantic_index_job(
        self,
        job: AIJob,
        photo: Photo,
        project_id: int,
    ) -> None:
        metrics = self._new_performance_metrics(job)
        processing_started = time.perf_counter()
        expected_revision = int((job.model_params or {}).get("analysis_revision") or 0)
        analysis = (
            self._db.query(PhotoAIAnalysis)
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.photo_id == photo.id,
            )
            .first()
        )
        if analysis is None:
            self._handle_job_error(
                job,
                photo,
                RuntimeError("No AI analysis found for semantic index task"),
            )
            self._record_performance_metrics(job, metrics)
            self._db.flush()
            return
        if expected_revision != int(analysis.analysis_revision or 0):
            self._mark_job_superseded(
                job,
                StaleAnalysisError(
                    f"index task expects revision {expected_revision}; "
                    f"current analysis revision is {analysis.analysis_revision}"
                ),
            )
            metrics["error_code"] = "superseded_stale_index_revision"
            metrics["processing_total_ms"] = _elapsed_ms(processing_started)
            self._record_performance_metrics(job, metrics)
            self._db.flush()
            return

        embedding_started = time.perf_counter()
        try:
            embed_cfg = resolve_embedding_settings_strict(self._db, project_id)
            upsert_photo_embeddings(
                self._db,
                project_id=project_id,
                photo_id=photo.id,
                ai=analysis,
                endpoint_url=embed_cfg["endpoint_url"],
                api_key=embed_cfg.get("api_key"),
                model_name=embed_cfg["model_name"],
                timeout_seconds=embed_cfg.get("timeout_seconds"),
                photo=photo,
                input_prefix_document=embed_cfg.get("input_prefix_document"),
            )
        except EmbeddingRequestError as exc:
            metrics["embedding_ms"] = _elapsed_ms(embedding_started)
            self._handle_job_error(job, photo, exc, is_retryable=True)
            metrics["error_code"] = "embedding_request_error"
            metrics["processing_total_ms"] = _elapsed_ms(processing_started)
            self._record_performance_metrics(job, metrics)
            self._db.flush()
            return
        metrics["embedding_ms"] = _elapsed_ms(embedding_started)

        index_ready = self._index_semantic_layers(
            project_id,
            photo,
            analysis,
            metrics=metrics,
        )
        if not index_ready:
            self._handle_job_error(
                job,
                photo,
                RuntimeError("semantic_index_not_ready"),
                is_retryable=True,
            )
            if job.status == "failed":
                self._mark_campaign_item_outcome(job, "failed")
            metrics["error_code"] = "semantic_index_not_ready"
            metrics["processing_total_ms"] = _elapsed_ms(processing_started)
            self._record_performance_metrics(job, metrics)
            self._db.flush()
            return

        photo.status = "ai_indexed"
        photo.updated_at = datetime.now(timezone.utc)
        job.status = "success"
        job.finished_at = datetime.now(timezone.utc)
        job.updated_at = job.finished_at
        job.error_message = None
        job.parse_error = None
        job.last_error_code = None
        job.last_error_at = None
        job.locked_by = None
        job.locked_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None
        cache_started = time.perf_counter()
        self._invalidate_project_search_cache(project_id, "semantic_index_ready")
        metrics["cache_invalidate_ms"] = _elapsed_ms(cache_started)
        metrics["processing_total_ms"] = _elapsed_ms(processing_started)
        metrics["indexing_state"] = "ready"
        self._mark_campaign_item_outcome(job, "success")
        self._record_performance_metrics(job, metrics)
        self._db.flush()

    def _refresh_object_bindings(
        self,
        project_id: int,
        photo_id: int,
        *,
        photo: Optional[Photo] = None,
        analysis: Optional[PhotoAIAnalysis] = None,
    ) -> None:
        """Recompute automatic object↔person links (face or analysis side changed)."""
        try:
            if analysis is None:
                analysis = (
                    self._db.query(PhotoAIAnalysis)
                    .filter(
                        PhotoAIAnalysis.project_id == project_id,
                        PhotoAIAnalysis.photo_id == photo_id,
                    )
                    .first()
                )
            if analysis is None:
                return
            if str(getattr(analysis, "schema_version", "") or "") != PHOTO_UNDERSTANDING_SCHEMA_VERSION:
                return
            if photo is None:
                photo = (
                    self._db.query(Photo)
                    .filter(Photo.id == photo_id, Photo.project_id == project_id)
                    .first()
                )
            refresh_auto_bindings(
                self._db,
                project_id=project_id,
                photo_id=photo_id,
                analysis=analysis,
                photo=photo,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Object↔person grounding refresh failed; relation evidence stays unknown. "
                "project_id=%d photo_id=%d error=%s",
                project_id,
                photo_id,
                exc,
            )

    def _mark_job_superseded(self, job: AIJob, exc: Exception) -> None:
        """This job's result is older than what is already stored: discard it."""
        now = datetime.now(timezone.utc)
        job.status = "failed"
        job.error_message = f"{type(exc).__name__}: {exc}"[:_MAX_ERROR_LEN]
        job.parse_error = None
        job.finished_at = now
        job.updated_at = now
        job.last_error_code = "superseded_stale_analysis"
        job.last_error_at = now
        job.locked_by = None
        job.locked_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None
        logger.warning(
            "Photo %d: analysis result discarded because a newer analysis already exists.",
            job.photo_id,
        )

    # ── private: embedding job ────────────────────────────────────────────────

    def _process_embedding_job(
        self, job: AIJob, photo: Photo, project_id: int
    ) -> None:
        analysis = (
            self._db.query(PhotoAIAnalysis)
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.photo_id == photo.id,
            )
            .first()
        )
        if not analysis:
            now = datetime.now(timezone.utc)
            job.status = "failed"
            job.error_message = "No AI analysis found"
            job.last_error_code = "missing_ai_analysis"
            job.last_error_at = now
            job.locked_by = None
            job.locked_at = None
            job.heartbeat_at = None
            job.lease_expires_at = None
            job.finished_at = now
            job.updated_at = now
            self._db.flush()
            return

        try:
            embed_cfg = resolve_embedding_settings_strict(self._db, project_id)
            embed_endpoint = embed_cfg["endpoint_url"]
            embed_api_key = embed_cfg.get("api_key")
            embed_model = embed_cfg["model_name"]
            embed_timeout = embed_cfg.get("timeout_seconds")
            embed_document_prefix = embed_cfg.get("input_prefix_document")
            upsert_photo_embeddings(
                self._db,
                project_id=project_id,
                photo_id=photo.id,
                ai=analysis,
                endpoint_url=embed_endpoint,
                api_key=embed_api_key,
                model_name=embed_model,
                timeout_seconds=embed_timeout,
                photo=photo,
                input_prefix_document=embed_document_prefix,
            )
            now = datetime.now(timezone.utc)
            job.status = "success"
            job.error_message = None
            job.parse_error = None
            job.finished_at = now
            job.updated_at = now
            job.last_error_code = None
            job.last_error_at = None
            job.locked_by = None
            job.locked_at = None
            job.heartbeat_at = None
            job.lease_expires_at = None
            self._db.flush()
            self._invalidate_project_search_cache(project_id, "embedding_rebuild_completed")

        except Exception as exc:  # noqa: BLE001
            is_retryable = not isinstance(exc, EmbeddingRequestError) or exc.retryable
            self._handle_job_error(
                job,
                photo,
                exc,
                is_retryable=is_retryable,
                log_prefix="Embedding job",
            )
            self._db.flush()

    # ── private: face scan job ───────────────────────────────────────────────

    def _process_face_scan_job(
        self, job: AIJob, photo: Photo, project_id: int
    ) -> None:
        try:
            result = FaceScanService(self._db).scan_photo(project_id, photo.id)
            cluster_assignments_created = 0
            if result.faces_detected > 0:
                cluster_result = cluster_unknown_faces(
                    self._db,
                    project_id=project_id,
                    max_faces=max(result.faces_detected, 1),
                    photo_ids=[photo.id],
                )
                cluster_assignments_created = max(
                    int(getattr(cluster_result, "assignments_created", 0) or 0),
                    0,
                )
            now = datetime.now(timezone.utc)
            job.status = "success"
            job.error_message = None
            job.parse_error = None
            job.raw_model_output = (
                "face_scan_result: "
                f"faces_detected={result.faces_detected}, "
                f"review_pending={result.review_pending + cluster_assignments_created}, "
                f"auto_assigned={result.auto_assigned}, "
                f"cluster_assignments_created={cluster_assignments_created}, "
                f"failures={result.failures}"
            )
            # Face results may unlock object↔person links of a V3 analysis.
            self._refresh_object_bindings(project_id, photo.id)
            job.finished_at = now
            job.updated_at = now
            job.last_error_code = None
            job.last_error_at = None
            job.locked_by = None
            job.locked_at = None
            job.heartbeat_at = None
            job.lease_expires_at = None
            self._db.flush()
        except Exception as exc:  # noqa: BLE001
            is_retryable = not isinstance(
                exc,
                (
                    FaceScanDisabledError,
                    FaceRecognitionProviderUnavailableError,
                    FileNotFoundError,
                ),
            )
            self._handle_job_error(
                job,
                photo,
                exc,
                is_retryable=is_retryable,
                log_prefix="Face scan job",
            )
            self._db.flush()

    # ── private: error handler ────────────────────────────────────────────────

    def _handle_job_error(
        self,
        job: AIJob,
        photo: Photo,
        exc: Exception,
        *,
        is_retryable: bool | None = None,
        log_prefix: str = "Photo",
    ) -> None:
        if is_retryable is None:
            is_retryable = not isinstance(exc, VLMRequestError) or exc.retryable

        job.retry_count = (job.retry_count or 0) + 1
        error_detail = f"{type(exc).__name__}: {exc}"
        job.error_message = error_detail[:_MAX_ERROR_LEN]
        job.parse_error = error_detail[:_MAX_ERROR_LEN]
        job.finished_at = datetime.now(timezone.utc)
        job.updated_at = job.finished_at
        job.last_error_code = "retryable_error" if is_retryable else "non_retryable_error"
        job.last_error_at = job.finished_at
        job.locked_by = None
        job.locked_at = None
        job.heartbeat_at = None
        job.lease_expires_at = None

        if is_retryable and job.retry_count < global_settings.ai_max_retries:
            job.status = "queued"
            logger.warning(
                "%s %d failed (attempt %d/%d): %s — will retry.",
                log_prefix,
                photo.id,
                job.retry_count,
                global_settings.ai_max_retries,
                exc,
            )
        else:
            job.status = "failed"
            if is_retryable:
                logger.error(
                    "%s %d permanently failed after %d attempts: %s",
                    log_prefix,
                    photo.id,
                    job.retry_count,
                    exc,
                )
            else:
                logger.error(
                    "%s %d failed with a non-retryable error: %s",
                    log_prefix,
                    photo.id,
                    exc,
                )
