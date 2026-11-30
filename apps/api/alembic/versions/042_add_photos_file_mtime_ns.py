"""add photos.file_mtime_ns for incremental scan skip

Revision ID: 042_add_photos_file_mtime_ns
Revises: 041_add_project_library_paths
Create Date: 2026-11-04
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "042_add_photos_file_mtime_ns"
down_revision: Union[str, None] = "041_add_project_library_paths"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "photos",
        sa.Column("file_mtime_ns", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("photos", "file_mtime_ns")
