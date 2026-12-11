"""pipeline_v31_execution_control: fair queue, fencing and campaign linkage

Revision ID: 048_pipeline_v31_execution_control
Revises: 047_project_self_persons
Create Date: 2026-12-11

The change is additive. Existing jobs keep priority 50 and generation 0 and
remain runnable. Campaign columns are nullable, so old workers can continue
while a V3.1 deployment is rolled forward.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "048_pipeline_v31_execution_control"
down_revision: Union[str, None] = "047_project_self_persons"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_jobs",
        sa.Column("priority", sa.Integer(), server_default="50", nullable=False),
    )
    op.add_column(
        "ai_jobs",
        sa.Column("claim_generation", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column("ai_jobs", sa.Column("campaign_id", sa.BigInteger(), nullable=True))
    op.add_column("ai_jobs", sa.Column("campaign_item_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_ai_jobs_campaign_id", "ai_jobs", ["campaign_id"])
    op.create_index("ix_ai_jobs_campaign_item_id", "ai_jobs", ["campaign_item_id"])

    op.create_table(
        "ai_backfill_campaigns",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("target_schema_version", sa.Text(), server_default="3.0", nullable=False),
        sa.Column("status", sa.Text(), server_default="created", nullable=False),
        sa.Column("total_photos", sa.Integer(), server_default="0", nullable=False),
        sa.Column("pipeline_version", sa.Text(), server_default="3.1", nullable=False),
        sa.Column("config_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("paused_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("completed_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_ai_backfill_campaigns_project_name"),
    )
    op.create_index(
        "ix_ai_backfill_campaigns_project_status",
        "ai_backfill_campaigns",
        ["project_id", "status"],
    )

    op.create_table(
        "ai_backfill_campaign_items",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("photo_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("last_job_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["ai_backfill_campaigns.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "photo_id"],
            ["photos.project_id", "photos.id"],
            ondelete="CASCADE",
            name="fk_ai_backfill_campaign_items_project_photo",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "photo_id", name="uq_ai_campaign_items_campaign_photo"),
    )
    op.create_index(
        "ix_ai_backfill_campaign_items_campaign_status",
        "ai_backfill_campaign_items",
        ["campaign_id", "status"],
    )
    op.create_index(
        "ix_ai_backfill_campaign_items_project_photo",
        "ai_backfill_campaign_items",
        ["project_id", "photo_id"],
    )
    op.create_foreign_key(
        "fk_ai_jobs_backfill_campaign",
        "ai_jobs",
        "ai_backfill_campaigns",
        ["campaign_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ai_jobs_backfill_campaign_item",
        "ai_jobs",
        "ai_backfill_campaign_items",
        ["campaign_item_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_ai_jobs_backfill_campaign_item", "ai_jobs", type_="foreignkey")
    op.drop_constraint("fk_ai_jobs_backfill_campaign", "ai_jobs", type_="foreignkey")
    op.drop_table("ai_backfill_campaign_items")
    op.drop_table("ai_backfill_campaigns")
    op.drop_index("ix_ai_jobs_campaign_item_id", table_name="ai_jobs")
    op.drop_index("ix_ai_jobs_campaign_id", table_name="ai_jobs")
    op.drop_column("ai_jobs", "campaign_item_id")
    op.drop_column("ai_jobs", "campaign_id")
    op.drop_column("ai_jobs", "claim_generation")
    op.drop_column("ai_jobs", "priority")
