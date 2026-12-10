"""Structural and limit validation of QueryPlan V3 with stable error codes.

Two properties matter:

* A required condition is never dropped silently. Anything that cannot be
  represented is reported as an issue; over-limit plans are flagged so the
  planner can return an explicit ``unsupported_query`` outcome.
* The only automatic rewrites are ones that cannot change what is required:
  capping retrieval hints and routing an unknown facet to ``general``. Every
  such rewrite is recorded in ``normalizations``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from . import limits
from .contracts import (
    INVALID_OP,
    EntityCondition,
    GroupNode,
    MetadataCondition,
    NotNode,
    QueryPlanV3,
    RefNode,
    RelationCondition,
    SemanticCondition,
    TemporalSpec,
    TextCondition,
    expression_depth,
    parse_datetime,
)

#: Codes that mean "the plan exceeds a resource limit" rather than "malformed".
LIMIT_CODES = frozenset(
    {
        "too_many_conditions",
        "expression_too_deep",
        "too_many_embedding_queries",
        "too_many_preferences",
        "too_many_relation_arguments",
    }
)


@dataclass(frozen=True)
class PlanIssue:
    code: str
    message: str
    path: str = ""
    condition_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = {"code": self.code, "message": self.message}
        if self.path:
            data["path"] = self.path
        if self.condition_id:
            data["condition_id"] = self.condition_id
        return data


@dataclass
class PlanValidationResult:
    plan: Optional[QueryPlanV3]
    issues: List[PlanIssue] = field(default_factory=list)
    normalizations: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.plan is not None and not self.issues

    @property
    def over_limit(self) -> bool:
        return any(issue.code in LIMIT_CODES for issue in self.issues)


def parse_query_plan(raw: Any) -> PlanValidationResult:
    """Parse and validate a raw (already JSON-decoded) plan."""
    if not isinstance(raw, dict):
        return PlanValidationResult(None, [PlanIssue("not_an_object", "plan must be a JSON object")])
    try:
        plan = QueryPlanV3.model_validate(raw)
    except ValidationError as exc:
        return PlanValidationResult(None, _issues_from_validation_error(exc))
    return validate_query_plan(plan)


def validate_query_plan(plan: QueryPlanV3) -> PlanValidationResult:
    issues: List[PlanIssue] = []
    notes: List[str] = []

    if plan.version != limits.QUERY_PLAN_VERSION:
        issues.append(PlanIssue("invalid_version", f"unsupported plan version {plan.version!r}", "version"))
    if not plan.conditions:
        issues.append(PlanIssue("empty_plan", "plan has no conditions", "conditions"))
    elif len(plan.conditions) > limits.MAX_CONDITIONS:
        issues.append(
            PlanIssue(
                "too_many_conditions",
                f"{len(plan.conditions)} conditions exceed the limit of {limits.MAX_CONDITIONS}",
                "conditions",
            )
        )

    depth = expression_depth(plan.expression)
    if depth > limits.MAX_EXPRESSION_DEPTH:
        issues.append(
            PlanIssue(
                "expression_too_deep",
                f"expression depth {depth} exceeds the limit of {limits.MAX_EXPRESSION_DEPTH}",
                "expression",
            )
        )

    by_id: Dict[str, Any] = {}
    for condition in plan.conditions:
        if condition.id in by_id:
            issues.append(
                PlanIssue("duplicate_condition_id", f"duplicate condition id {condition.id!r}", condition_id=condition.id)
            )
        by_id[condition.id] = condition

    required = plan.required_condition_ids()
    preferred = plan.preference_ids()
    referenced = set(required) | set(preferred)
    for ref in required + preferred:
        if ref not in by_id:
            issues.append(PlanIssue("unknown_reference", f"reference {ref!r} matches no condition", condition_id=ref))
    if plan.conditions and not required:
        issues.append(PlanIssue("empty_expression", "expression references no condition", "expression"))
    for condition in plan.conditions:
        if condition.id not in referenced:
            issues.append(
                PlanIssue(
                    "unreferenced_condition",
                    f"condition {condition.id!r} is referenced by neither expression nor preferences",
                    condition_id=condition.id,
                )
            )
    for ref in preferred:
        if ref in required:
            issues.append(
                PlanIssue("preference_conflict", f"condition {ref!r} is both required and preferred", condition_id=ref)
            )
    if len(plan.preferences) > limits.MAX_PREFERENCES:
        issues.append(
            PlanIssue("too_many_preferences", f"more than {limits.MAX_PREFERENCES} preferences", "preferences")
        )

    embedding_queries = 0
    for condition in plan.conditions:
        embedding_queries += _validate_condition(condition, by_id, issues, notes)
    if embedding_queries > limits.MAX_TOTAL_EMBEDDING_QUERIES:
        issues.append(
            PlanIssue(
                "too_many_embedding_queries",
                f"{embedding_queries} retrieval queries exceed the limit of {limits.MAX_TOTAL_EMBEDDING_QUERIES}",
                "conditions",
            )
        )

    if plan.sort.field not in limits.SORT_FIELDS:
        issues.append(PlanIssue("invalid_sort_field", f"unsupported sort field {plan.sort.field!r}", "sort.field"))
    if plan.sort.direction not in limits.SORT_DIRECTIONS:
        issues.append(
            PlanIssue("invalid_sort_direction", f"unsupported sort direction {plan.sort.direction!r}", "sort.direction")
        )
    return PlanValidationResult(plan, issues, notes)


def _validate_condition(condition: Any, by_id: Dict[str, Any], issues: List[PlanIssue], notes: List[str]) -> int:
    """Validate one condition. Returns its number of embedding queries."""
    cid = condition.id
    if isinstance(condition, MetadataCondition):
        _validate_metadata(condition, issues, notes)
        return 0
    if isinstance(condition, EntityCondition):
        if condition.entity_type not in limits.ENTITY_TYPES:
            issues.append(PlanIssue("invalid_entity_type", f"unsupported entity type {condition.entity_type!r}", condition_id=cid))
        if not condition.reference.strip():
            issues.append(PlanIssue("empty_reference", "entity reference is empty", condition_id=cid))
        elif condition.reference.strip().isdigit():
            issues.append(
                PlanIssue(
                    "entity_id_not_allowed",
                    "entities must be referenced by name, never by database id",
                    condition_id=cid,
                )
            )
        return 0
    if isinstance(condition, SemanticCondition):
        if not condition.concept.strip():
            issues.append(PlanIssue("empty_concept", "semantic condition has no concept", condition_id=cid))
        if condition.facet not in limits.SEMANTIC_FACETS:
            notes.append(f"{cid}: unknown facet {condition.facet!r} mapped to {limits.DEFAULT_SEMANTIC_FACET!r}")
            condition.facet = limits.DEFAULT_SEMANTIC_FACET
        queries = [str(item).strip() for item in condition.retrieval_queries if str(item).strip()]
        capped = [item[: limits.MAX_RETRIEVAL_QUERY_LENGTH] for item in queries]
        if len(capped) > limits.MAX_QUERIES_PER_CONDITION:
            notes.append(
                f"{cid}: retrieval_queries capped at {limits.MAX_QUERIES_PER_CONDITION} (had {len(capped)})"
            )
            capped = capped[: limits.MAX_QUERIES_PER_CONDITION]
        elif capped != list(condition.retrieval_queries):
            notes.append(f"{cid}: retrieval_queries trimmed")
        condition.retrieval_queries = capped
        return len(capped)
    if isinstance(condition, TextCondition):
        if not condition.text.strip():
            issues.append(PlanIssue("empty_text", "text condition is empty", condition_id=cid))
        if condition.target not in limits.TEXT_TARGETS:
            issues.append(PlanIssue("invalid_text_target", f"unsupported text target {condition.target!r}", condition_id=cid))
        return 0
    if isinstance(condition, RelationCondition):
        _validate_relation(condition, by_id, issues)
        return 0
    issues.append(PlanIssue("invalid_condition", "unknown condition kind", condition_id=cid))
    return 0


def _validate_metadata(condition: MetadataCondition, issues: List[PlanIssue], notes: List[str]) -> None:
    cid = condition.id
    spec = limits.METADATA_FIELDS.get(condition.field)
    if spec is None:
        issues.append(PlanIssue("invalid_metadata_field", f"unsupported metadata field {condition.field!r}", condition_id=cid))
        return
    operator = str(condition.operator or "").strip().lower()
    condition.operator = operator
    if operator not in spec.operators:
        issues.append(
            PlanIssue(
                "invalid_operator",
                f"operator {operator!r} is not valid for {condition.field}",
                condition_id=cid,
            )
        )
        return
    if spec.value_type == "temporal":
        _validate_temporal(condition, operator, issues)
    elif spec.value_type == "boolean":
        # The executor picks has_gps rows by the condition value, so phrase
        # whatever operator the model chose into eq plus the matching value.
        if operator in {"exists", "not_exists", "ne", "neq", "is"}:
            if operator in {"not_exists", "ne", "neq"}:
                condition.value = not bool(condition.value)
            notes.append(f"{cid}: boolean operator {operator!r} normalized to 'eq' {condition.value}")
            condition.operator = operator = "eq"
        if not isinstance(condition.value, bool):
            issues.append(PlanIssue("invalid_value", f"{condition.field} expects true or false", condition_id=cid))
    elif spec.value_type == "number":
        _validate_number(condition, operator, issues)
    elif spec.value_type == "text":
        if not _is_text_value(condition.value):
            issues.append(PlanIssue("invalid_value", f"{condition.field} expects text or a list of text", condition_id=cid))
    elif spec.value_type == "media_type":
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        if not values or any(item not in limits.MEDIA_TYPES for item in values):
            issues.append(
                PlanIssue("invalid_value", f"media_type must be one of {list(limits.MEDIA_TYPES)}", condition_id=cid)
            )


def _validate_temporal(condition: MetadataCondition, operator: str, issues: List[PlanIssue]) -> None:
    cid = condition.id
    if not isinstance(condition.value, dict):
        issues.append(PlanIssue("invalid_temporal_value", "capture_time needs a time description object", condition_id=cid))
        return
    spec = TemporalSpec.model_validate(condition.value)
    condition.value = spec.model_dump(exclude_none=True)
    kind = spec.kind
    if kind not in limits.TEMPORAL_KINDS:
        issues.append(
            PlanIssue(
                "invalid_temporal_kind",
                f"unsupported time kind {kind!r}: capture_time only accepts calendar descriptions "
                "(absolute, year, month, day, season, recent); a time of day such as morning or "
                "evening is a semantic condition with facet attribute",
                condition_id=cid,
            )
        )
        return
    valid = True
    if kind == "absolute":
        valid = bool(spec.start or spec.end_exclusive)
        if valid:
            start = parse_datetime(spec.start) if spec.start else None
            end = parse_datetime(spec.end_exclusive) if spec.end_exclusive else None
            valid = (spec.start is None or start is not None) and (spec.end_exclusive is None or end is not None)
            if valid and start is not None and end is not None and start >= end:
                valid = False
    elif kind == "year":
        valid = spec.year is not None or spec.years_back is not None
    elif kind == "month":
        valid = (spec.month is not None and spec.months_back is None) or (
            spec.months_back is not None and spec.month is None
        )
    elif kind == "day":
        valid = spec.year is not None and spec.month is not None and spec.day is not None
    elif kind == "season":
        valid = spec.season in limits.SEASONS
    elif kind == "recent":
        valid = (spec.days is not None) != (spec.months is not None)
    if not valid:
        issues.append(PlanIssue("invalid_range", f"invalid time description for kind {kind!r}", condition_id=cid))
        return
    # Relative and recurring descriptors have no single boundary to compare against.
    open_ended = (
        kind in {"month", "season"}
        and spec.year is None
        and spec.years_back is None
        and (kind != "month" or (spec.month is not None and spec.months_back is None))
    )
    if operator in {"before", "after"} and (open_ended or kind == "recent"):
        issues.append(
            PlanIssue(
                "invalid_range",
                f"{operator!r} needs a time description with a definite boundary",
                condition_id=cid,
            )
        )


def _validate_number(condition: MetadataCondition, operator: str, issues: List[PlanIssue]) -> None:
    cid = condition.id
    value = condition.value
    if operator == "range":
        ok = (
            isinstance(value, (list, tuple))
            and len(value) == 2
            and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value)
            and value[0] <= value[1]
        )
        code = "invalid_range"
    elif operator == "in":
        ok = isinstance(value, (list, tuple)) and bool(value) and all(
            isinstance(item, (int, float)) and not isinstance(item, bool) for item in value
        )
        code = "invalid_value"
    else:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        code = "invalid_value"
    if not ok:
        issues.append(PlanIssue(code, f"invalid numeric value for {condition.field} {operator}", condition_id=cid))


def _is_text_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, (list, tuple)) and bool(value) and all(isinstance(item, str) and item.strip() for item in value)


def _validate_relation(condition: RelationCondition, by_id: Dict[str, Any], issues: List[PlanIssue]) -> None:
    cid = condition.id
    if not condition.predicate.strip():
        issues.append(PlanIssue("empty_predicate", "relation condition has no predicate", condition_id=cid))
    referenced: List[str] = []
    for role, value in (condition.arguments or {}).items():
        items = value if isinstance(value, list) else [value]
        for item in items:
            if not isinstance(item, str) or item.strip() not in by_id:
                issues.append(
                    PlanIssue(
                        "invalid_relation_argument",
                        f"argument {role!r} must reference an existing condition id",
                        condition_id=cid,
                    )
                )
            elif item.strip() == cid:
                issues.append(
                    PlanIssue("invalid_relation_argument", "a relation cannot reference itself", condition_id=cid)
                )
            else:
                referenced.append(item.strip())
    if not referenced and not condition.arguments:
        issues.append(PlanIssue("invalid_relation_argument", "relation has no arguments", condition_id=cid))
    if len(referenced) > limits.MAX_RELATION_ARGUMENTS:
        issues.append(
            PlanIssue("too_many_relation_arguments", f"more than {limits.MAX_RELATION_ARGUMENTS} arguments", condition_id=cid)
        )


_TEXT_LENGTH_FIELDS = {
    "source_text",
    "concept",
    "text",
    "predicate",
    "description",
    "reference",
    "note",
}


def _issues_from_validation_error(exc: ValidationError) -> List[PlanIssue]:
    issues: List[PlanIssue] = []
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc", ())]
        path = ".".join(loc)
        leaf = loc[-1] if loc else ""
        message = str(err.get("msg", "invalid value"))
        raw_input = err.get("input")
        error_type = str(err.get("type", ""))
        if path == "expression" and isinstance(raw_input, dict) and raw_input.get("op") == INVALID_OP:
            reason = str(raw_input.get("message") or message)
            if reason.startswith("expression deeper"):
                issues.append(PlanIssue("expression_too_deep", reason, path))
            else:
                issues.append(PlanIssue("invalid_expression", reason, path))
        elif leaf == "version":
            issues.append(PlanIssue("invalid_version", message, path))
        elif loc and loc[0] == "expression":
            issues.append(PlanIssue("invalid_expression", message, path))
        elif leaf == "field" and "conditions" in loc:
            issues.append(PlanIssue("invalid_metadata_field", message, path))
        elif leaf == "entity_type":
            issues.append(PlanIssue("invalid_entity_type", message, path))
        elif leaf == "scope":
            issues.append(PlanIssue("scope_unsupported", message, path))
        elif path == "sort.field":
            issues.append(PlanIssue("invalid_sort_field", message, path))
        elif path == "sort.direction":
            issues.append(PlanIssue("invalid_sort_direction", message, path))
        elif error_type == "missing":
            issues.append(PlanIssue("missing_field", message, path))
        elif leaf in _TEXT_LENGTH_FIELDS:
            issues.append(PlanIssue("text_too_long", message, path))
        elif leaf == "id":
            issues.append(PlanIssue("invalid_condition_id", message, path))
        elif error_type.startswith("union_tag") or not loc:
            issues.append(PlanIssue("missing_field", message, path))
        else:
            issues.append(PlanIssue("invalid_field", message, path))
    return issues
