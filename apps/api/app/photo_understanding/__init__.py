"""Photo Understanding Engine V3 — the photo-side twin of Search Engine V3.

A vision model turns one photo into open-vocabulary *visual evidence*
(:mod:`contract`), a deterministic builder turns that evidence into searchable
semantic documents (:mod:`documents`), and :mod:`evidence` / :mod:`retrieval`
expose per-condition recall and evidence evaluation to the query side.

Nothing in this package is a domain taxonomy: every concept is free natural
language produced by the model. Identity, capture time and GPS are never
produced here — they stay owned by face recognition, EXIF and geocoding.
"""
from __future__ import annotations

from .contract import (
    CONTRACT_SCHEMA_VERSION,
    LEGACY_SCHEMA_VERSION,
    PHOTO_UNDERSTANDING_SCHEMA_VERSION,
    ContractViolation,
    ObjectEvidence,
    PhotoUnderstandingV3,
    contract_json_schema,
    is_person_object,
    person_objects,
)
from .parsing import UnderstandingParseError, parse_photo_understanding

__all__ = [
    "CONTRACT_SCHEMA_VERSION",
    "LEGACY_SCHEMA_VERSION",
    "PHOTO_UNDERSTANDING_SCHEMA_VERSION",
    "ContractViolation",
    "ObjectEvidence",
    "PhotoUnderstandingV3",
    "UnderstandingParseError",
    "contract_json_schema",
    "is_person_object",
    "parse_photo_understanding",
    "person_objects",
]
