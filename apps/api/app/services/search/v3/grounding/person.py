"""Person grounding: bind a name to a real person row, or say that it cannot.

The planner never produces person ids. Names are matched against the
project's named persons only; several matches are reported as ambiguous, no
match as unresolved. "self" goes through an injected resolver because the
schema has no self binding yet.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Callable, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .....models.face import Person
from ..limits import SELF_REFERENCES

#: Returns the person id that represents the user of *project_id*, or None.
SelfPersonResolver = Callable[[int], Optional[int]]

RESOLVED_SELF_REASON = "self_person_binding"
UNCONFIGURED_SELF_REASON = "self_person_not_configured"


@dataclass(frozen=True)
class PersonCandidate:
    person_id: int
    display_name: str


@dataclass(frozen=True)
class SelfResolution:
    person_id: Optional[int]
    reason: str = ""


def normalize_person_reference(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).strip().lower()


def is_self_reference(reference: str) -> bool:
    return normalize_person_reference(reference) in SELF_REFERENCES


def resolve_self_person(project_id: Optional[int], resolver: Optional[SelfPersonResolver]) -> SelfResolution:
    if resolver is None:
        return SelfResolution(None, UNCONFIGURED_SELF_REASON)
    try:
        person_id = resolver(int(project_id)) if project_id is not None else None
    except Exception as exc:  # a broken resolver must not break search
        return SelfResolution(None, f"self_person_resolver_error: {type(exc).__name__}")
    if person_id is None:
        return SelfResolution(None, UNCONFIGURED_SELF_REASON)
    return SelfResolution(int(person_id), RESOLVED_SELF_REASON)


def find_named_persons(
    db: Optional[Session],
    project_id: Optional[int],
    reference: str,
    *,
    limit: int = 20,
) -> List[PersonCandidate]:
    """Named persons of the project whose name equals *reference*."""
    key = normalize_person_reference(reference)
    if db is None or project_id is None or not key:
        return []
    rows = (
        db.query(Person.id, Person.display_name)
        .filter(
            Person.project_id == project_id,
            Person.is_named.is_(True),
            or_(func.lower(Person.display_name) == key, Person.normalized_name == key),
        )
        .order_by(Person.id)
        .limit(limit)
        .all()
    )
    return [PersonCandidate(int(row[0]), str(row[1])) for row in rows]
