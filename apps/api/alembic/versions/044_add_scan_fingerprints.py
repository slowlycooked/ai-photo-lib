"""add scan fingerprints for incremental library scans

Revision ID: 044_add_scan_fingerprints
Revises: 043_add_project_scan_schedule
Create Date: 2026-11-30

Design: Design-document/incremental-scan-design.md (section 4).

- project_scan_root_state: per project + library root, written only after the
  root has been walked to completion; carries the fingerprint version, the
  sticky 'suspect' integrity flag and the last full-walk timestamp.
- project_scan_dir_fingerprints: directory st_mtime_ns captured at the last
  successful scan (derived cache; dropping it only forces a full walk).
- project_scan_schedule_settings: incremental_enabled / full_scan_interval_days.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "044_add_scan_fingerprints"
down_revision: Union[str, None] = "043_add_project_scan_schedule"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_scan_dir_fingerprints",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("dir_path", sa.Text(), nullable=False),
        sa.Column("mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("last_scan_task_ref", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "dir_path", name="uq_project_scan_dir_fp_project_dir"
        ),
    )
    op.create_index(
        "ix_project_scan_dir_fp_root",
        "project_scan_dir_fingerprints",
        ["project_id", "root_path"],
        unique=False,
    )

    op.create_table(
        "project_scan_root_state",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("fingerprint_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="ok", nullable=False),
        sa.Column("suspect_reason", sa.Text(), nullable=True),
        sa.Column("last_scan_mode", sa.Text(), nullable=True),
        sa.Column("last_scan_reason", sa.Text(), nullable=True),
        sa.Column("last_scan_task_ref", sa.Text(), nullable=True),
        sa.Column("last_successful_scan_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("last_full_walk_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("last_dir_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_dirs_pruned", sa.Integer(), server_default="0", nullable=False),
        sa.Column("verify_runs_remaining", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "root_path", name="uq_project_scan_root_state_project_root"
        ),
    )
    op.create_index(
        "ix_project_scan_root_state_project_id",
        "project_scan_root_state",
        ["project_id"],
        unique=False,
    )

    op.add_column(
        "project_scan_schedule_settings",
        sa.Column("incremental_enabled", sa.Boolean(), server_default="true", nullable=False),
    )
    op.add_column(
        "project_scan_schedule_settings",
        sa.Column("full_scan_interval_days", sa.Integer(), server_default="7", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("project_scan_schedule_settings", "full_scan_interval_days")
    op.drop_column("project_scan_schedule_settings", "incremental_enabled")
    op.drop_index("ix_project_scan_root_state_project_id", table_name="project_scan_root_state")
    op.drop_table("project_scan_root_state")
    op.drop_index("ix_project_scan_dir_fp_root", table_name="project_scan_dir_fingerprints")
    op.drop_table("project_scan_dir_fingerprints")
