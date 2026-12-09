from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..photo_understanding.pipeline import UNDERSTANDING_SCHEMA_VERSIONS
from ..photo_understanding.prompts import UNDERSTANDING_MIN_MAX_TOKENS, UNDERSTANDING_PROMPT_VARIANTS, resolve_prompt_variant

#: Relation evidence is only as good as the object↔person bindings: automatic
#: bindings cap it at "uncertain". Keep the UI label honest.
RELATION_GROUNDING_MATURITY = "实验"


class UnderstandingSettingsResponse(BaseModel):
    project_id: int
    understanding_schema_version: str
    understanding_prompt_variant: str
    available_schema_versions: List[str] = Field(default_factory=list)
    available_prompt_variants: List[str] = Field(default_factory=list)
    min_output_tokens: Dict[str, int] = Field(default_factory=dict)
    active_template_id: Optional[int] = None
    relation_grounding_maturity: str = RELATION_GROUNDING_MATURITY


class UnderstandingSettingsUpdate(BaseModel):
    """Only the fields that are sent are changed (``None`` = keep)."""

    understanding_schema_version: Optional[str] = None
    understanding_prompt_variant: Optional[str] = None

    @field_validator("understanding_schema_version")
    @classmethod
    def _schema_version_known(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if normalized not in UNDERSTANDING_SCHEMA_VERSIONS:
            raise ValueError(
                f"understanding_schema_version must be one of {', '.join(UNDERSTANDING_SCHEMA_VERSIONS)}"
            )
        return normalized

    @field_validator("understanding_prompt_variant")
    @classmethod
    def _variant_known(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return resolve_prompt_variant(value)


class SemanticIndexStatusResponse(BaseModel):
    project_id: int
    analyzed_photos: int
    analyzed_photos_v3: int
    indexed_photos: int
    documents_by_facet: Dict[str, Dict[str, int]]
    embeddings_by_status: Dict[str, int]
    ready_facets: List[str]
    document_version: str
    embedding_version_prefix: str


class EvidencePreviewRequest(BaseModel):
    """Raw QueryPlan V3 conditions (``id`` / ``kind`` / …), evaluated as-is."""

    conditions: List[Dict[str, Any]] = Field(min_length=1, max_length=16)
    limit_per_condition: int = Field(default=20, ge=1, le=100)
    evaluate_top: int = Field(default=50, ge=1, le=200)
    entity_person_ids: Dict[str, List[int]] = Field(default_factory=dict)


class EvidencePreviewResponse(BaseModel):
    project_id: int
    recall: Dict[str, Any]
    evidence: Dict[str, Dict[str, Dict[str, Any]]]
    unsupported_condition_ids: List[str] = Field(default_factory=list)


class ObjectBindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    object_id: str
    face_detection_id: int
    binding_method: str
    binding_status: str
    created_by: str
    analysis_revision: int


class ObjectBindingListResponse(BaseModel):
    project_id: int
    photo_id: int
    analysis_schema_version: str
    analysis_revision: int
    bindings: List[ObjectBindingResponse]


class ObjectBindingConfirmRequest(BaseModel):
    object_id: str = Field(min_length=1, max_length=32)
    face_detection_id: int = Field(gt=0)


__all__ = [
    "UNDERSTANDING_MIN_MAX_TOKENS",
    "UNDERSTANDING_PROMPT_VARIANTS",
    "EvidencePreviewRequest",
    "EvidencePreviewResponse",
    "ObjectBindingConfirmRequest",
    "ObjectBindingListResponse",
    "ObjectBindingResponse",
    "SemanticIndexStatusResponse",
    "UnderstandingSettingsResponse",
    "UnderstandingSettingsUpdate",
]
