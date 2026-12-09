from __future__ import annotations

"""Application services behind the semantic-index and object-binding routes.

Thin transaction boundaries: reads never write, and every mutation commits or
rolls back as a whole. Nothing here starts a re-analysis or a backfill — those
are explicit operator tools.
"""

from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from ..models.ai import PhotoAIAnalysis, ProjectAISettings
from ..models.photo import Photo
from ..photo_understanding.contract import LEGACY_SCHEMA_VERSION
from ..photo_understanding.evidence import clauses_from_plan
from ..photo_understanding.grounding import (
    confirm_binding,
    delete_user_binding,
    list_bindings,
)
from ..photo_understanding.pipeline import resolve_understanding_mode
from ..photo_understanding.prompts import UNDERSTANDING_MIN_MAX_TOKENS, UNDERSTANDING_PROMPT_VARIANTS
from ..photo_understanding.retrieval import SemanticEvidenceService
from ..repositories.unit_of_work import UnitOfWork
from ..schemas.semantic_index import (
    RELATION_GROUNDING_MATURITY,
    EvidencePreviewRequest,
    ObjectBindingConfirmRequest,
    UnderstandingSettingsUpdate,
)
from ..services.project_ai_service import get_or_create_project_ai_settings
from ..services.project_embedding_settings_service import resolve_embedding_settings_strict
from ..services.semantic_index_service import SemanticIndexService


class PhotoUnderstandingNotAvailableError(RuntimeError):
    """The requested V3 operation needs something the photo/project lacks."""


class SemanticIndexAppService:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._uow = UnitOfWork(db)

    # ── understanding switches ───────────────────────────────────────────────

    def get_understanding_settings(self, project_id: int) -> Dict[str, Any]:
        mode = resolve_understanding_mode(self._db, project_id)
        return {
            "project_id": int(project_id),
            "understanding_schema_version": mode.schema_version,
            "understanding_prompt_variant": mode.variant,
            "available_schema_versions": [LEGACY_SCHEMA_VERSION, "3.0"],
            "available_prompt_variants": list(UNDERSTANDING_PROMPT_VARIANTS),
            "min_output_tokens": dict(UNDERSTANDING_MIN_MAX_TOKENS),
            "active_template_id": mode.template.id if mode.template is not None else None,
            "relation_grounding_maturity": RELATION_GROUNDING_MATURITY,
        }

    def update_understanding_settings(
        self, project_id: int, body: UnderstandingSettingsUpdate
    ) -> Dict[str, Any]:
        try:
            row = get_or_create_project_ai_settings(self._db, project_id)
            if body.understanding_schema_version is not None:
                row.understanding_schema_version = body.understanding_schema_version
            if body.understanding_prompt_variant is not None:
                row.understanding_prompt_variant = body.understanding_prompt_variant
            self._uow.commit()
            return self.get_understanding_settings(project_id)
        except Exception:
            self._uow.rollback()
            raise

    # ── status / evidence preview (read-only) ────────────────────────────────

    def get_status(self, project_id: int) -> Dict[str, Any]:
        return SemanticIndexService(self._db).get_status(project_id)

    def evidence_preview(self, project_id: int, body: EvidencePreviewRequest) -> Dict[str, Any]:
        """Run per-condition recall and evidence for raw plan conditions.

        Read-only: it embeds the condition texts and inspects the index, and
        never changes analysis, documents or vectors.
        """
        embed_cfg = resolve_embedding_settings_strict(self._db, project_id)
        clauses = clauses_from_plan({"conditions": body.conditions})
        service = SemanticEvidenceService(self._db, project_id=project_id, embed_cfg=embed_cfg)
        recall = service.recall(clauses, limit_per_condition=body.limit_per_condition)
        top = recall.candidate_ids[: body.evaluate_top]
        evidence = service.evaluate(
            top,
            clauses,
            entity_person_ids=body.entity_person_ids or None,
        )
        return {
            "project_id": int(project_id),
            "recall": recall.to_dict(),
            # JSON object keys are strings; photo ids stay integers inside.
            "evidence": {str(photo_id): conditions for photo_id, conditions in service.evidence_dicts(evidence).items()},
            "unsupported_condition_ids": list(clauses.unsupported),
        }

    # ── object ↔ person bindings (human confirmation = verified) ────────────

    def list_object_bindings(self, project_id: int, photo_id: int) -> Dict[str, Any]:
        analysis = self._v3_analysis(project_id, photo_id, required=False)
        return {
            "project_id": int(project_id),
            "photo_id": int(photo_id),
            "analysis_schema_version": str(getattr(analysis, "schema_version", LEGACY_SCHEMA_VERSION)),
            "analysis_revision": int(getattr(analysis, "analysis_revision", 0) or 0),
            "bindings": list_bindings(self._db, project_id=project_id, photo_id=photo_id),
        }

    def confirm_object_binding(
        self, project_id: int, photo_id: int, body: ObjectBindingConfirmRequest
    ) -> Dict[str, Any]:
        try:
            analysis = self._v3_analysis(project_id, photo_id, required=True)
            row = confirm_binding(
                self._db,
                project_id=project_id,
                photo_id=photo_id,
                analysis=analysis,
                object_id=body.object_id,
                face_detection_id=body.face_detection_id,
            )
            self._uow.commit()
            return {
                "id": row.id,
                "object_id": row.object_id,
                "face_detection_id": row.face_detection_id,
                "binding_method": row.binding_method,
                "binding_status": row.binding_status,
                "created_by": row.created_by,
                "analysis_revision": row.analysis_revision,
            }
        except Exception:
            self._uow.rollback()
            raise

    def delete_object_binding(self, project_id: int, photo_id: int, binding_id: int) -> bool:
        try:
            removed = delete_user_binding(
                self._db, project_id=project_id, photo_id=photo_id, binding_id=binding_id
            )
            self._uow.commit()
            return removed
        except Exception:
            self._uow.rollback()
            raise

    def _v3_analysis(
        self, project_id: int, photo_id: int, *, required: bool
    ) -> Optional[PhotoAIAnalysis]:
        photo = (
            self._db.query(Photo)
            .filter(Photo.id == photo_id, Photo.project_id == project_id, Photo.deleted_at.is_(None))
            .first()
        )
        analysis = (
            self._db.query(PhotoAIAnalysis)
            .filter(PhotoAIAnalysis.project_id == project_id, PhotoAIAnalysis.photo_id == photo_id)
            .first()
        )
        if required and (photo is None or analysis is None):
            raise PhotoUnderstandingNotAvailableError(
                "Object↔person confirmation needs an analyzed photo of this project."
            )
        return analysis
