from __future__ import annotations

from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, JSON, Text, TIMESTAMP, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base

_ID_TYPE = BigInteger().with_variant(Integer(), "sqlite")


class ProjectScanScheduleSettings(Base):
    """Per-project scheduled library scan configuration.

    ``days`` stores ISO weekday numbers (1=Monday … 7=Sunday). The scheduler
    enqueues one ``library_scan`` task per local day once the wall clock has
    passed ``hour:minute`` in ``timezone`` on one of the configured weekdays.
    """

    __tablename__ = "project_scan_schedule_settings"
    __table_args__ = (
        sa.UniqueConstraint("project_id", name="uq_project_scan_schedule_settings_project"),
    )

    id: Mapped[int] = mapped_column(_ID_TYPE, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        _ID_TYPE,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false", nullable=False)
    timezone: Mapped[str] = mapped_column(
        Text, server_default="Asia/Shanghai", nullable=False
    )
    days: Mapped[list] = mapped_column(JSON, server_default="[1]", nullable=False)
    hour: Mapped[int] = mapped_column(Integer, server_default="3", nullable=False)
    minute: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
