from __future__ import annotations

from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import BigInteger, ForeignKey, Index, Integer, Text, TIMESTAMP, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base

_ID_TYPE = BigInteger().with_variant(Integer(), "sqlite")


class ProjectScanRootState(Base):
    """Per-project, per-library-root bookkeeping for incremental library scans.

    A row is written only after the root has been walked to completion. The
    scanner trusts the directory fingerprints recorded for the root only while
    ``fingerprint_version`` matches the current scanner version and
    ``status == 'ok'``. ``status == 'suspect'`` is sticky: it forces full walks
    until a manager resets the state or the fingerprint version changes.

    Design: Design-document/incremental-scan-design.md (section 4.1).
    """

    __tablename__ = "project_scan_root_state"
    __table_args__ = (
        sa.UniqueConstraint(
            "project_id", "root_path", name="uq_project_scan_root_state_project_root"
        ),
    )

    id: Mapped[int] = mapped_column(_ID_TYPE, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        _ID_TYPE,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Configured spelling of the library root (== project_library_paths.path).
    root_path: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint_version: Mapped[str] = mapped_column(Text, nullable=False)
    # 'ok' | 'suspect'
    status: Mapped[str] = mapped_column(Text, server_default="ok", nullable=False)
    suspect_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_scan_mode: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_scan_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # "task:<id>" of the ProjectTask that produced this state.
    last_scan_task_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_successful_scan_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    last_full_walk_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    last_dir_count: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    last_dirs_pruned: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    verify_runs_remaining: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )


class ProjectScanDirFingerprint(Base):
    """Directory ``st_mtime_ns`` captured at the last successful scan.

    Derived cache: it can be dropped and rebuilt at any time (the next scan
    then performs a full walk). ``dir_path`` uses the configured root spelling
    so it matches the ``photos.file_path`` values produced by the walk.
    """

    __tablename__ = "project_scan_dir_fingerprints"
    __table_args__ = (
        sa.UniqueConstraint(
            "project_id", "dir_path", name="uq_project_scan_dir_fp_project_dir"
        ),
        Index("ix_project_scan_dir_fp_root", "project_id", "root_path"),
    )

    id: Mapped[int] = mapped_column(_ID_TYPE, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        _ID_TYPE,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    root_path: Mapped[str] = mapped_column(Text, nullable=False)
    dir_path: Mapped[str] = mapped_column(Text, nullable=False)
    mtime_ns: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_scan_task_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
