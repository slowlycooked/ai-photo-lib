"""R6: "me" is stored per project and user and feeds Search V3 grounding."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import BigInteger, create_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.services.search.v3.grounding.person import resolve_self_person  # noqa: E402
from app.services.self_person_service import (  # noqa: E402
    clear_self_person,
    get_self_person_id,
    self_person_resolver,
    set_self_person,
)


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # noqa: ANN001
    return "INTEGER"


@pytest.fixture()
def db():
    from app.database import Base
    from app.models.face import Person
    from app.models.project import Project
    from app.models.self_person import ProjectSelfPerson

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine, tables=[Project.__table__, Person.__table__, ProjectSelfPerson.__table__])
    session = sessionmaker(bind=engine, future=True)()
    for pid, project in ((7, 1), (8, 1), (9, 2)):
        session.add(Person(id=pid, project_id=project, display_name=f"p{pid}", normalized_name=f"p{pid}", is_named=True))
    session.commit()
    yield session
    session.close()


def test_each_user_has_their_own_self_person(db) -> None:
    set_self_person(db, 1, "alice", 7)
    set_self_person(db, 1, "bob", 8)
    set_self_person(db, 1, "alice", 8)  # changing it replaces, never duplicates
    assert get_self_person_id(db, 1, "alice") == 8
    assert get_self_person_id(db, 1, "bob") == 8
    assert get_self_person_id(db, 2, "alice") is None
    clear_self_person(db, 1, "alice")
    assert get_self_person_id(db, 1, "alice") is None and get_self_person_id(db, 1, "bob") == 8


def test_a_person_of_another_project_is_refused(db) -> None:
    with pytest.raises(HTTPException) as error:
        set_self_person(db, 1, "alice", 9)
    assert error.value.status_code == 404
    assert get_self_person_id(db, 1, "alice") is None


def test_resolver_feeds_grounding(db) -> None:
    resolver = self_person_resolver(db, "alice")
    assert resolve_self_person(1, resolver).person_id is None
    set_self_person(db, 1, "alice", 7)
    assert resolve_self_person(1, resolver).person_id == 7
