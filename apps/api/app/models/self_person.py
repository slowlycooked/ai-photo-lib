"""Which person of a project is "me" for a given user (Search V3 ``self``)."""
from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import BigInteger, ForeignKey, Text, TIMESTAMP, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class ProjectSelfPerson(Base):
    """One row per (project, user). Keyed by username: the env bootstrap admin
    has no ``users.id`` but always has a username, and usernames are unique."""

    __tablename__ = "project_self_persons"
    __table_args__ = (
        sa.UniqueConstraint("project_id", "username", name="uq_project_self_persons_project_username"),
        sa.Index("ix_project_self_persons_person_id", "person_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(Text, nullable=False)
    person_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP, server_default=func.now(), nullable=False)
