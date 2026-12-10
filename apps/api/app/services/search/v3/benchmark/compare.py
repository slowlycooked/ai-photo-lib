"""Planner comparison semantics.

Plans are compared on normalised conditions and on logical meaning, never on
JSON text, field order or condition ids.

* Condition recall: every expected condition must be matched by a distinct
  planned condition. Facets are ignored on purpose (a facet only selects
  evidence sources), but a condition *kind* mistake counts as a miss, e.g. a
  person turned into a visual search term or a visual scene turned into a
  place entity.
* Logic accuracy: the planned expression and the expected expression are
  equal when they agree on every truth-table row over their conditions.
"""
from __future__ import annotations

import itertools
import random
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..contracts import (
    EntityCondition,
    GroupNode,
    MetadataCondition,
    NotNode,
    QueryPlanV3,
    RefNode,
    RelationCondition,
    SemanticCondition,
    TextCondition,
    normalise_expression_raw,
)
from .. import limits
from ..limits import SELF_REFERENCES

_MAX_EXHAUSTIVE_VARIABLES = 12
_SAMPLE_SIZE = 256


def _norm(text: Any) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).strip().lower()


def _is_self(reference: str) -> bool:
    return _norm(reference) in SELF_REFERENCES


def condition_key(condition: Any) -> str:
    """Normalised identity of a planned condition."""
    if isinstance(condition, MetadataCondition):
        return f"metadata:{condition.field}"
    if isinstance(condition, EntityCondition):
        if condition.entity_type == "person":
            return "person:self" if _is_self(condition.reference) else f"person:{_norm(condition.reference)}"
        return f"place:{_norm(condition.reference)}"
    if isinstance(condition, SemanticCondition):
        return f"{condition.facet}:{_norm(condition.concept)}"
    if isinstance(condition, TextCondition):
        return f"text:{_norm(condition.text)}"
    if isinstance(condition, RelationCondition):
        return f"relation:{_norm(condition.predicate)}"
    return "unknown"


def _value_matches(expected_value: str, actual_value: str) -> bool:
    """Concept-level match: one phrase contains the other."""
    expected, actual = _norm(expected_value), _norm(actual_value)
    if not expected or not actual:
        return False
    return expected in actual or actual in expected


def _key_matches(actual: Any, actual_key: str, expected_key: str) -> bool:
    """Whether planned *actual* satisfies the expectation *expected_key*."""
    expected_key = expected_key.strip()
    if expected_key == "relation":
        return isinstance(actual, RelationCondition)
    kind, separator, value = expected_key.partition(":")
    # A bare key ("雪山") names a concept; it is not a kind with an empty value.
    value = value.strip() if separator else expected_key
    if kind in ("capture_time", "metadata") or kind in ("camera_make", "camera_model", "media_type", "has_gps", "people_count"):
        field_name = value if kind == "metadata" else kind
        return isinstance(actual, MetadataCondition) and actual.field == field_name
    if kind == "camera":
        # Either camera fact satisfies "shot with <device>": model names usually
        # carry the product word, makes carry the vendor.
        return isinstance(actual, MetadataCondition) and actual.field in ("camera_make", "camera_model")
    if kind == "person":
        if not isinstance(actual, EntityCondition) or actual.entity_type != "person":
            return False
        if _is_self(value):
            return _is_self(actual.reference)
        return _value_matches(value, actual.reference)
    if kind == "place":
        return (
            isinstance(actual, EntityCondition)
            and actual.entity_type == "place"
            and _value_matches(value, actual.reference)
        )
    if kind == "text" or kind == "ocr":
        return isinstance(actual, TextCondition) and _value_matches(value, actual.text)
    if kind == "relation":
        if not isinstance(actual, RelationCondition):
            return False
        return _value_matches(value, actual.predicate) or _value_matches(value, actual.description)
    # A bare concept, or "<facet>:<concept>": any semantic condition with that concept.
    return isinstance(actual, SemanticCondition) and _value_matches(value, actual.concept)


@dataclass
class ConditionMatch:
    #: expected key -> condition ids (a key may legitimately occur twice, e.g.
    #: two time conditions joined by OR)
    matched: Dict[str, List[str]] = field(default_factory=dict)
    #: optional expectations the plan did satisfy (not counted in recall)
    matched_optional: Dict[str, List[str]] = field(default_factory=dict)
    missed: List[str] = field(default_factory=list)
    extra: List[Tuple[str, str]] = field(default_factory=list)  # (condition id, key)

    @property
    def recall(self) -> Optional[float]:
        hit = sum(len(ids) for ids in self.matched.values())
        total = hit + len(self.missed)
        return hit / total if total else None

    def labels(self) -> Dict[str, str]:
        """condition id -> expected key it satisfies."""
        return {
            condition_id: expected_key
            for expected_key, condition_ids in self.matched.items()
            for condition_id in condition_ids
        }


def match_conditions(
    plan: QueryPlanV3, expected_keys: Sequence[str], optional_keys: Sequence[str] = ()
) -> ConditionMatch:
    """Greedy one-to-one matching of expected keys to planned conditions.

    Required keys are matched first. Optional keys may be planned or not;
    when they are, they are neither a miss nor an invented condition.
    """
    result = ConditionMatch()
    used: set = set()
    for expected_key in expected_keys:
        found = None
        for condition in plan.conditions:
            if condition.id in used:
                continue
            if _key_matches(condition, condition_key(condition), expected_key):
                found = condition.id
                break
        if found is None:
            result.missed.append(expected_key)
        else:
            used.add(found)
            result.matched.setdefault(expected_key, []).append(found)
    for optional_key in optional_keys:
        for condition in plan.conditions:
            if condition.id not in used and _key_matches(
                condition, condition_key(condition), optional_key
            ):
                used.add(condition.id)
                result.matched_optional.setdefault(optional_key, []).append(condition.id)
                break
    result.extra = [
        (condition.id, condition_key(condition)) for condition in plan.conditions if condition.id not in used
    ]
    return result


# ── Truth-table logic equivalence ────────────────────────────────────────────
def _children(node: Any) -> List[Any]:
    if isinstance(node, dict):
        if node.get("child") is not None:
            return [node["child"]]
        return list(node.get("children") or [])
    child = getattr(node, "child", None)
    return [child] if child is not None else list(getattr(node, "children", []) or [])


def _op(node: Any) -> str:
    return str(node.get("op") if isinstance(node, dict) else getattr(node, "op", "")).lower()


def _ref(node: Any) -> str:
    return str(node.get("ref") if isinstance(node, dict) else getattr(node, "ref", ""))


def collect_variables(node: Any) -> List[str]:
    if _op(node) == "ref":
        return [_ref(node)]
    variables: List[str] = []
    for child in _children(node):
        variables.extend(collect_variables(child))
    return list(dict.fromkeys(variables))


def evaluate_expression(node: Any, assignment: Mapping[str, bool]) -> bool:
    """Two-valued evaluation of a raw (dict) or model expression tree."""
    op = _op(node)
    if op == "ref":
        return bool(assignment.get(_ref(node), False))
    if op == "not":
        return not evaluate_expression(_children(node)[0], assignment)
    if op == "and":
        return all(evaluate_expression(child, assignment) for child in _children(node))
    if op == "or":
        return any(evaluate_expression(child, assignment) for child in _children(node))
    raise ValueError(f"unsupported expression node {op!r}")


def logically_equivalent(left: Any, right: Any, assume_true: Sequence[str] = ()) -> bool:
    """True when both trees agree on every row of their joint truth table.

    With more than 12 variables the table is sampled deterministically
    (all-true, all-false, single-true and single-false rows plus 256 random
    rows), so the answer is a strong indication rather than a proof; plans
    this large do not occur in
    practice because of the condition limit.

    ``assume_true`` names optional conditions: only rows where they hold are
    compared, so an optional conjunct does not change the verdict while an
    optional condition under NOT still does.
    """
    left_raw = _as_raw(left)
    right_raw = _as_raw(right)
    variables = list(dict.fromkeys(collect_variables(left_raw) + collect_variables(right_raw)))
    if len(variables) <= _MAX_EXHAUSTIVE_VARIABLES:
        rows: List[Dict[str, bool]] = [
            dict(zip(variables, bits)) for bits in itertools.product([False, True], repeat=len(variables))
        ]
    else:
        rng = random.Random(20261209)
        rows = [dict.fromkeys(variables, True), dict.fromkeys(variables, False)]
        # Single-true and single-false rows separate AND/OR trees of different arity.
        rows += [{**dict.fromkeys(variables, False), name: True} for name in variables]
        rows += [{**dict.fromkeys(variables, True), name: False} for name in variables]
        rows += [
            {name: rng.random() < 0.5 for name in variables} for _ in range(_SAMPLE_SIZE)
        ]
    assumed = [name for name in assume_true if name in variables]
    if assumed:
        rows = [row for row in rows if all(row[name] for name in assumed)]
    return all(evaluate_expression(left_raw, row) == evaluate_expression(right_raw, row) for row in rows)


def _as_raw(node: Any) -> Dict[str, Any]:
    """Plain-dict expression from a model tree or a raw tree."""
    return normalise_expression_raw(
        node.model_dump() if hasattr(node, "model_dump") else node,
        max_depth=limits.MAX_EXPRESSION_DEPTH + 1,
    )


@dataclass
class PlannerComparison:
    condition_recall: Optional[float]
    matched: Dict[str, List[str]]
    missed: List[str]
    extra_required: List[str]
    extra_optional: List[str]
    logic_equivalent: bool
    preference_matched: bool
    expected_preferences: List[str]
    matched_optional: Dict[str, List[str]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "condition_recall": self.condition_recall,
            "matched": self.matched,
            "matched_optional": self.matched_optional,
            "missed_expected": self.missed,
            "extra_required": self.extra_required,
            "extra_optional": self.extra_optional,
            "logic_equivalent": self.logic_equivalent,
            "preference_matched": self.preference_matched,
            "expected_preferences": self.expected_preferences,
        }


def compare_plan(
    plan: QueryPlanV3,
    expected_conditions: Sequence[str],
    expected_logic: Any,
    expected_preferences: Optional[Sequence[str]] = None,
    expected_optional: Optional[Sequence[str]] = None,
) -> PlannerComparison:
    """Compare one planned plan with the benchmark expectation."""
    expected_conditions = list(expected_conditions)
    match = match_conditions(plan, expected_conditions, list(expected_optional or []))
    expected_raw = normalise_expression_raw(
        expected_logic if not isinstance(expected_logic, str) else {"op": expected_logic, "children": expected_conditions}
    )
    # Relabel planned condition ids by the expected key they matched; unmatched
    # planned conditions keep a private variable so they cannot cancel out.
    labels: Dict[str, str] = match.labels()
    for optional_key, condition_ids in match.matched_optional.items():
        for condition_id in condition_ids:
            labels[condition_id] = optional_key
    for condition_id, key in match.extra:
        labels[condition_id] = f"#unmatched:{condition_id}:{key}"

    def relabel(node: Any) -> Any:
        if isinstance(node, dict):
            node = dict(node)
            if str(node.get("op", "")).lower() == "ref":
                return {"op": "ref", "ref": labels.get(str(node.get("ref")), str(node.get("ref")))}
            for name in ("child", "children"):
                if node.get(name) is not None:
                    node[name] = (
                        [relabel(item) for item in node[name]]
                        if isinstance(node[name], list)
                        else relabel(node[name])
                    )
            return node
        if isinstance(node, RefNode):
            return {"op": "ref", "ref": labels.get(node.ref, node.ref)}
        if isinstance(node, NotNode):
            return {"op": "not", "child": relabel(node.child)}
        if isinstance(node, GroupNode):
            return {"op": node.op, "children": [relabel(child) for child in node.children]}
        return node

    actual_raw = relabel(_as_raw(plan.expression))
    equivalent = bool(expected_conditions) and logically_equivalent(
        actual_raw, expected_raw, assume_true=list(match.matched_optional)
    )

    required_ids = set(plan.required_condition_ids())
    extra_required = [condition_id for condition_id, _ in match.extra if condition_id in required_ids]
    extra_optional = [condition_id for condition_id, _ in match.extra if condition_id not in required_ids]
    expected_preferences = list(expected_preferences or [])
    if expected_preferences:
        by_id = plan.condition_by_id()
        preference_conditions = [by_id[ref] for ref in plan.preference_ids() if ref in by_id]
        preference_matched = all(
            any(_key_matches(condition, condition_key(condition), expected) for condition in preference_conditions)
            for expected in expected_preferences
        )
    else:
        preference_matched = not extra_optional
    return PlannerComparison(
        condition_recall=match.recall,
        matched=dict(match.matched),
        missed=list(match.missed),
        extra_required=extra_required,
        extra_optional=extra_optional,
        logic_equivalent=equivalent,
        preference_matched=preference_matched,
        expected_preferences=expected_preferences,
        matched_optional={key: list(ids) for key, ids in match.matched_optional.items()},
    )
