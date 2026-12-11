"""Shared SQLite setup for Photo Understanding V3 tests.

The production database is PostgreSQL + pgvector. These tests never touch it:
they create the real ORM tables on an in-memory SQLite database. ``ARRAY`` has
no SQLite equivalent, so it is rendered as JSON text here only; list handling
is irrelevant to the behaviour under test (documents, embeddings, bindings).
"""
from __future__ import annotations

import json

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from app.database import Base
from app.models import ai as ai_models
from app.models import app_settings as app_settings_models
from app.models import derivative as derivative_models
from app.models import face as face_models  # noqa: F401 — registers face_detections
from app.models import folder as _folder_models  # noqa: F401
from app.models import photo as photo_models
from app.models import project_task as project_task_models
from app.models import project as project_models  # noqa: F401
from app.models import scan_schedule as _scan_models  # noqa: F401
from app.models import semantic_index as semantic_models
from app.models import user as _user_models  # noqa: F401

_V3_TABLES = (
    project_models.Project.__table__,
    photo_models.Photo.__table__,
    ai_models.ProjectPromptTemplate.__table__,
    ai_models.ProjectAISettings.__table__,
    ai_models.PhotoAIAnalysis.__table__,
    face_models.FaceDetection.__table__,
    face_models.Person.__table__,
    face_models.PersonFaceAssignment.__table__,
    derivative_models.PhotoDerivative.__table__,
    semantic_models.PhotoSemanticDocument.__table__,
    semantic_models.PhotoSemanticEmbedding.__table__,
    semantic_models.PhotoObjectPersonBinding.__table__,
    ai_models.AIJob.__table__,
    ai_models.AIBackfillCampaign.__table__,
    ai_models.AIBackfillCampaignItem.__table__,
    project_task_models.ProjectTask.__table__,
    app_settings_models.AppSettings.__table__,
)


@compiles(ARRAY, "sqlite")
def _compile_array_as_json_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "JSON"


# ARRAY has no bind/result processing on SQLite: store Python lists as JSON
# text so the legacy tag columns behave like plain lists in these tests. The
# patch is scoped to the SQLite dialect and lives only in this test helper.
_ARRAY_BIND = ARRAY.bind_processor
_ARRAY_RESULT = ARRAY.result_processor


def _array_bind_processor(self, dialect):  # pragma: no cover - test shim
    if dialect.name != "sqlite":
        return _ARRAY_BIND(self, dialect)

    def process(value):
        if value is None:
            return None
        if isinstance(value, str):
            return value
        return json.dumps(list(value), ensure_ascii=False)

    return process


def _array_result_processor(self, dialect, coltype):  # pragma: no cover - test shim
    if dialect.name != "sqlite":
        return _ARRAY_RESULT(self, dialect, coltype)

    def process(value):
        if isinstance(value, str):
            return json.loads(value)
        return value

    return process


ARRAY.bind_processor = _array_bind_processor  # type: ignore[method-assign]
ARRAY.result_processor = _array_result_processor  # type: ignore[method-assign]


@compiles(BigInteger, "sqlite")
def _compile_bigint_as_integer_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL hook
    # SQLite only auto-generates rowids for ``INTEGER PRIMARY KEY``; rendering
    # BIGINT keys as INTEGER lets ORM inserts without an explicit id work.
    return "INTEGER"


@compiles(JSONB, "sqlite")
def _compile_jsonb_as_json_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "JSON"


def make_engine() -> Engine:
    # One shared in-memory connection that may be used from another thread
    # (FastAPI's TestClient runs the app in a worker thread).
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=list(_V3_TABLES))
    return engine


def make_session() -> Session:
    return sessionmaker(bind=make_engine(), autoflush=False, expire_on_commit=False)()


def add_project(db: Session, project_id: int = 1) -> project_models.Project:
    project = project_models.Project(
        id=project_id,
        name=f"Project {project_id}",
        photo_library_path="/tmp/photos",
        is_default=project_id == 1,
    )
    db.add(project)
    db.flush()
    return project


def add_photo(db: Session, photo_id: int, project_id: int = 1, **overrides) -> photo_models.Photo:
    values = {
        "id": photo_id,
        "project_id": project_id,
        "file_path": f"/tmp/photos/{photo_id}.jpg",
        "file_name": f"{photo_id}.jpg",
        "file_hash": f"hash-{photo_id}",
        "width": 4000,
        "height": 3000,
        "status": "indexed",
    }
    values.update(overrides)
    photo = photo_models.Photo(**values)
    db.add(photo)
    db.flush()
    return photo
