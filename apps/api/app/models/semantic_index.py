from __future__ import annotations

"""Semantic index tables — the derived search layer of Photo Understanding V3.

Three layers are kept apart (design doc sections 5 and 8):

* L1 source of truth: ``photo_ai_analysis`` (+ face tables) — model output,
  revisions and human corrections.
* L2 search documents: ``photo_semantic_documents`` — deterministic text built
  from L1 evidence, rebuildable at any time.
* L3 derived index: ``photo_semantic_embeddings`` — one versioned vector per
  document and embedding model; never a source of truth.

Every row is project-scoped and tied to its photo through a composite foreign
key, so a row can never point at a photo of another project and is removed
with the photo.
"""
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    ForeignKey,
    Integer,
    Text,
    TIMESTAMP,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..constants.embedding import DB_EMBEDDING_DIMENSION
from ..database import Base

#: JSONB on PostgreSQL, plain JSON elsewhere (tests run on SQLite).
JSONBColumn = JSON().with_variant(JSONB(), "postgresql")

_EMBEDDING_PENDING = "pending"


class PhotoSemanticDocument(Base):
    """L2: one searchable document for one photo and one facet."""

    __tablename__ = "photo_semantic_documents"
    __table_args__ = (
        sa.UniqueConstraint(
            "project_id",
            "photo_id",
            "facet",
            "document_key",
            name="uq_photo_semantic_documents_project_photo_facet_key",
        ),
        # Composite key target for photo_semantic_embeddings.
        sa.UniqueConstraint("id", "project_id", name="uq_photo_semantic_documents_id_project"),
        sa.ForeignKeyConstraint(
            ["project_id", "photo_id"],
            ["photos.project_id", "photos.id"],
            ondelete="CASCADE",
            name="fk_photo_semantic_documents_project_photo",
        ),
        sa.Index("ix_photo_semantic_documents_project_facet", "project_id", "facet"),
        sa.Index("ix_photo_semantic_documents_project_photo", "project_id", "photo_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    facet: Mapped[str] = mapped_column(Text, nullable=False)
    document_key: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # photo_understanding_v3 | legacy_analysis
    source_kind: Mapped[str] = mapped_column(
        Text, server_default="legacy_analysis", nullable=False
    )
    evidence_refs: Mapped[list] = mapped_column(
        JSONBColumn, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    # analysis_revision of the analysis row this document was built from.
    source_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    document_version: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )


class PhotoSemanticEmbedding(Base):
    """L3: one versioned vector per (document, embedding model, version).

    A different model or embedding input version produces new rows instead of
    overwriting old ones, so vector spaces never mix and a rollback keeps the
    previous rows. Only ``status = 'ready'`` rows may enter search.
    """

    __tablename__ = "photo_semantic_embeddings"
    __table_args__ = (
        sa.UniqueConstraint(
            "document_id",
            "embedding_model",
            "embedding_version",
            name="uq_photo_semantic_embeddings_document_model_version",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "project_id"],
            ["photo_semantic_documents.id", "photo_semantic_documents.project_id"],
            ondelete="CASCADE",
            name="fk_photo_semantic_embeddings_document_project",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "photo_id"],
            ["photos.project_id", "photos.id"],
            ondelete="CASCADE",
            name="fk_photo_semantic_embeddings_project_photo",
        ),
        sa.Index(
            "ix_photo_semantic_embeddings_lookup",
            "project_id",
            "facet",
            "status",
            "embedding_model",
            "embedding_version",
        ),
        sa.Index("ix_photo_semantic_embeddings_project_photo", "project_id", "photo_id"),
        sa.Index("ix_photo_semantic_embeddings_document", "document_id"),
        sa.Index(
            "ix_photo_semantic_embeddings_hash_reuse",
            "project_id",
            "content_hash",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Denormalized from the document so retrieval never needs a join.
    facet: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_version: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[Optional[list]] = mapped_column(
        Vector(DB_EMBEDDING_DIMENSION), nullable=True
    )
    # pending | ready | failed | stale
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default=_EMBEDDING_PENDING, server_default=_EMBEDDING_PENDING
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    embedded_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )


class PhotoObjectPersonBinding(Base):
    """Links a visual object (``o1``…) of one analysis revision to a face.

    ``verified`` rows come only from a human confirmation; automatic rows are
    at most ``probable``. A binding belongs to one ``analysis_revision``: after
    a re-analysis the local object ids may mean something else, so older user
    rows stop counting as verified evidence until re-confirmed.
    """

    __tablename__ = "photo_object_person_bindings"
    __table_args__ = (
        sa.UniqueConstraint(
            "project_id",
            "photo_id",
            "object_id",
            "face_detection_id",
            "created_by",
            name="uq_photo_object_person_bindings_object_face_creator",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "photo_id"],
            ["photos.project_id", "photos.id"],
            ondelete="CASCADE",
            name="fk_photo_object_person_bindings_project_photo",
        ),
        sa.Index("ix_photo_object_person_bindings_project_photo", "project_id", "photo_id"),
        sa.Index("ix_photo_object_person_bindings_face", "face_detection_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    analysis_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    object_id: Mapped[str] = mapped_column(Text, nullable=False)
    face_detection_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("face_detections.id", ondelete="CASCADE"), nullable=False
    )
    binding_method: Mapped[str] = mapped_column(Text, nullable=False)
    # verified | probable | stale
    binding_status: Mapped[str] = mapped_column(Text, nullable=False)
    # auto | user
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
