"""Photo Understanding V3: evidence persistence and multi-facet semantic index

Revision ID: 046_photo_understanding_v3
Revises: 045_add_project_tag_counts
Create Date: 2026-12-09

Design: Design-document/photo-understanding-v3.md

- photo_ai_analysis: schema_version, analysis_revision, semantic_payload,
  prompt_version, input_image_hash, source_file_hash, analysis_status,
  analysis_completeness.
- project_ai_settings: understanding_schema_version / understanding_prompt_variant
  (both default to the legacy behaviour, so deploying this migration changes no
  analysis output by itself).
- photos: UNIQUE (project_id, id) as the target of composite foreign keys.
- photo_semantic_documents (L2 search documents), photo_semantic_embeddings
  (L3 derived vectors, pgvector) and photo_object_person_bindings (grounding).

The change is additive: existing rows are not rewritten, the legacy
photo_embeddings index is left in place for rollback, and nothing here starts a
re-analysis. Each embedded facet gets a partial HNSW index so per-facet ANN
queries can use it; the planner must still be verified on real data.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "046_photo_understanding_v3"
down_revision: Union[str, None] = "045_add_project_tag_counts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Kept literal on purpose: a migration must not depend on application code.
_EMBEDDED_FACETS = ("global", "scene", "activity", "object", "attribute", "relation")
_VECTOR_DIMENSION = 1024


def upgrade() -> None:
    # ── 1. Composite key target for project-scoped child rows ────────────────
    op.create_unique_constraint("uq_photos_project_id_id", "photos", ["project_id", "id"])

    # ── 2. L1: analysis evidence lifecycle ───────────────────────────────────
    op.add_column(
        "photo_ai_analysis",
        sa.Column("schema_version", sa.Text(), server_default="legacy", nullable=False),
    )
    op.add_column(
        "photo_ai_analysis",
        sa.Column("analysis_revision", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "photo_ai_analysis",
        sa.Column("semantic_payload", postgresql.JSONB(), nullable=True),
    )
    op.add_column("photo_ai_analysis", sa.Column("prompt_version", sa.Text(), nullable=True))
    op.add_column("photo_ai_analysis", sa.Column("input_image_hash", sa.Text(), nullable=True))
    op.add_column("photo_ai_analysis", sa.Column("source_file_hash", sa.Text(), nullable=True))
    op.add_column(
        "photo_ai_analysis",
        sa.Column("analysis_status", sa.Text(), server_default="ready", nullable=False),
    )
    op.add_column(
        "photo_ai_analysis",
        sa.Column("analysis_completeness", postgresql.JSONB(), nullable=True),
    )

    # ── 3. Per-project V3 switches (default = legacy behaviour) ──────────────
    op.add_column(
        "project_ai_settings",
        sa.Column(
            "understanding_schema_version", sa.Text(), server_default="legacy", nullable=False
        ),
    )
    op.add_column(
        "project_ai_settings",
        sa.Column(
            "understanding_prompt_variant", sa.Text(), server_default="standard", nullable=False
        ),
    )

    # ── 4. L2: search documents ──────────────────────────────────────────────
    op.create_table(
        "photo_semantic_documents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("photo_id", sa.BigInteger(), nullable=False),
        sa.Column("facet", sa.Text(), nullable=False),
        sa.Column("document_key", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_kind", sa.Text(), server_default="legacy_analysis", nullable=False),
        sa.Column(
            "evidence_refs", postgresql.JSONB(), server_default=sa.text("'[]'"), nullable=False
        ),
        sa.Column("source_revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("document_version", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_id", "photo_id"],
            ["photos.project_id", "photos.id"],
            ondelete="CASCADE",
            name="fk_photo_semantic_documents_project_photo",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "photo_id",
            "facet",
            "document_key",
            name="uq_photo_semantic_documents_project_photo_facet_key",
        ),
        sa.UniqueConstraint("id", "project_id", name="uq_photo_semantic_documents_id_project"),
    )
    op.create_index(
        "ix_photo_semantic_documents_project_id",
        "photo_semantic_documents",
        ["project_id"],
    )
    op.create_index(
        "ix_photo_semantic_documents_project_facet",
        "photo_semantic_documents",
        ["project_id", "facet"],
    )
    op.create_index(
        "ix_photo_semantic_documents_project_photo",
        "photo_semantic_documents",
        ["project_id", "photo_id"],
    )

    # ── 5. L3: versioned per-facet vectors ───────────────────────────────────
    op.create_table(
        "photo_semantic_embeddings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("photo_id", sa.BigInteger(), nullable=False),
        sa.Column("facet", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("embedding_version", sa.Text(), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(_VECTOR_DIMENSION), nullable=True),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("embedded_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_id",
            "embedding_model",
            "embedding_version",
            name="uq_photo_semantic_embeddings_document_model_version",
        ),
    )
    op.create_index(
        "ix_photo_semantic_embeddings_project_id",
        "photo_semantic_embeddings",
        ["project_id"],
    )
    op.create_index(
        "ix_photo_semantic_embeddings_lookup",
        "photo_semantic_embeddings",
        ["project_id", "facet", "status", "embedding_model", "embedding_version"],
    )
    op.create_index(
        "ix_photo_semantic_embeddings_project_photo",
        "photo_semantic_embeddings",
        ["project_id", "photo_id"],
    )
    op.create_index(
        "ix_photo_semantic_embeddings_document",
        "photo_semantic_embeddings",
        ["document_id"],
    )
    op.create_index(
        "ix_photo_semantic_embeddings_hash_reuse",
        "photo_semantic_embeddings",
        ["project_id", "content_hash", "status"],
    )

    if op.get_bind().dialect.name == "postgresql":
        # One partial HNSW index per embedded facet: every per-facet query has
        # an equality predicate on facet, so the planner can pick its index.
        # pgvector must already be installed (migration 011).
        for facet in _EMBEDDED_FACETS:
            op.execute(
                "CREATE INDEX IF NOT EXISTS ix_pse_hnsw_{facet} "
                "ON photo_semantic_embeddings "
                "USING hnsw (embedding vector_cosine_ops) "
                "WITH (m = 16, ef_construction = 64) "
                "WHERE status = 'ready' AND facet = '{facet}'".format(facet=facet)
            )

    # ── 6. Object ↔ person grounding ────────────────────────────────────────
    op.create_table(
        "photo_object_person_bindings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("photo_id", sa.BigInteger(), nullable=False),
        sa.Column("analysis_revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("object_id", sa.Text(), nullable=False),
        sa.Column("face_detection_id", sa.BigInteger(), nullable=False),
        sa.Column("binding_method", sa.Text(), nullable=False),
        sa.Column("binding_status", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["face_detection_id"], ["face_detections.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "photo_id"],
            ["photos.project_id", "photos.id"],
            ondelete="CASCADE",
            name="fk_photo_object_person_bindings_project_photo",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "photo_id",
            "object_id",
            "face_detection_id",
            "created_by",
            name="uq_photo_object_person_bindings_object_face_creator",
        ),
    )
    op.create_index(
        "ix_photo_object_person_bindings_project_id",
        "photo_object_person_bindings",
        ["project_id"],
    )
    op.create_index(
        "ix_photo_object_person_bindings_project_photo",
        "photo_object_person_bindings",
        ["project_id", "photo_id"],
    )
    op.create_index(
        "ix_photo_object_person_bindings_face",
        "photo_object_person_bindings",
        ["face_detection_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_photo_object_person_bindings_face", table_name="photo_object_person_bindings")
    op.drop_index(
        "ix_photo_object_person_bindings_project_photo", table_name="photo_object_person_bindings"
    )
    op.drop_index(
        "ix_photo_object_person_bindings_project_id", table_name="photo_object_person_bindings"
    )
    op.drop_table("photo_object_person_bindings")

    if op.get_bind().dialect.name == "postgresql":
        for facet in _EMBEDDED_FACETS:
            op.execute("DROP INDEX IF EXISTS ix_pse_hnsw_{facet}".format(facet=facet))
    op.drop_index(
        "ix_photo_semantic_embeddings_hash_reuse", table_name="photo_semantic_embeddings"
    )
    op.drop_index("ix_photo_semantic_embeddings_document", table_name="photo_semantic_embeddings")
    op.drop_index(
        "ix_photo_semantic_embeddings_project_photo", table_name="photo_semantic_embeddings"
    )
    op.drop_index("ix_photo_semantic_embeddings_lookup", table_name="photo_semantic_embeddings")
    op.drop_index("ix_photo_semantic_embeddings_project_id", table_name="photo_semantic_embeddings")
    op.drop_table("photo_semantic_embeddings")

    op.drop_index(
        "ix_photo_semantic_documents_project_photo", table_name="photo_semantic_documents"
    )
    op.drop_index(
        "ix_photo_semantic_documents_project_facet", table_name="photo_semantic_documents"
    )
    op.drop_index("ix_photo_semantic_documents_project_id", table_name="photo_semantic_documents")
    op.drop_table("photo_semantic_documents")

    op.drop_column("project_ai_settings", "understanding_prompt_variant")
    op.drop_column("project_ai_settings", "understanding_schema_version")

    op.drop_column("photo_ai_analysis", "analysis_completeness")
    op.drop_column("photo_ai_analysis", "analysis_status")
    op.drop_column("photo_ai_analysis", "source_file_hash")
    op.drop_column("photo_ai_analysis", "input_image_hash")
    op.drop_column("photo_ai_analysis", "prompt_version")
    op.drop_column("photo_ai_analysis", "semantic_payload")
    op.drop_column("photo_ai_analysis", "analysis_revision")
    op.drop_column("photo_ai_analysis", "schema_version")

    op.drop_constraint("uq_photos_project_id_id", "photos", type_="unique")
