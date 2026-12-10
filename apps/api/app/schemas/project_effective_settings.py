"""Pydantic schemas for read-only effective project settings."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, SerializerFunctionWrapHandler, model_serializer


class _CompactModel(BaseModel):
    """Leave out optional keys that carry no value.

    ``value`` and ``model_id`` are the exceptions: both stay explicit, so a
    parameter without a value reads as ``null`` and a real ``0`` or ``false``
    is never confused with one that is absent.
    """

    @model_serializer(mode="wrap")
    def _without_empty_optionals(self, handler: SerializerFunctionWrapHandler) -> Dict[str, Any]:
        data = handler(self)
        return {
            key: value
            for key, value in data.items()
            if key in ("value", "model_id") or value is not None
        }


class EffectiveSettingValue(BaseModel):
    value: Any
    source: str


class EffectiveParameter(_CompactModel):
    """One readable parameter of a capability.

    ``value`` keeps its type: ``0`` and ``false`` are real values. Only
    ``None`` means the value was not provided, and then ``missing_reason``
    says why.
    """

    key: str
    label: str
    value: Optional[Any] = None
    unit: str = ""
    source: Optional[str] = None
    detail: Optional[str] = None
    missing_reason: Optional[str] = None


class EffectiveIssue(_CompactModel):
    code: str
    message: str


class EffectiveProjectRef(_CompactModel):
    id: int
    name: str


class CapabilitySnapshot(_CompactModel):
    """The model a capability runs with, where each value comes from, and how
    the read went (``configured`` / ``not_configured`` / ``no_data`` / ``error``)."""

    capability: str
    label: str
    status: str
    status_label: str
    model_id: Optional[str] = None
    provider: Optional[str] = None
    endpoint: Optional[str] = None
    source: Optional[str] = None
    source_label: Optional[str] = None
    source_detail: Optional[str] = None
    parameters: List[EffectiveParameter] = []
    issues: List[EffectiveIssue] = []
    notes: List[str] = []
    extra: Dict[str, Any] = {}


class ProjectEffectiveSettingsResponse(BaseModel):
    # Older per-field view, kept for backward compatibility (credentials removed).
    search: Dict[str, EffectiveSettingValue]
    ai: Dict[str, Dict[str, EffectiveSettingValue]] = {}
    # Read-only model snapshot for the settings page.
    snapshot_version: int
    generated_at: datetime
    project: Optional[EffectiveProjectRef] = None
    capabilities: List[CapabilitySnapshot] = []
    warnings: List[str] = []


class AIServiceSummary(_CompactModel):
    """A system AI service without its credentials."""

    id: int
    name: str
    capability: str
    capability_label: str
    provider: str
    model_id: str
    endpoint: Optional[str] = None
    timeout_seconds: int
    prompt_preset: Optional[str] = None
    enabled: bool
    is_default: bool
    visible_to_projects: bool
    has_api_key: bool


class AIModelDefaultsResponse(_CompactModel):
    """What an unconfigured project inherits from the system."""

    snapshot_version: int
    generated_at: datetime
    capabilities: List[CapabilitySnapshot]
    ai_services: List[AIServiceSummary]
    planner_route: Optional[Dict[str, Any]] = None
