"""QueryPlan V3: recursive condition tree with per-condition identities.

The V3 contract separates *what the query needs* from *how it was phrased*:

* Every condition has a stable ``id`` so recall, evidence, and the debug
  panel can all talk about "c3" without re-parsing the query.
* The boolean structure is a recursive ``LogicNode`` tree (AND / OR / NOT /
  leaf). The root ``required`` tree is what must be satisfied; ``preferred``
  conditions only boost.
* The tree is data only. The search engine — never the planner — evaluates
  it against per-condition three-valued evidence.
* ``to_plan_clauses`` converts the plan to the ``PlanClauses`` shape used by
  ``photo_understanding.evidence``.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Sequence, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

QUERY_PLAN_V3_VERSION = "3"
MAX_CONDITIONS = 24
MAX_TREE_DEPTH = 6

SEMANTIC_FACETS = frozenset(
    ("general", "scene", "activity", "object", "attribute",
     "appearance", "composition", "style", "emotion")
)


# ── condition tree ────────────────────────────────────────────────────────────

class LogicNode(BaseModel):
    """Recursive AND/OR/NOT tree over condition ids.

    Exactly one shape per node: ``ref`` (leaf), ``and_``, ``or_``, or
    ``not_``.  ``and_`` and ``or_`` require at least two children.
    """

    model_config = ConfigDict(extra="forbid")

    ref: Optional[str] = None
    and_: List["LogicNode"] = Field(default_factory=list)
    or_: List["LogicNode"] = Field(default_factory=list)
    not_: Optional["LogicNode"] = None

    @model_validator(mode="after")
    def _exactly_one_shape(self) -> "LogicNode":
        shapes = sum([
            self.ref is not None,
            bool(self.and_),
            bool(self.or_),
            self.not_ is not None,
        ])
        if shapes != 1:
            raise ValueError(
                "LogicNode must have exactly one of: ref / and_ / or_ / not_"
            )
        if self.ref is not None and not self.ref.strip():
            raise ValueError("ref must be a non-empty condition id")
        if self.and_ and len(self.and_) < 2:
            raise ValueError("and_ requires at least two children")
        if self.or_ and len(self.or_) < 2:
            raise ValueError("or_ requires at least two children")
        return self

    def walk_refs(self) -> List[str]:
        if self.ref is not None:
            return [self.ref]
        refs: List[str] = []
        for child in list(self.and_) + list(self.or_):
            refs.extend(child.walk_refs())
        if self.not_ is not None:
            refs.extend(self.not_.walk_refs())
        return refs

    def depth(self) -> int:
        children = list(self.and_) or list(self.or_) or (
            [self.not_] if self.not_ is not None else []
        )
        if not children:
            return 1
        return 1 + max(c.depth() for c in children)


LogicNode.model_rebuild()


# ── individual conditions ─────────────────────────────────────────────────────

class SemanticCondition(BaseModel):
    """A free natural-language concept tied to one photo-understanding facet."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["semantic"] = "semantic"
    facet: str = "general"
    concept: str = Field(min_length=1, max_length=256)
    retrieval_queries: List[str] = Field(default_factory=list, max_length=8)
    required: bool = True
    weight: float = Field(default=1.0, ge=0.0, le=2.0)

    @field_validator("facet", mode="before")
    @classmethod
    def _coerce_facet(cls, v: Any) -> str:
        s = str(v or "").strip().lower()
        return s if s in SEMANTIC_FACETS else "general"


class TextCondition(BaseModel):
    """Literal text evidence (OCR / filename / caption)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["text"] = "text"
    target: Literal["any", "ocr", "caption", "filename", "path"] = "any"
    text: str = Field(min_length=1, max_length=256)
    required: bool = True
    weight: float = Field(default=1.0, ge=0.0, le=2.0)


class EntityCondition(BaseModel):
    """A named entity that the grounder must bind (person, location, …)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["entity"] = "entity"
    entity_type: Literal["person", "location", "camera", "album", "other"] = "other"
    reference: str = Field(min_length=1, max_length=128)
    required: bool = True
    weight: float = Field(default=1.0, ge=0.0, le=2.0)


class RelationCondition(BaseModel):
    """A predicate whose arguments are other condition ids.

    ``arguments`` maps a role (participants / activity / attribute / …) to
    condition ids of entity or semantic conditions.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["relation"] = "relation"
    predicate: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=512)
    arguments: Dict[str, List[str]] = Field(default_factory=dict)
    required: bool = True
    weight: float = Field(default=1.0, ge=0.0, le=2.0)

    @model_validator(mode="after")
    def _non_empty_roles(self) -> "RelationCondition":
        for role, ids in self.arguments.items():
            if not role.strip():
                raise ValueError("argument roles must be non-empty strings")
            if not ids:
                raise ValueError(f"role {role!r} must reference at least one condition id")
        return self


class MetadataCondition(BaseModel):
    """A factual metadata predicate, evaluated by the existing metadata layer."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["metadata"] = "metadata"
    field: str = Field(min_length=1, max_length=64)
    operator: Literal[
        "eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "between"
    ]
    value: Any = None
    required: bool = True
    weight: float = Field(default=1.0, ge=0.0, le=2.0)

    @model_validator(mode="after")
    def _list_for_in(self) -> "MetadataCondition":
        if self.operator == "in" and not isinstance(self.value, list):
            raise ValueError("operator 'in' requires a list value")
        return self


AnyCondition = Union[
    SemanticCondition,
    TextCondition,
    EntityCondition,
    RelationCondition,
    MetadataCondition,
]

# Discriminated union key for Pydantic v2 when deserialising from raw JSON.
_CONDITION_DISCRIMINATOR = "kind"
_KIND_MAP = {
    "semantic": SemanticCondition,
    "text": TextCondition,
    "entity": EntityCondition,
    "relation": RelationCondition,
    "metadata": MetadataCondition,
}


def _coerce_condition(raw: Any) -> AnyCondition:
    """Deserialise a raw dict to the right condition model."""
    if isinstance(raw, dict):
        kind = str(raw.get("kind", "")).strip().lower()
        cls = _KIND_MAP.get(kind)
        if cls is not None:
            return cls.model_validate(raw)
    raise ValueError(f"unrecognised or missing condition kind: {raw!r}")


# ── top-level plan ────────────────────────────────────────────────────────────

class QueryPlanV3(BaseModel):
    """Typed semantic contract between the LLM planner and Search V3.

    ``conditions`` is the flat list of independent conditions; ``required``
    and ``preferred`` are logic trees over condition ids that express how
    they combine. The search engine satisfies the plan if the ``required``
    tree evaluates to *matched* given the per-condition evidence.

    Both trees are optional — omitting ``required`` means all conditions
    with ``required=True`` are AND-ed, omitting ``preferred`` means no
    ordering preference is expressed.
    """

    model_config = ConfigDict(extra="forbid")

    version: Literal["3"] = QUERY_PLAN_V3_VERSION
    conditions: List[AnyCondition] = Field(
        default_factory=list, max_length=MAX_CONDITIONS
    )
    required: Optional[LogicNode] = None
    preferred: Optional[LogicNode] = None
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    debug_note: str = Field(default="", max_length=512)

    @model_validator(mode="before")
    @classmethod
    def _coerce_conditions(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw_conditions = data.get("conditions")
        if isinstance(raw_conditions, (list, tuple)):
            data = dict(data)
            data["conditions"] = [
                _coerce_condition(c) if isinstance(c, dict) else c
                for c in raw_conditions
            ]
        return data

    @model_validator(mode="after")
    def _validate_tree_refs(self) -> "QueryPlanV3":
        ids = {c.id for c in self.conditions}
        for tree, label in ((self.required, "required"), (self.preferred, "preferred")):
            if tree is None:
                continue
            if tree.depth() > MAX_TREE_DEPTH:
                raise ValueError(
                    f"{label} tree exceeds maximum depth {MAX_TREE_DEPTH}"
                )
            for ref in tree.walk_refs():
                if ref not in ids:
                    raise ValueError(
                        f"{label} tree references unknown condition id {ref!r}"
                    )
        return self

    @property
    def condition_ids(self) -> List[str]:
        return [c.id for c in self.conditions]

    def required_ids(self) -> List[str]:
        """Return condition ids that are required (from explicit tree or flag)."""
        if self.required is not None:
            return self.required.walk_refs()
        return [c.id for c in self.conditions if getattr(c, "required", True)]

    def preferred_ids(self) -> List[str]:
        """Return condition ids that are preferred (boost-only)."""
        if self.preferred is not None:
            return self.preferred.walk_refs()
        return [c.id for c in self.conditions if not getattr(c, "required", True)]

    def as_conditions_list(self) -> List[Dict[str, Any]]:
        """Serialise conditions to the dict list that ``clauses_from_plan`` reads."""
        result = []
        for c in self.conditions:
            d = c.model_dump(mode="python")
            # clauses_from_plan reads "id", "kind", "facet", "concept",
            # "retrieval_queries", "target", "text", "entity_type", "reference",
            # "predicate", "description", "arguments".  All present via model_dump.
            result.append(d)
        return result


# ── bridge to photo_understanding.evidence ────────────────────────────────────

def to_plan_clauses(plan: "QueryPlanV3"):  # -> PlanClauses
    """Convert a QueryPlanV3 to the PlanClauses view used by SemanticEvidenceService.

    Uses the existing ``clauses_from_plan`` duck-typed reader from
    ``photo_understanding.evidence`` — no second parser.
    """
    from ....photo_understanding.evidence import clauses_from_plan  # local to avoid circular

    return clauses_from_plan(plan.as_conditions_list())
