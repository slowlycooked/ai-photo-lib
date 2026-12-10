"""Geographic grounding: does the library know this place?

The planner decides that a word is a geographic entity. This module only
checks whether the project's photos carry location evidence for that name.
It never turns an unbound place into a visual scene and never strips the
name out of the plan. Place alias data (script and language variants) is real
world data, not an open-ended semantic dictionary.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .....models.photo import Photo
from ....tag_localization import expand_place_aliases

LOCATION_COLUMNS = (
    "country_name",
    "admin1",
    "admin2",
    "city",
    "district",
    "formatted_address",
)


def escape_like(text: str) -> str:
    """Escape SQL LIKE wildcards so a reference is matched literally."""
    return str(text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def place_aliases(reference: str) -> List[str]:
    text = str(reference or "").strip()
    if not text:
        return []
    return list(expand_place_aliases(text)) or [text]


def library_location_evidence(
    db: Optional[Session],
    project_id: Optional[int],
    reference: str,
) -> Optional[Dict[str, Any]]:
    """Count project photos whose location columns mention the place.

    Returns None when there is no database to ask (unknown), otherwise the
    alias list and the number of matching photos (0 means unverified).
    """
    if db is None or project_id is None:
        return None
    aliases = place_aliases(reference)
    if not aliases:
        return {"aliases": [], "matched_photo_count": 0}
    conditions = [
        getattr(Photo, column).ilike(f"%{alias}%")
        for alias in aliases
        for column in LOCATION_COLUMNS
    ]
    count = (
        db.query(func.count(Photo.id))
        .filter(
            Photo.project_id == project_id,
            Photo.deleted_at.is_(None),
            or_(*conditions),
        )
        .scalar()
    )
    return {"aliases": aliases, "matched_photo_count": int(count or 0)}
