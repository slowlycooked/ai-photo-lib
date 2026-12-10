"""Three-valued boolean evaluation of a QueryPlan V3 expression tree.

``uncertain`` and ``unknown`` evidence both map to UNKNOWN here; the original
status stays on the evidence record. The evaluator is total: a condition with
no evidence at all is UNKNOWN, never FALSE.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, List, Optional, Sequence, Tuple

from .....photo_understanding.evidence import CONTRADICTED, MATCHED

StatusLookup = Callable[[str], Optional[str]]


class TriState(str, Enum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


def tri_state(status: Any) -> TriState:
    """Evidence status → truth value."""
    text = str(status or "").strip().lower()
    if text == MATCHED:
        return TriState.TRUE
    if text == CONTRADICTED:
        return TriState.FALSE
    return TriState.UNKNOWN


def node_parts(node: Any) -> Tuple[str, Optional[str], Optional[Any], Optional[List[Any]]]:
    """``(op, ref, child, children)`` for a model node or a plain dict."""
    if isinstance(node, dict):
        op = str(node.get("op") or "").strip().lower()
        if not op and node.get("ref") is not None:
            op = "ref"
        ref = node.get("ref") if op == "ref" else None
        children = node.get("children")
        return (
            op,
            str(ref) if ref is not None else None,
            node.get("child"),
            list(children) if isinstance(children, list) else None,
        )
    op = str(getattr(node, "op", "") or "").strip().lower()
    ref = getattr(node, "ref", None) if op == "ref" else None
    children = getattr(node, "children", None)
    return (
        op,
        str(ref) if ref is not None else None,
        getattr(node, "child", None),
        list(children) if isinstance(children, list) else None,
    )


def _and(values: Sequence[TriState]) -> TriState:
    if not values:
        return TriState.TRUE
    if any(value == TriState.FALSE for value in values):
        return TriState.FALSE
    if any(value == TriState.UNKNOWN for value in values):
        return TriState.UNKNOWN
    return TriState.TRUE


def _or(values: Sequence[TriState]) -> TriState:
    if not values:
        return TriState.FALSE
    if any(value == TriState.TRUE for value in values):
        return TriState.TRUE
    if any(value == TriState.UNKNOWN for value in values):
        return TriState.UNKNOWN
    return TriState.FALSE


def evaluate_expression(expression: Any, status_of: StatusLookup) -> TriState:
    """Evaluate the tree. ``status_of`` returns an evidence status or None."""
    op, ref, child, children = node_parts(expression)
    if op == "ref":
        return tri_state(status_of(ref)) if ref is not None else TriState.UNKNOWN
    if op == "not":
        if child is None:
            return TriState.UNKNOWN
        inner = evaluate_expression(child, status_of)
        if inner == TriState.UNKNOWN:
            return TriState.UNKNOWN
        return TriState.FALSE if inner == TriState.TRUE else TriState.TRUE
    if op == "and":
        return _and([evaluate_expression(item, status_of) for item in children or []])
    if op == "or":
        return _or([evaluate_expression(item, status_of) for item in children or []])
    return TriState.UNKNOWN


@dataclass(frozen=True)
class LeafOutcome:
    """One condition occurrence, with the polarity the query asks for."""

    condition_id: str
    polarity: int  # +1: the condition is wanted; -1: it sits under an odd number of NOTs
    status: str  # raw evidence status ("" when there is none)
    state: TriState  # value of this leaf for the query

    @property
    def positive(self) -> bool:
        return self.state == TriState.TRUE

    @property
    def against(self) -> bool:
        return self.state == TriState.FALSE


def leaf_outcomes(expression: Any, status_of: StatusLookup) -> List[LeafOutcome]:
    """Every condition occurrence in tree order, deduplicated by (id, polarity)."""
    outcomes: List[LeafOutcome] = []
    seen = set()

    def walk(node: Any, polarity: int) -> None:
        op, ref, child, children = node_parts(node)
        if op == "ref":
            if ref is None or (ref, polarity) in seen:
                return
            seen.add((ref, polarity))
            status = status_of(ref)
            state = tri_state(status)
            if polarity < 0 and state != TriState.UNKNOWN:
                state = TriState.FALSE if state == TriState.TRUE else TriState.TRUE
            outcomes.append(LeafOutcome(ref, polarity, str(status or ""), state))
        elif op == "not" and child is not None:
            walk(child, -polarity)
        elif op in {"and", "or"}:
            for item in children or []:
                walk(item, polarity)

    walk(expression, 1)
    return outcomes


def expression_text(expression: Any) -> str:
    """Compact, stable rendering of the tree for traces and tests."""
    op, ref, child, children = node_parts(expression)
    if op == "ref":
        return str(ref)
    if op == "not":
        return f"NOT ({expression_text(child)})"
    if op in {"and", "or"}:
        return "(" + f" {op.upper()} ".join(expression_text(item) for item in children or []) + ")"
    return "?"
