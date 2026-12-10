"""Central resource limits and schema whitelists for QueryPlan V3.

Everything in this module is *schema* (what a plan may contain), never
*semantics* (what a query means). There are deliberately no keyword lists,
intent categories or domain classifications here.

Metadata fields map onto real ``Photo`` columns; the executor is free to
support only some of them at first, but a field only belongs in this map when
the column exists on the model.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

QUERY_PLAN_VERSION = "3.0"
#: Bumped whenever the contract or the planner prompt changes in a way that
#: invalidates cached plans.
SCHEMA_VERSION = "3.0.0"

# ── Resource limits (plan section 4.4) ─────────────────────────────────────
MAX_CONDITIONS = 16
MAX_EXPRESSION_DEPTH = 5
MAX_PREFERENCES = 8
MAX_QUERIES_PER_CONDITION = 3
MAX_TOTAL_EMBEDDING_QUERIES = 24
MAX_RELATION_ARGUMENTS = 6

MAX_CONCEPT_LENGTH = 64
MAX_RETRIEVAL_QUERY_LENGTH = 120
MAX_TEXT_LENGTH = 200
MAX_REFERENCE_LENGTH = 64
MAX_SOURCE_TEXT_LENGTH = 200
MAX_PREDICATE_LENGTH = 64

# ── Closed vocabularies (structure, not semantics) ──────────────────────────
SEMANTIC_FACETS: Tuple[str, ...] = (
    "scene",
    "activity",
    "object",
    "attribute",
    "appearance",
    "composition",
    "style",
    "emotion",
    "general",
)
#: Any concept the planner cannot place in another facet lands here; an
#: unknown concept is never rejected.
DEFAULT_SEMANTIC_FACET = "general"

ENTITY_TYPES: Tuple[str, ...] = ("person", "place")
TEXT_TARGETS: Tuple[str, ...] = ("any", "ocr", "file_name")
SORT_FIELDS: Tuple[str, ...] = ("relevance", "taken_at", "created_at")
SORT_DIRECTIONS: Tuple[str, ...] = ("asc", "desc")

#: Reference tokens meaning "the user themselves". This is an entity reference
#: convention shared with the planner prompt, not a name lookup.
SELF_REFERENCES: Tuple[str, ...] = ("self", "我")

SEASONS: Tuple[str, ...] = ("spring", "summer", "autumn", "winter")
TEMPORAL_KINDS: Tuple[str, ...] = (
    "absolute",
    "year",
    "month",
    "day",
    "season",
    "recent",
)
CAPTURE_TIME_OPERATORS: Tuple[str, ...] = ("in", "before", "after")


@dataclass(frozen=True)
class MetadataFieldSpec:
    """Deterministic execution facts about one metadata field."""

    column: str
    operators: Tuple[str, ...]
    value_type: str  # temporal | text | number | boolean | media_type


_NUMBER_OPS: Tuple[str, ...] = ("eq", "ne", "gt", "gte", "lt", "lte", "in", "range")
_TEXT_OPS: Tuple[str, ...] = ("eq", "ne", "in", "contains")

METADATA_FIELDS: Dict[str, MetadataFieldSpec] = {
    "capture_time": MetadataFieldSpec(
        column="taken_at",
        operators=CAPTURE_TIME_OPERATORS,
        value_type="temporal",
    ),
    "camera_make": MetadataFieldSpec(
        column="camera_make", operators=_TEXT_OPS, value_type="text"
    ),
    "camera_model": MetadataFieldSpec(
        column="camera_model", operators=_TEXT_OPS, value_type="text"
    ),
    "media_type": MetadataFieldSpec(
        column="mime_type", operators=("eq", "ne", "in"), value_type="media_type"
    ),
    "has_gps": MetadataFieldSpec(
        column="gps_latitude", operators=("eq", "ne", "exists", "not_exists"), value_type="boolean"
    ),
    "iso": MetadataFieldSpec(column="iso", operators=_NUMBER_OPS, value_type="number"),
    "width": MetadataFieldSpec(column="width", operators=_NUMBER_OPS, value_type="number"),
    "height": MetadataFieldSpec(
        column="height", operators=_NUMBER_OPS, value_type="number"
    ),
    "people_count": MetadataFieldSpec(
        column="face_detections", operators=_NUMBER_OPS, value_type="number"
    ),
    # face_count: SQL face_detections column; always pushable unlike people_count (V3 only)
    "face_count": MetadataFieldSpec(
        column="face_detections", operators=_NUMBER_OPS, value_type="number"
    ),
}

MEDIA_TYPES: Tuple[str, ...] = ("image", "video")
