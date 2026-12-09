"""QueryPlan V3 data contract.

A plan is produced by the LLM query planner and consumed by deterministic
grounding and execution. It is compositional: independent conditions plus a
boolean expression tree. It is never mapped back to the V2 ``SearchQueryPlan``,
its term tiers or its fixed intents.

Necessity is defined in exactly one place: conditions referenced by
``expression`` are required, conditions referenced only by ``preferences`` are
optional. There is no per-condition ``required`` flag.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import limits

ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,15}$"
#: Marker op used when the raw expression cannot be normalised; the reason is
#: carried next to it so validation can report a precise code.
INVALID_OP = "invalid"


class _ContractModel(BaseModel):
    """Unknown keys are ignored; known keys are validated strictly."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


def parse_datetime(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _coerce_int(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return value


def _lift_metadata_entity(item: dict) -> dict:
    """An "entity" whose type names a metadata field is that metadata fact.

    Small models write ``{"kind": "entity", "entity_type": "camera_model",
    "reference": "iPhone"}``. The fact is identical to a metadata condition on
    ``camera_model``; this is a type normalisation, not a reinterpretation.
    """
    if item.get("kind") != "entity":
        return item
    entity_type = str(item.get("entity_type") or "").strip().lower()
    spec = limits.METADATA_FIELDS.get(entity_type)
    if spec is None:
        return item
    item = dict(item)
    value = item.get("value", item.get("reference"))
    default_operator = "contains" if spec.value_type == "text" else "eq"
    item.pop("entity_type", None)
    item.pop("reference", None)
    item.update(
        kind="metadata",
        field=entity_type,
        operator=str(item.get("operator") or default_operator).strip().lower(),
        value=value,
    )
    return item


class TemporalSpec(_ContractModel):
    """A time description whose calendar arithmetic is done deterministically.

    The planner states *what* the time means; the temporal grounder turns it
    into a half-open ``[start, end_exclusive)`` range in the configured
    timezone, so the model never does date arithmetic itself.

    kinds:
      absolute  ``start`` / ``end_exclusive`` ISO dates; either may be omitted
                for an open bound.
      year      ``year``, or ``years_back`` (0 = current year, 1 = last year).
      month     ``month`` plus optionally ``year`` / ``years_back``; without
                either the month recurs every year.
      day       exact ``year`` + ``month`` + ``day``.
      season    ``season`` plus optionally ``year`` / ``years_back``; without
                either the season recurs every year.
      recent    a window ending now: exactly one of ``days`` / ``months``.
    """

    kind: str = Field(
        default="absolute", json_schema_extra={"enum": list(limits.TEMPORAL_KINDS)}
    )
    start: Optional[str] = None
    end_exclusive: Optional[str] = None
    year: Optional[int] = Field(default=None, ge=1800, le=2200)
    month: Optional[int] = Field(default=None, ge=1, le=12)
    day: Optional[int] = Field(default=None, ge=1, le=31)
    season: Optional[str] = Field(
        default=None, json_schema_extra={"enum": list(limits.SEASONS)}
    )
    years_back: Optional[int] = Field(default=None, ge=0, le=200)
    days: Optional[int] = Field(default=None, ge=1, le=3660)
    months: Optional[int] = Field(default=None, ge=1, le=120)
    #: For kind "month" only: the calendar month N months before today (1 = previous month).
    months_back: Optional[int] = Field(default=None, ge=1, le=1200)

    @model_validator(mode="before")
    @classmethod
    def _normalise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if "end" in data and "end_exclusive" not in data:
            data["end_exclusive"] = data.pop("end")
        if "end_inclusive" in data and "end_exclusive" not in data:
            inclusive_end = parse_datetime(data.pop("end_inclusive"))
            if inclusive_end is not None:
                data["end_exclusive"] = date.fromordinal(
                    inclusive_end.date().toordinal() + 1
                ).isoformat()
        for key in ("year", "month", "day", "years_back", "days", "months"):
            if key in data:
                data[key] = _coerce_int(data[key])
        kind = str(data.get("kind") or "absolute").strip().lower().replace("-", "_")
        aliases = {
            "last_year": "year",
            "relative_year": "year",
            "recent_months": "recent",
            "recent_days": "recent",
            "last_n_months": "recent",
        }
        data["kind"] = aliases.get(kind, kind)
        return data


# ── Conditions ──────────────────────────────────────────────────────────────
class _Condition(_ContractModel):
    id: str = Field(pattern=ID_PATTERN)
    source_text: str = Field(default="", max_length=limits.MAX_SOURCE_TEXT_LENGTH)


class MetadataCondition(_Condition):
    """A structured fact: time, camera, GPS, media type, counts."""

    kind: Literal["metadata"] = "metadata"
    field: str = Field(json_schema_extra={"enum": list(limits.METADATA_FIELDS)})
    operator: str
    value: Any = None

    @model_validator(mode="before")
    @classmethod
    def _lift_nested_spec(cls, data: Any) -> Any:
        """Accept ``{"metadata": {"field": .., "operator": .., "value": ..}}``."""
        if isinstance(data, dict) and isinstance(data.get("metadata"), dict):
            data = dict(data)
            nested = data.pop("metadata")
            for key in ("field", "operator", "value"):
                if key in nested and data.get(key) in (None, ""):
                    data[key] = nested[key]
        return data


class EntityCondition(_Condition):
    """A reference that must be bound to real data (person, place).

    ``reference`` is surface text or the self reference token. The LLM can
    never supply a database id; binding happens in the grounding layer.
    """

    kind: Literal["entity"] = "entity"
    entity_type: str = Field(json_schema_extra={"enum": list(limits.ENTITY_TYPES)})
    reference: str = Field(max_length=limits.MAX_REFERENCE_LENGTH)


class SemanticCondition(_Condition):
    """An open-ended concept. ``facet`` only selects evidence sources."""

    kind: Literal["semantic"] = "semantic"
    facet: str = Field(
        default=limits.DEFAULT_SEMANTIC_FACET,
        json_schema_extra={"enum": list(limits.SEMANTIC_FACETS)},
    )
    concept: str = Field(max_length=limits.MAX_CONCEPT_LENGTH)
    retrieval_queries: List[str] = Field(default_factory=list)


class TextCondition(_Condition):
    """Literal text expected in OCR, file names, and so on."""

    kind: Literal["text"] = "text"
    target: str = Field(
        default="any", json_schema_extra={"enum": list(limits.TEXT_TARGETS)}
    )
    text: str = Field(max_length=limits.MAX_TEXT_LENGTH)


class RelationCondition(_Condition):
    """A relationship between other conditions, evaluated independently.

    ``arguments`` maps role names to condition ids (one id or a list of ids).
    The mere existence of the arguments never proves the relation.
    """

    kind: Literal["relation"] = "relation"
    predicate: str = Field(max_length=limits.MAX_PREDICATE_LENGTH)
    description: str = Field(default="", max_length=limits.MAX_SOURCE_TEXT_LENGTH)
    arguments: Dict[str, Union[str, List[str]]] = Field(default_factory=dict)


Condition = Annotated[
    Union[
        MetadataCondition,
        EntityCondition,
        SemanticCondition,
        TextCondition,
        RelationCondition,
    ],
    Field(discriminator="kind"),
]


# ── Boolean expression tree ──────────────────────────────────────────────────
def normalise_expression_raw(
    raw: Any, *, depth: int = 0, max_depth: int = limits.MAX_EXPRESSION_DEPTH
) -> Any:
    """Return a plain-dict expression with an explicit ``op`` on every node.

    Accepts the plan's example form (``{"op": "AND", "children": [{"ref": "c1"}]}``)
    plus a bare id or a list of ids (read as a conjunction). Raises
    ``ValueError`` when the tree is malformed or deeper than allowed.
    """
    if depth > max_depth:
        raise ValueError(f"expression deeper than {max_depth}")
    if isinstance(raw, str):
        return {"op": "ref", "ref": raw.strip()}
    if isinstance(raw, list):
        return {
            "op": "and",
            "children": [
                normalise_expression_raw(item, depth=depth + 1, max_depth=max_depth)
                for item in raw
            ],
        }
    if not isinstance(raw, dict):
        raise ValueError("expression node must be an object, an id or a list")
    node = dict(raw)
    if "ref" in node and "op" not in node:
        node["op"] = "ref"
    if "op" not in node:
        raise ValueError("expression node missing op")
    node["op"] = canonical_op(node["op"])
    if node["op"] not in {"ref", "not", "and", "or"}:
        raise ValueError(f"unknown logical operator '{node['op']}'")
    if node.get("child") is not None:
        node["child"] = normalise_expression_raw(
            node["child"], depth=depth + 1, max_depth=max_depth
        )
    if node.get("children") is not None:
        items = node["children"] if isinstance(node["children"], list) else [node["children"]]
        node["children"] = [
            normalise_expression_raw(item, depth=depth + 1, max_depth=max_depth)
            for item in items
        ]
    return node


class RefNode(_ContractModel):
    op: Literal["ref"] = "ref"
    ref: str


class NotNode(_ContractModel):
    op: Literal["not"]
    child: "Expr"


class GroupNode(_ContractModel):
    op: Literal["and", "or"]
    children: List["Expr"]


Expr = Annotated[Union[RefNode, NotNode, GroupNode], Field(discriminator="op")]

NotNode.model_rebuild()
GroupNode.model_rebuild()

_OP_ALIASES = {"all": "and", "any": "or", "&&": "and", "||": "or", "!": "not"}


def canonical_op(op: Any) -> str:
    lowered = str(op or "").strip().lower()
    return _OP_ALIASES.get(lowered, lowered)


# ── Plan ─────────────────────────────────────────────────────────────────────
class Preference(_ContractModel):
    """An optional condition: improves ranking, never gates eligibility."""

    ref: str
    note: str = Field(default="", max_length=limits.MAX_SOURCE_TEXT_LENGTH)


class SortSpec(_ContractModel):
    field: str = Field(
        default="relevance", json_schema_extra={"enum": list(limits.SORT_FIELDS)}
    )
    direction: str = Field(
        default="desc", json_schema_extra={"enum": list(limits.SORT_DIRECTIONS)}
    )


class QueryPlanV3(_ContractModel):
    version: str = limits.QUERY_PLAN_VERSION
    original_query: str = Field(max_length=limits.MAX_TEXT_LENGTH * 5)
    conditions: List[Condition]
    expression: Expr
    preferences: List[Preference] = Field(default_factory=list)
    scope: Literal["photo"] = "photo"
    sort: SortSpec = Field(default_factory=SortSpec)

    @model_validator(mode="before")
    @classmethod
    def _normalise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        version = str(data.get("version") or limits.QUERY_PLAN_VERSION).strip().lower()
        data["version"] = {"3": "3.0", "v3": "3.0", "v3.0": "3.0"}.get(version, version)
        conditions = data.get("conditions")
        if isinstance(conditions, dict):
            data["conditions"] = [
                dict(value, id=str(key)) if isinstance(value, dict) else {"id": str(key)}
                for key, value in conditions.items()
            ]
        if isinstance(conditions, list):
            data["conditions"] = [
                _lift_metadata_entity(
                    dict(item, kind=str(item.get("kind") or "").strip().lower())
                )
                if isinstance(item, dict)
                else item
                for item in conditions
            ]
        try:
            data["expression"] = normalise_expression_raw(
                data.get("expression"), max_depth=limits.MAX_EXPRESSION_DEPTH + 1
            )
        except ValueError as exc:
            data["expression"] = {"op": INVALID_OP, "message": str(exc)}
        return data

    # ── Read helpers ────────────────────────────────────────────────────────
    def condition_by_id(self) -> Dict[str, Any]:
        return {condition.id: condition for condition in self.conditions}

    def required_condition_ids(self) -> List[str]:
        """Ids referenced by the expression, in tree order, without duplicates."""
        refs = _collect_refs(self.expression)
        return list(dict.fromkeys(refs))

    def preference_ids(self) -> List[str]:
        return [preference.ref for preference in self.preferences]


def _collect_refs(node: Any) -> List[str]:
    # Raw dict trees are accepted too: callers may assign an expression that
    # has not been through the model (e.g. a normalised benchmark tree).
    if isinstance(node, dict):
        op = str(node.get("op") or "").lower()
        if op == "ref" or ("ref" in node and not op):
            return [str(node.get("ref"))]
        refs_raw: List[str] = []
        children = [node["child"]] if node.get("child") is not None else list(node.get("children") or [])
        for child in children:
            refs_raw.extend(_collect_refs(child))
        return refs_raw
    if isinstance(node, RefNode):
        return [node.ref]
    if isinstance(node, NotNode):
        return _collect_refs(node.child)
    if isinstance(node, GroupNode):
        refs: List[str] = []
        for child in node.children:
            refs.extend(_collect_refs(child))
        return refs
    return []


def expression_depth(node: Any) -> int:
    """Depth counted in logical operator levels (a leaf reference is 0)."""
    if isinstance(node, NotNode):
        return 1 + expression_depth(node.child)
    if isinstance(node, GroupNode):
        return 1 + max((expression_depth(child) for child in node.children), default=0)
    return 0


def find_node(node: Any, op: str) -> Optional[Any]:
    """Return the first node with the given op, if any."""
    if getattr(node, "op", None) == op:
        return node
    child = getattr(node, "child", None)
    if child is not None and find_node(child, op) is not None:
        return find_node(child, op)
    for item in getattr(node, "children", []) or []:
        found = find_node(item, op)
        if found is not None:
            return found
    return None


def query_plan_v3_json_schema() -> Dict[str, Any]:
    """JSON Schema of the contract, for structured output and documentation."""
    schema = QueryPlanV3.model_json_schema()
    schema["title"] = "QueryPlanV3"
    return schema
