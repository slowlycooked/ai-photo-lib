"""project_self_persons: which person is "me" per project and user

Revision ID: 047_project_self_persons
Revises: 046_photo_understanding_v3
Create Date: 2026-12-10

Search V3 resolves the query reference "我 / self" through this table. Keyed by
username (the env bootstrap admin has no users.id). Deleting the project or the
person removes the row; nothing else references it.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "047_project_self_persons"
down_revision: Union[str, None] = "046_photo_understanding_v3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_self_persons",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.BigInteger(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("person_id", sa.BigInteger(), sa.ForeignKey("persons.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "username", name="uq_project_self_persons_project_username"),
    )
    op.create_index("ix_project_self_persons_person_id", "project_self_persons", ["person_id"])


def downgrade() -> None:
    op.drop_index("ix_project_self_persons_person_id", table_name="project_self_persons")
    op.drop_table("project_self_persons")
