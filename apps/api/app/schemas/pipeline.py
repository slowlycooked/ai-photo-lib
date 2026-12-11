from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PipelineStatusResponse(BaseModel):
    project_id: int
    pipeline_version: str
    analysis: Dict[str, int]
    indexing: Dict[str, Any]
    throughput: Dict[str, Optional[float]]
    total_photos: int
    remaining_photos: int
    estimated_hours_remaining: Optional[float] = None
    configuration: Dict[str, Any]


class PipelineMetricsResponse(BaseModel):
    project_id: int
    window_hours: int
    job_count: int
    success_count: int
    failed_count: int
    metrics_row_count: int
    success_rate: Optional[float]
    processing_total_ms: Dict[str, Optional[float]]
    vlm_request_ms: Dict[str, Optional[float]]
    parse_attempts: Dict[str, Optional[float]]
    prompt_tokens: Dict[str, Optional[float]]
    completion_tokens: Dict[str, Optional[float]]


class WorkerConfigurationResponse(BaseModel):
    pipeline_v31_enabled: bool
    vision_concurrency: int
    maintenance_scheduler_v2_enabled: bool
    async_semantic_index_enabled: bool
    backfill_campaign_enabled: bool
    revision_fencing_enabled: bool
    ai_input_profile: str
    index_queue_high_watermark: int
    index_queue_low_watermark: int
    heartbeat_interval_seconds: int


class BackfillCampaignResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    name: str
    scope: str
    target_schema_version: str
    status: str
    total_photos: int
    pipeline_version: str
    config_snapshot: Optional[Dict[str, Any]] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    paused_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    updated_at: datetime


class BackfillCampaignListResponse(BaseModel):
    items: List[BackfillCampaignResponse]


class BackfillCampaignCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scope: Literal["all", "legacy", "selected"] = "selected"
    photo_ids: List[int] = Field(default_factory=list)
    config_snapshot: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _selected_requires_ids(self) -> "BackfillCampaignCreateRequest":
        if self.scope == "selected" and not self.photo_ids:
            raise ValueError("photo_ids are required when scope is selected")
        return self


class BackfillCampaignStatusResponse(BaseModel):
    campaign: BackfillCampaignResponse
    item_counts: Dict[str, int]
    job_counts: Dict[str, int]


class SemanticIndexReconcileRequest(BaseModel):
    scope: Literal["missing", "changed", "failed"] = "missing"
    limit: int = Field(default=100, ge=1, le=1000)
    dry_run: bool = False


class SemanticIndexStatusResponse(BaseModel):
    project_id: int
    semantic_index: Dict[str, Any]
    pending: Dict[str, List[int]]
    pending_photo_ids: List[int]
    active_semantic_index_jobs: int
    consistency: Dict[str, Any]


class SemanticIndexReconcileResponse(BaseModel):
    project_id: int
    scope: str
    dry_run: bool
    selected_photo_ids: List[int]
    jobs_created: int
    reused_active: int
    superseded_stale: int
    skipped_stale: int
    consistency: Dict[str, Any]
