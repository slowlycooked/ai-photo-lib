from __future__ import annotations

from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import BigInteger, ForeignKey, Integer, TIMESTAMP, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base

# ``tag`` is ordered with the "C" collation so that the top-N index and any
# fallback sort compare bytes instead of going through ICU/glibc strcoll for
# every tie (counts are small integers, so ties dominate). Equality semantics
# are unchanged (both collations are deterministic). SQLite has no "C"
# collation, so tests get the plain type there.
_TAG_TEXT_TYPE = Text(collation="C").with_variant(Text(), "sqlite")


class ProjectTagCount(Base):
    """Precomputed per-category tag counts for a project.

    Rows are derived data: they are fully rebuildable from ``photo_ai_analysis``
    joined against non-deleted ``photos``. Never update them from application
    code; use ``project_tag_counts_service.rebuild_project_tag_counts`` so the
    state row and the counts stay consistent.
    """

    __tablename__ = "project_tag_counts"
    __table_args__ = (
        sa.PrimaryKeyConstraint("project_id", "category", "tag", name="pk_project_tag_counts"),
        sa.Index(
            "ix_project_tag_counts_top",
            "project_id",
            "category",
            sa.desc("cnt"),
            "tag",
        ),
    )

    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(Text, nullable=False)
    tag: Mapped[str] = mapped_column(_TAG_TEXT_TYPE, nullable=False)
    cnt: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ProjectTagCountState(Base):
    """Rebuild bookkeeping for one project's tag counts.

    ``dirty_epoch`` is incremented by database triggers whenever ``photos`` or
    ``photo_ai_analysis`` change for the project (any write path: AI analysis,
    quarantine move/restore, cleanup, scan). ``built_epoch`` is the
    ``dirty_epoch`` value that the current ``project_tag_counts`` rows reflect.
    The counts are stale whenever the two differ.
    """

    __tablename__ = "project_tag_count_state"

    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    dirty_epoch: Mapped[int] = mapped_column(
        BigInteger, server_default="0", nullable=False
    )
    built_epoch: Mapped[int] = mapped_column(
        BigInteger, server_default="-1", nullable=False
    )
    built_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    built_duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    built_row_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
