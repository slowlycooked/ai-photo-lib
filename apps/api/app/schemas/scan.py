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
    # Incremental-scan reporting (Design-document/incremental-scan-design.md 7.2).
    scan_mode: Optional[str] = None
    scan_mode_reason: Optional[str] = None
    trigger: Optional[str] = None
    dirs_total: int = 0
    dirs_walked: int = 0
    dirs_pruned: int = 0
    verify_result: str = "not_run"
    scan_roots: list[dict] = Field(default_factory=list)
    current_stage: Optional[str] = None
    current_path: Optional[str] = None
    queue_depth: int = 0
    last_stage_latency_ms: Optional[int] = None
    message: str
    recent_errors: list[str] = Field(default_factory=list)
    recent_files: list[ScanFileProgressEntry] = Field(default_factory=list)


class ScanRootStateEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    root: str = Field(validation_alias="root_path")
    fingerprint_version: str
    status: str
    suspect_reason: Optional[str] = None
    last_scan_mode: Optional[str] = None
    last_scan_reason: Optional[str] = None
    last_scan_task_ref: Optional[str] = None
    last_successful_scan_at: Optional[datetime] = None
    last_full_walk_at: Optional[datetime] = None
    last_dir_count: int = 0
    last_dirs_pruned: int = 0
    verify_runs_remaining: int = 0


class ScanStateResponse(BaseModel):
    """Per-root incremental-scan baseline for a project (``GET /scan/state``)."""

    project_id: int
    fingerprint_version: str
    incremental_enabled: bool
    full_scan_interval_days: int
    roots: list[ScanRootStateEntry]


class ScanStateResetResponse(BaseModel):
    project_id: int
    deleted_rows: int


class ProjectScanScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    enabled: bool
    timezone: str
    days: list[int]
    hour: int
    minute: int
    incremental_enabled: bool
    full_scan_interval_days: int
    created_at: datetime
    updated_at: datetime


class ProjectScanScheduleUpdate(BaseModel):
    """Weekly scheduled-scan config: ISO weekdays (1=Mon … 7=Sun) + local time."""

    enabled: bool = False
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=100)
    days: list[int] = Field(default_factory=lambda: [1])
    hour: int = Field(default=3, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    # Scheduled scans run a full walk once this many days have passed since the
    # last full walk; 0 disables the periodic full walk.
    incremental_enabled: bool = True
    full_scan_interval_days: int = Field(default=7, ge=0, le=365)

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
