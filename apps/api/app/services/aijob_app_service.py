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
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from ..config import settings as global_settings
from ..models.ai import AIJob, PhotoAIAnalysis
from ..models.photo import Photo
from ..services.embedding_client import EmbeddingRequestError
from ..services.embedding_service import upsert_photo_embeddings
from ..services.face_scan_service import FaceScanDisabledError, FaceScanService
from ..services.unknown_face_clustering_service import cluster_unknown_faces
from ..services.concept_normalizer import (
    attach_semantic_concepts_to_raw_result,
    normalize_concepts_from_payload,
)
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
)
from .semantic_index_service import SemanticIndexService
from ..services.vlm_client import VLMRequestError, analyze_image
from ..face.providers import FaceRecognitionProviderUnavailableError

logger = logging.getLogger(__name__)

_MAX_ERROR_LEN = 12000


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

    def _invalidate_project_search_cache(self, project_id: int, reason: str) -> None:
        bump_project_search_cache_epoch(
            self._db,
            project_id,
            reason=reason,
        )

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

    def _pick_image_path(self, photo: Photo) -> str:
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
            if Path(photo.file_path).exists():
                return photo.file_path
            raise FileNotFoundError(
                f"No accessible video for photo {photo.id}: original={photo.file_path!r}"
            )

        if photo.thumbnail_path and Path(photo.thumbnail_path).exists():
            return photo.thumbnail_path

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
            return photo.file_path

        raise FileNotFoundError(
            f"No accessible image for photo {photo.id}: "
            f"original={photo.file_path!r}, thumbnail={photo.thumbnail_path!r}"
        )

    # ── private: analysis job ─────────────────────────────────────────────────

    def _process_analysis_job(
        self, job: AIJob, photo: Photo, project_id: int
    ) -> None:
        try:
            ai_settings = resolve_project_ai_runtime_settings(self._db, project_id)
            mode = resolve_understanding_mode(self._db, project_id)
            # The revision this job starts from. Its result may only replace
            # that analysis; a newer one that lands meanwhile is kept.
            base_revision = read_analysis_revision(self._db, project_id, photo.id)
            image_path = self._pick_image_path(photo)

            if mode.is_v3:
                analysis = self._analyze_with_understanding_v3(
                    job, photo, ai_settings, mode, image_path, base_revision
                )
            else:
                analysis = self._analyze_with_legacy_prompt(
                    job, photo, project_id, ai_settings, image_path, base_revision
                )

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

            self._index_semantic_layers(project_id, photo, analysis)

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

            self._db.flush()
            self._invalidate_project_search_cache(project_id, "ai_analysis_completed")
            logger.info("Photo %d analyzed successfully.", photo.id)

        except StaleAnalysisError as exc:
            self._mark_job_superseded(job, exc)
            self._db.flush()
        except Exception as exc:  # noqa: BLE001
            self._handle_job_error(job, photo, exc)
            self._db.flush()

    def _stamp_job_request(
        self,
        job: AIJob,
        ai_settings: dict,
        *,
        template_id: Optional[int],
        max_tokens: int,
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
        max_tokens = max(int(ai_settings["max_tokens"]), UNDERSTANDING_MIN_MAX_TOKENS[mode.variant])
        self._stamp_job_request(
            job,
            ai_settings,
            template_id=template_id,
            max_tokens=max_tokens,
            extra={
                "understanding_schema_version": PHOTO_UNDERSTANDING_SCHEMA_VERSION,
                "understanding_prompt_variant": mode.variant,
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
            max_tokens=max_tokens,
            variant=mode.variant,
            template_id=template_id,
            template_version=template_version,
        )
        self._claim_service.touch_ai_job_lease(job)
        job.raw_model_output = outcome.raw_text[:_MAX_ERROR_LEN]
        job.model_params = {
            **(job.model_params or {}),
            "output_chars": outcome.output_chars,
            "duration_ms": outcome.duration_ms,
            "parse_attempts": outcome.parse_attempts,
        }
        return persist_understanding_analysis(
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

    @staticmethod
    def _project_id_of(job: AIJob) -> int:
        return int(job.project_id) if job.project_id is not None else 0

    def _index_semantic_layers(
        self, project_id: int, photo: Photo, analysis: PhotoAIAnalysis
    ) -> None:
        """Build facet documents + vectors and refresh object↔person links.

        The analysis itself is already stored: a problem here must never turn a
        successful analysis into a failed job. Vectors that could not be built
        simply stay non-ready and are retried by the index tool.
        """
        try:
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
        except EmbeddingRequestError as exc:
            logger.warning(
                "Semantic embeddings failed after analysis; they stay non-ready. "
                "project_id=%d photo_id=%d error=%s",
                project_id,
                photo.id,
                exc,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Semantic indexing failed after analysis (legacy search is unaffected). "
                "project_id=%d photo_id=%d error=%s",
                project_id,
                photo.id,
                exc,
            )

        if str(getattr(analysis, "schema_version", "") or "") == PHOTO_UNDERSTANDING_SCHEMA_VERSION:
            self._refresh_object_bindings(project_id, photo.id, photo=photo, analysis=analysis)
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
