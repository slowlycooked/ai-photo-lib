"""Scan-mode decision and fingerprint persistence for incremental library scans.

Pure decision logic plus thin persistence over ``project_scan_root_state`` and
``project_scan_dir_fingerprints``. The directory walk itself lives in
``library_walker``; ``scanner.scan_project`` orchestrates both.

Design: Design-document/incremental-scan-design.md (sections 4, 5 and 6.4).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from ..config import settings
from ..models.scan_schedule import ProjectScanScheduleSettings
from ..models.scan_state import ProjectScanDirFingerprint, ProjectScanRootState
from .thumbnail import SUPPORTED_SUFFIXES

logger = logging.getLogger(__name__)

# Bump manually when the walk/filter semantics change in a way that makes
# previously recorded directory fingerprints unsafe to trust.
SCANNER_FINGERPRINT_VERSION = 1
# NAS-generated directories that must never be walked nor fingerprinted.
EXCLUDED_DIR_NAMES = frozenset({"@eaDir", "#recycle", "#snapshot"})

REQUEST_MODE_AUTO = "auto"
REQUEST_MODE_INCREMENTAL = "incremental"
REQUEST_MODE_FULL = "full"
REQUEST_MODES = (REQUEST_MODE_AUTO, REQUEST_MODE_INCREMENTAL, REQUEST_MODE_FULL)

TRIGGER_MANUAL = "manual"
TRIGGER_SCHEDULE = "schedule"

MODE_INCREMENTAL = "incremental"
MODE_FULL = "full"
MODE_REBUILD = "rebuild"
# Full walk for processing + simulated pruning comparison (verification run).
MODE_INCREMENTAL_VERIFY = "incremental_verify"
# Heaviest first; used to summarise multi-root scans in the task status.
_MODE_WEIGHT = {
    MODE_REBUILD: 3,
    MODE_FULL: 2,
    MODE_INCREMENTAL_VERIFY: 1,
    MODE_INCREMENTAL: 0,
}
FULL_WALK_MODES = frozenset({MODE_FULL, MODE_REBUILD, MODE_INCREMENTAL_VERIFY})

REASON_REBUILD = "rebuild"
REASON_REQUESTED_FULL = "requested_full"
REASON_INCREMENTAL_DISABLED = "incremental_disabled"
REASON_NO_FINGERPRINT_STATE = "no_fingerprint_state"
REASON_FINGERPRINT_VERSION_MISMATCH = "fingerprint_version_mismatch"
REASON_INTEGRITY_SUSPECT = "integrity_suspect"
REASON_FULL_WALK_INTERVAL_ELAPSED = "full_walk_interval_elapsed"
REASON_INCREMENTAL_VERIFY = "incremental_verify"
REASON_INCREMENTAL = "incremental"

STATUS_OK = "ok"
STATUS_SUSPECT = "suspect"

VERIFY_OK = "ok"
VERIFY_DISCREPANCY = "discrepancy"
VERIFY_NOT_RUN = "not_run"


def fingerprint_version() -> str:
    """Version tag that changes automatically when the supported suffix set or
    the excluded directory names change."""
    payload = "|".join(sorted(SUPPORTED_SUFFIXES)) + "|" + ",".join(sorted(EXCLUDED_DIR_NAMES))
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:8]
    return f"{SCANNER_FINGERPRINT_VERSION}:{digest}"


@dataclass(frozen=True)
class ScanModeDecision:
    mode: str
    reason: str


@dataclass
class ScanVerifyResult:
    """Outcome of a verification run (MODE_INCREMENTAL_VERIFY)."""

    result: str = VERIFY_NOT_RUN
    # Capped list of human-readable discrepancies ("path: reason").
    discrepancies: list[str] = field(default_factory=list)
    discrepancy_count: int = 0
    simulated_pruned_dir_count: int = 0

    _DISCREPANCY_SAMPLE_LIMIT = 20

    @property
    def ok(self) -> bool:
        return self.result != VERIFY_DISCREPANCY

    def add(self, message: str) -> None:
        self.discrepancy_count += 1
        if len(self.discrepancies) < self._DISCREPANCY_SAMPLE_LIMIT:
            self.discrepancies.append(message)


def incremental_enabled_globally() -> bool:
    return bool(getattr(settings, "scan_incremental_enabled", True))


def verify_runs_default() -> int:
    return max(0, int(getattr(settings, "scan_incremental_verify_runs", 2) or 0))


def decide_scan_mode(
    *,
    requested_mode: str,
    rebuild: bool,
    trigger: str,
    root_state: Optional[ProjectScanRootState],
    incremental_enabled: bool,
    full_scan_interval_days: int,
    now: datetime,
    current_version: Optional[str] = None,
) -> ScanModeDecision:
    """Decide the walk mode for one library root (design section 5.2).

    Safety rules (no baseline, fingerprint version mismatch, suspect integrity,
    verification period) apply to every trigger; only the periodic full walk is
    limited to scheduled scans.
    """
    if rebuild:
        return ScanModeDecision(MODE_REBUILD, REASON_REBUILD)
    if requested_mode == REQUEST_MODE_FULL:
        return ScanModeDecision(MODE_FULL, REASON_REQUESTED_FULL)
    if not incremental_enabled_globally() or not incremental_enabled:
        return ScanModeDecision(MODE_FULL, REASON_INCREMENTAL_DISABLED)
    if root_state is None:
        return ScanModeDecision(MODE_FULL, REASON_NO_FINGERPRINT_STATE)
    version = current_version or fingerprint_version()
    if root_state.fingerprint_version != version:
        return ScanModeDecision(MODE_FULL, REASON_FINGERPRINT_VERSION_MISMATCH)
    if root_state.status == STATUS_SUSPECT:
        return ScanModeDecision(MODE_FULL, REASON_INTEGRITY_SUSPECT)
    if trigger == TRIGGER_SCHEDULE and _full_walk_due(
        root_state, full_scan_interval_days, now
    ):
        return ScanModeDecision(MODE_FULL, REASON_FULL_WALK_INTERVAL_ELAPSED)
    if int(root_state.verify_runs_remaining or 0) > 0:
        return ScanModeDecision(MODE_INCREMENTAL_VERIFY, REASON_INCREMENTAL_VERIFY)
    return ScanModeDecision(MODE_INCREMENTAL, REASON_INCREMENTAL)


def _full_walk_due(
    root_state: ProjectScanRootState, interval_days: int, now: datetime
) -> bool:
    interval = int(interval_days or 0)
    if interval <= 0:
        return False
    last = root_state.last_full_walk_at
    if last is None:
        return True
    return now - last >= timedelta(days=interval)


def aggregate_scan_mode(decisions: Iterable[ScanModeDecision]) -> ScanModeDecision:
    """Summarise per-root decisions: heaviest mode wins, with its reason."""
    heaviest: Optional[ScanModeDecision] = None
    for decision in decisions:
        if heaviest is None or _MODE_WEIGHT[decision.mode] > _MODE_WEIGHT[heaviest.mode]:
            heaviest = decision
    if heaviest is None:
        return ScanModeDecision(MODE_FULL, REASON_NO_FINGERPRINT_STATE)
    return heaviest


def load_project_scan_policy(db: Session, project_id: int) -> tuple[bool, int]:
    """Return (incremental_enabled, full_scan_interval_days) for a project.

    Defaults apply when the project has no schedule settings row yet.
    """
    row = (
        db.query(ProjectScanScheduleSettings)
        .filter(ProjectScanScheduleSettings.project_id == project_id)
        .first()
    )
    if row is None:
        return True, 7
    return bool(row.incremental_enabled), int(row.full_scan_interval_days or 0)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def load_root_state(
    db: Session, *, project_id: int, root_path: str
) -> Optional[ProjectScanRootState]:
    return (
        db.query(ProjectScanRootState)
        .filter(
            ProjectScanRootState.project_id == project_id,
            ProjectScanRootState.root_path == root_path,
        )
        .first()
    )


def load_dir_fingerprints(
    db: Session, *, project_id: int, root_path: str
) -> dict[str, int]:
    rows = (
        db.query(ProjectScanDirFingerprint.dir_path, ProjectScanDirFingerprint.mtime_ns)
        .filter(
            ProjectScanDirFingerprint.project_id == project_id,
            ProjectScanDirFingerprint.root_path == root_path,
        )
        .all()
    )
    return {dir_path: int(mtime_ns) for dir_path, mtime_ns in rows}


def commit_root_scan_result(
    db: Session,
    *,
    project_id: int,
    root_path: str,
    decision: ScanModeDecision,
    fingerprints: dict[str, int],
    visited_dirs: Optional[set[str]] = None,
    dir_count: int = 0,
    dirs_pruned: int,
    scan_task_ref: Optional[str],
    now: datetime,
    verify: Optional[ScanVerifyResult] = None,
) -> ProjectScanRootState:
    """Replace the root's fingerprints and update its state after a completed walk.

    Does not commit; the caller commits once the root's photo writes are
    durable. ``fingerprints`` holds the stable directories re-recorded this
    run; ``visited_dirs`` every directory walked or pruned this run (visited
    directories that were not re-recorded keep their previous fingerprint).
    Fingerprints for directories no longer visited are removed.
    """
    version = fingerprint_version()

    existing_rows = (
        db.query(ProjectScanDirFingerprint)
        .filter(
            ProjectScanDirFingerprint.project_id == project_id,
            ProjectScanDirFingerprint.root_path == root_path,
        )
        .all()
    )
    by_dir = {row.dir_path: row for row in existing_rows}
    if visited_dirs is None:
        visited_dirs = set(fingerprints)
    for dir_path, row in by_dir.items():
        if dir_path not in fingerprints and dir_path not in visited_dirs:
            db.delete(row)
    for dir_path, mtime_ns in fingerprints.items():
        row = by_dir.get(dir_path)
        if row is None:
            db.add(
                ProjectScanDirFingerprint(
                    project_id=project_id,
                    root_path=root_path,
                    dir_path=dir_path,
                    mtime_ns=int(mtime_ns),
                    last_scan_task_ref=scan_task_ref,
                    updated_at=now,
                )
            )
            continue
        row.mtime_ns = int(mtime_ns)
        row.last_scan_task_ref = scan_task_ref
        row.updated_at = now

    state = load_root_state(db, project_id=project_id, root_path=root_path)
    if state is None:
        state = ProjectScanRootState(
            project_id=project_id,
            root_path=root_path,
            created_at=now,
        )
        db.add(state)

    version_changed = state.fingerprint_version != version if state.id is not None else True
    if version_changed:
        # A new fingerprint version rebuilds the baseline from scratch, which
        # also clears a previous integrity suspicion.
        state.status = STATUS_OK
        state.suspect_reason = None

    verify_discrepancy = verify is not None and not verify.ok
    if verify_discrepancy:
        state.status = STATUS_SUSPECT
        state.suspect_reason = verify.discrepancies[0] if verify.discrepancies else "verify discrepancy"

    state.fingerprint_version = version
    state.last_scan_mode = decision.mode
    state.last_scan_reason = decision.reason
    state.last_scan_task_ref = scan_task_ref
    state.last_successful_scan_at = now
    state.last_dir_count = int(dir_count)
    state.last_dirs_pruned = int(dirs_pruned)
    state.updated_at = now
    if decision.mode in FULL_WALK_MODES:
        state.last_full_walk_at = now

    remaining = int(state.verify_runs_remaining or 0)
    if version_changed:
        # A fresh baseline (new root or new fingerprint version) is verified by
        # the next verify_runs_default() full walks.
        remaining = verify_runs_default()
    elif decision.mode == MODE_INCREMENTAL_VERIFY and verify is not None and verify.ok:
        remaining = max(0, remaining - 1)
    state.verify_runs_remaining = remaining

    db.flush()
    return state


def delete_root_scan_state(db: Session, *, project_id: int, root_path: str) -> int:
    """Forget everything recorded for one root (the next walk becomes a full walk)."""
    deleted = (
        db.query(ProjectScanDirFingerprint)
        .filter(
            ProjectScanDirFingerprint.project_id == project_id,
            ProjectScanDirFingerprint.root_path == root_path,
        )
        .delete(synchronize_session=False)
    )
    deleted += (
        db.query(ProjectScanRootState)
        .filter(
            ProjectScanRootState.project_id == project_id,
            ProjectScanRootState.root_path == root_path,
        )
        .delete(synchronize_session=False)
    )
    return int(deleted)


def reset_project_scan_state(db: Session, *, project_id: int) -> int:
    """Drop all scan fingerprints/state for a project and commit."""
    deleted = (
        db.query(ProjectScanDirFingerprint)
        .filter(ProjectScanDirFingerprint.project_id == project_id)
        .delete(synchronize_session=False)
    )
    deleted += (
        db.query(ProjectScanRootState)
        .filter(ProjectScanRootState.project_id == project_id)
        .delete(synchronize_session=False)
    )
    db.commit()
    return int(deleted)


def prune_stale_root_states(
    db: Session, *, project_id: int, current_roots: Iterable[str]
) -> int:
    """Remove state for library roots that are no longer configured."""
    keep = set(current_roots)
    stale = (
        db.query(ProjectScanRootState)
        .filter(ProjectScanRootState.project_id == project_id)
        .all()
    )
    removed = 0
    for state in stale:
        if state.root_path not in keep:
            removed += delete_root_scan_state(
                db, project_id=project_id, root_path=state.root_path
            )
    return removed


def describe_project_scan_state(db: Session, *, project_id: int) -> dict:
    """Payload for ``GET /projects/{id}/scan/state``."""
    incremental_enabled, full_scan_interval_days = load_project_scan_policy(db, project_id)
    roots = (
        db.query(ProjectScanRootState)
        .filter(ProjectScanRootState.project_id == project_id)
        .order_by(ProjectScanRootState.root_path.asc())
        .all()
    )
    return {
        "project_id": project_id,
        "fingerprint_version": fingerprint_version(),
        "incremental_enabled": incremental_enabled and incremental_enabled_globally(),
        "full_scan_interval_days": full_scan_interval_days,
        "roots": roots,
    }
