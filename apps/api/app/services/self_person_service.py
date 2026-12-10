"""Read and change which person of a project is "me" for a user."""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models.face import Person
from ..models.self_person import ProjectSelfPerson


def get_self_person_id(db: Session, project_id: int, username: str) -> Optional[int]:
    row = (
        db.query(ProjectSelfPerson.person_id)
        .filter(ProjectSelfPerson.project_id == int(project_id), ProjectSelfPerson.username == username)
        .first()
    )
    return int(row[0]) if row else None


def set_self_person(db: Session, project_id: int, username: str, person_id: int) -> int:
    person = db.query(Person.id).filter(Person.id == int(person_id), Person.project_id == int(project_id)).first()
    if person is None:
        raise HTTPException(status_code=404, detail="Person not found in this project")
    row = (
        db.query(ProjectSelfPerson)
        .filter(ProjectSelfPerson.project_id == int(project_id), ProjectSelfPerson.username == username)
        .first()
    )
    if row is None:
        db.add(ProjectSelfPerson(project_id=int(project_id), username=username, person_id=int(person_id)))
    else:
        row.person_id = int(person_id)
        row.updated_at = datetime.utcnow()
    db.commit()
    return int(person_id)


def clear_self_person(db: Session, project_id: int, username: str) -> None:
    db.query(ProjectSelfPerson).filter(
        ProjectSelfPerson.project_id == int(project_id), ProjectSelfPerson.username == username
    ).delete(synchronize_session=False)
    db.commit()


def self_person_resolver(db: Session, username: str) -> Callable[[int], Optional[int]]:
    """Resolver for Search V3 grounding: project id -> the caller's person id."""
    return lambda project_id: get_self_person_id(db, project_id, username)
