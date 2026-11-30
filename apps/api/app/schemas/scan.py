from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ScanFileProgressEntry(BaseModel):
    path: str
    status: str
    message: Optional[str] = None
    timestamp: str


class ScanStatus(BaseModel):
    task_id: Optional[int] = None
    running: bool
    scanned: int
    discovered_count: int = 0
    prepared_count: int = 0
    persisted_count: int = 0
    inserted: int
    updated: int
    errors: int
    skipped_unchanged: int = 0
    current_stage: Optional[str] = None
    current_path: Optional[str] = None
    queue_depth: int = 0
    last_stage_latency_ms: Optional[int] = None
    message: str
    recent_errors: list[str] = Field(default_factory=list)
    recent_files: list[ScanFileProgressEntry] = Field(default_factory=list)


class ProjectScanScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    enabled: bool
    timezone: str
    days: list[int]
    hour: int
    minute: int
    created_at: datetime
    updated_at: datetime


class ProjectScanScheduleUpdate(BaseModel):
    """Weekly scheduled-scan config: ISO weekdays (1=Mon … 7=Sun) + local time."""

    enabled: bool = False
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=100)
    days: list[int] = Field(default_factory=lambda: [1])
    hour: int = Field(default=3, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)

    @model_validator(mode="after")
    def validate_schedule(self):
        if not self.days:
            raise ValueError("days must not be empty")
        if len(set(self.days)) != len(self.days):
            raise ValueError("days must not contain duplicates")
        if any(day < 1 or day > 7 for day in self.days):
            raise ValueError("days must contain ISO weekday numbers 1 (Mon) … 7 (Sun)")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone: {self.timezone}") from exc
        return self
