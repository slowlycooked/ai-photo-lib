"""Schema-level guarantees for Photo Understanding V3 (Phase 3 / Phase 5).

The migration is rendered offline against the PostgreSQL dialect (no database
connection) and the ORM models are created on SQLite, so model ↔ migration
parity is checked without touching the production database.
"""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from alembic.config import Config
from sqlalchemy import create_engine, inspect

import v3_test_db  # noqa: F401 — registers the SQLite ARRAY DDL hook

from app.database import Base
from app.models import ai as ai_models
from app.models import derivative as _derivative_models  # noqa: F401 — registers FK targets
from app.models import face as face_models  # noqa: F401
from app.models import folder as _folder_models  # noqa: F401
from app.models import photo as photo_models
from app.models import project as project_models  # noqa: F401
from app.models import project_task as _task_models  # noqa: F401
from app.models import scan_schedule as _scan_schedule_models  # noqa: F401
from app.models import semantic_index as semantic_models
from app.models import user as _user_models  # noqa: F401
from app.services.startup_schema_service import (
    REQUIRED_COLUMNS,
    REQUIRED_INDEXES,
    REQUIRED_TABLES,
    VECTOR_DIMENSIONS,
    collect_startup_schema_issues,
)

_API_ROOT = Path(__file__).resolve().parents[1]
_MIGRATION_PATH = _API_ROOT / "alembic" / "versions" / "046_photo_understanding_v3.py"
_V31_MIGRATION_PATH = _API_ROOT / "alembic" / "versions" / "048_pipeline_v31_execution_control.py"

_V3_TABLES = ("photo_semantic_documents", "photo_semantic_embeddings", "photo_object_person_bindings")
_ANALYSIS_V3_COLUMNS = (
    "schema_version",
    "analysis_revision",
    "semantic_payload",
    "prompt_version",
    "input_image_hash",
    "source_file_hash",
    "analysis_status",
    "analysis_completeness",
)
_EMBEDDED_FACETS = ("global", "scene", "activity", "object", "attribute", "relation")


def _load_migration():
    spec = importlib.util.spec_from_file_location("migration_046_photo_understanding_v3", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _render(module, direction: str) -> str:
    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buffer},
    )
    with Operations.context(context):
        getattr(module, direction)()
    return buffer.getvalue()


@pytest.fixture(scope="module")
def migration():
    return _load_migration()


@pytest.fixture(scope="module")
def upgrade_sql(migration) -> str:
    return _render(migration, "upgrade")


@pytest.fixture(scope="module")
def downgrade_sql(migration) -> str:
    return _render(migration, "downgrade")


def test_migration_is_the_single_head_chained_after_046() -> None:
    config = Config(str(_API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_API_ROOT / "alembic"))
    script = ScriptDirectory.from_config(config)

    assert script.get_heads() == ["048_pipeline_v31_execution_control"]
    assert script.get_revision("047_project_self_persons").down_revision == "046_photo_understanding_v3"
    assert (
        script.get_revision("048_pipeline_v31_execution_control").down_revision
        == "047_project_self_persons"
    )
    assert script.get_revision("046_photo_understanding_v3").down_revision == "045_add_project_tag_counts"


def test_v31_upgrade_is_additive_and_has_a_downgrade() -> None:
    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buffer},
    )
    spec = importlib.util.spec_from_file_location(
        "migration_048_pipeline_v31_execution_control",
        _V31_MIGRATION_PATH,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(context):
        module.upgrade()
    upgrade_sql = buffer.getvalue()
    assert "CREATE TABLE ai_backfill_campaigns" in upgrade_sql
    assert "CREATE TABLE ai_backfill_campaign_items" in upgrade_sql
    assert "ALTER TABLE ai_jobs ADD COLUMN claim_generation" in upgrade_sql
    assert "ALTER TABLE ai_jobs ADD COLUMN priority" in upgrade_sql
    buffer.seek(0)
    buffer.truncate(0)
    with Operations.context(context):
        module.downgrade()
    downgrade_sql = buffer.getvalue()
    assert "DROP TABLE ai_backfill_campaign_items" in downgrade_sql
    assert "ALTER TABLE ai_jobs DROP COLUMN claim_generation" in downgrade_sql


def test_upgrade_adds_analysis_lifecycle_columns(upgrade_sql: str) -> None:
    for column in _ANALYSIS_V3_COLUMNS:
        assert f"ALTER TABLE photo_ai_analysis ADD COLUMN {column}" in upgrade_sql, column
    assert "ALTER TABLE photo_ai_analysis ADD COLUMN semantic_payload JSONB" in upgrade_sql
    assert "ALTER TABLE photo_ai_analysis ADD COLUMN analysis_completeness JSONB" in upgrade_sql


def test_upgrade_defaults_projects_to_the_legacy_behaviour(upgrade_sql: str) -> None:
    assert "understanding_schema_version TEXT DEFAULT 'legacy' NOT NULL" in upgrade_sql
    assert "understanding_prompt_variant TEXT DEFAULT 'standard' NOT NULL" in upgrade_sql
    assert "schema_version TEXT DEFAULT 'legacy' NOT NULL" in upgrade_sql


def test_upgrade_creates_the_three_v3_tables_with_vector_column(upgrade_sql: str) -> None:
    for table in _V3_TABLES:
        assert f"CREATE TABLE {table}" in upgrade_sql, table
    assert "embedding VECTOR(1024)" in upgrade_sql
    assert "evidence_refs JSONB DEFAULT '[]' NOT NULL" in upgrade_sql


def test_upgrade_enforces_project_isolation_and_cascade(upgrade_sql: str) -> None:
    assert "ALTER TABLE photos ADD CONSTRAINT uq_photos_project_id_id UNIQUE (project_id, id)" in upgrade_sql
    for name in (
        "fk_photo_semantic_documents_project_photo",
        "fk_photo_semantic_embeddings_document_project",
        "fk_photo_semantic_embeddings_project_photo",
        "fk_photo_object_person_bindings_project_photo",
    ):
        assert name in upgrade_sql, name
    # Every photo-scoped child row is removed with its photo.
    assert upgrade_sql.count("ON DELETE CASCADE") >= 8
    assert "uq_photo_semantic_documents_project_photo_facet_key" in upgrade_sql
    assert "uq_photo_semantic_embeddings_document_model_version" in upgrade_sql


def test_upgrade_creates_one_partial_hnsw_index_per_embedded_facet(upgrade_sql: str) -> None:
    for facet in _EMBEDDED_FACETS:
        assert f"ix_pse_hnsw_{facet}" in upgrade_sql, facet
        assert f"WHERE status = 'ready' AND facet = '{facet}'" in upgrade_sql, facet
    assert upgrade_sql.count("USING hnsw (embedding vector_cosine_ops)") == len(_EMBEDDED_FACETS)
    assert "ix_pse_hnsw_ocr" not in upgrade_sql  # OCR keeps the existing retrieval path


def test_upgrade_never_rewrites_existing_rows(upgrade_sql: str) -> None:
    forbidden = ("DROP TABLE photo_embeddings", "DROP INDEX IF EXISTS ix_photo_embeddings", "DELETE FROM", "UPDATE photos SET")
    for statement in forbidden:
        assert statement not in upgrade_sql, statement


def test_downgrade_restores_the_previous_schema(downgrade_sql: str) -> None:
    for table in _V3_TABLES:
        assert f"DROP TABLE {table}" in downgrade_sql, table
    for column in _ANALYSIS_V3_COLUMNS:
        assert f"ALTER TABLE photo_ai_analysis DROP COLUMN {column}" in downgrade_sql, column
    assert "ALTER TABLE project_ai_settings DROP COLUMN understanding_schema_version" in downgrade_sql
    assert "ALTER TABLE photos DROP CONSTRAINT uq_photos_project_id_id" in downgrade_sql
    assert "DROP INDEX IF EXISTS ix_pse_hnsw_activity" in downgrade_sql


def _engine_with_v3_tables(include_v3: bool = True):
    engine = create_engine("sqlite://")
    tables = [
        project_models.Project.__table__,
        photo_models.Photo.__table__,
        ai_models.PhotoAIAnalysis.__table__,
        ai_models.ProjectAISettings.__table__,
        ai_models.ProjectPromptTemplate.__table__,
    ]
    if include_v3:
        tables += [
            semantic_models.PhotoSemanticDocument.__table__,
            semantic_models.PhotoSemanticEmbedding.__table__,
            semantic_models.PhotoObjectPersonBinding.__table__,
        ]
    Base.metadata.create_all(engine, tables=tables)
    return engine


def test_models_create_on_sqlite_with_the_migrated_columns() -> None:
    engine = _engine_with_v3_tables()
    inspector = inspect(engine)

    analysis_columns = {column["name"] for column in inspector.get_columns("photo_ai_analysis")}
    assert set(_ANALYSIS_V3_COLUMNS) <= analysis_columns
    settings_columns = {column["name"] for column in inspector.get_columns("project_ai_settings")}
    assert {"understanding_schema_version", "understanding_prompt_variant"} <= settings_columns
    document_columns = {column["name"] for column in inspector.get_columns("photo_semantic_documents")}
    assert set(REQUIRED_COLUMNS["photo_semantic_documents"]) <= document_columns
    embedding_columns = {column["name"] for column in inspector.get_columns("photo_semantic_embeddings")}
    assert set(REQUIRED_COLUMNS["photo_semantic_embeddings"]) <= embedding_columns
    binding_columns = {column["name"] for column in inspector.get_columns("photo_object_person_bindings")}
    assert set(REQUIRED_COLUMNS["photo_object_person_bindings"]) <= binding_columns

    document_indexes = {index["name"] for index in inspector.get_indexes("photo_semantic_documents")}
    assert "ix_photo_semantic_documents_project_facet" in document_indexes

    unique_constraints = {
        constraint["name"] for constraint in inspector.get_unique_constraints("photos")
    }
    assert "uq_photos_project_id_id" in unique_constraints
    # The composite FK target must be unique, or PostgreSQL would reject it.
    targets = {
        tuple(element.target_fullname for element in constraint.elements)
        for constraint in semantic_models.PhotoSemanticDocument.__table__.foreign_key_constraints
    }
    assert ("photos.project_id", "photos.id") in targets


def test_composite_foreign_keys_are_declared_on_the_models() -> None:
    expected = {
        ("photo_semantic_documents", ("project_id", "photo_id")): ("photos.project_id", "photos.id"),
        (
            "photo_semantic_embeddings",
            ("document_id", "project_id"),
        ): ("photo_semantic_documents.id", "photo_semantic_documents.project_id"),
        ("photo_semantic_embeddings", ("project_id", "photo_id")): ("photos.project_id", "photos.id"),
        ("photo_object_person_bindings", ("project_id", "photo_id")): ("photos.project_id", "photos.id"),
    }

    for (table_name, columns), targets in expected.items():
        table = Base.metadata.tables[table_name]
        matches = [
            constraint
            for constraint in table.foreign_key_constraints
            if tuple(constraint.columns.keys()) == columns
        ]
        assert matches, (table_name, columns)
        for constraint in matches:
            assert tuple(element.target_fullname for element in constraint.elements) == targets
            assert constraint.ondelete == "CASCADE"


def test_startup_schema_gate_knows_the_v3_objects() -> None:
    assert set(_V3_TABLES) <= set(REQUIRED_TABLES)
    assert set(_ANALYSIS_V3_COLUMNS) <= set(REQUIRED_COLUMNS["photo_ai_analysis"])
    assert "ix_photo_semantic_documents_project_facet" in REQUIRED_INDEXES["photo_semantic_documents"]
    assert VECTOR_DIMENSIONS["photo_semantic_embeddings"]["embedding"] == 1024


def test_startup_schema_reports_missing_v3_objects_instead_of_passing_silently() -> None:
    engine = _engine_with_v3_tables(include_v3=False)
    issues = collect_startup_schema_issues(engine)
    joined = "; ".join(issues)

    assert "photo_semantic_documents" in joined
    assert "photo_semantic_embeddings" in joined
    assert "photo_object_person_bindings" in joined
    # Columns that the model does define must not be reported as missing.
    assert "photo_ai_analysis.schema_version" not in joined
    assert "project_ai_settings.understanding_schema_version" not in joined
