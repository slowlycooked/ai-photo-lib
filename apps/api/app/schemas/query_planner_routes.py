"""Pydantic schemas for system query planner routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from .user import AIServiceProfileResponse


class PlannerRouteStatus(BaseModel):
    """One planner route (a ``query_planner`` AI service profile) and its health."""

    profile: AIServiceProfileResponse
    is_active: bool
    prompt_preset: str
    reachable: Optional[bool] = None
    model_listed: Optional[bool] = None
    probe_latency_ms: Optional[int] = None
    probe_detail: str = ""


class PlannerRoutesResponse(BaseModel):
    active_profile_id: Optional[int] = None
    routes: list[PlannerRouteStatus]


class PlannerRouteSwitchRequest(BaseModel):
    profile_id: int


class PlannerRouteCompareRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    project_id: int
    page_size: int = Field(default=12, ge=1, le=24)

    @field_validator("query")
    @classmethod
    def _query_is_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value


class PlannerRouteCompareItem(BaseModel):
    photo_id: int
    thumbnail_url: str
    taken_at: Optional[datetime] = None
    score: float = 0.0
    matched_tags: list[str] = Field(default_factory=list)
    evidence_level: Optional[str] = None


class PlannerRouteCompareResult(BaseModel):
    profile_id: int
    name: str
    model_name: str
    is_active: bool
    prompt_preset: str
    ok: bool
    error: Optional[str] = None
    total: Optional[int] = None
    search_ms: Optional[int] = None
    planner: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    photo_ids: list[int] = Field(default_factory=list)
    items: list[PlannerRouteCompareItem] = Field(default_factory=list)


class PlannerRouteOverlap(BaseModel):
    profile_id: int
    shared: int = 0
    unique: int = 0


class PlannerRouteCompareResponse(BaseModel):
    query: str
    project_id: int
    planner_enabled: bool
    project_route_profile_id: Optional[int] = None
    common_to_all: int = 0
    same_order: Optional[bool] = None
    overlap: list[PlannerRouteOverlap] = Field(default_factory=list)
    results: list[PlannerRouteCompareResult]
