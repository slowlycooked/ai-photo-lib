"""add project_scan_schedule_settings for scheduled library scans

Revision ID: 043_add_project_scan_schedule
Revises: 042_add_photos_file_mtime_ns
Create Date: 2026-11-04
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "043_add_project_scan_schedule"
down_revision: Union[str, None] = "042_add_photos_file_mtime_ns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_scan_schedule_settings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("timezone", sa.Text(), server_default="Asia/Shanghai", nullable=False),
        sa.Column("days", sa.JSON(), server_default="[1]", nullable=False),
        sa.Column("hour", sa.Integer(), server_default="3", nullable=False),
        sa.Column("minute", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", name="uq_project_scan_schedule_settings_project"),
    )
    op.create_index(
        "ix_project_scan_schedule_settings_project_id",
        "project_scan_schedule_settings",
        ["project_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_project_scan_schedule_settings_project_id",
        table_name="project_scan_schedule_settings",
    )
    op.drop_table("project_scan_schedule_settings")
