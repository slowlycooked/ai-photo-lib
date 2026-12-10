"""Three-valued evaluation of a LogicNode over per-condition evidence.

Kleene logic: ``matched`` = true, ``unknown`` = undefined, ``contradicted``
and ``uncertain`` = false for tree purposes (uncertain is surfaced separately
so the engine can rank it above a hard negative).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from .plan_v3 import LogicNode

TRUE = "matched"
UNDEFINED = "unknown"
FALSE = "contradicted"


@dataclass(frozen=True)
class TristateResult:
    value: str  # TRUE / UNDEFINED / FALSE
    matched_refs: tuple
    unknown_refs: tuple
    contradicted_refs: tuple

    @property
    def satisfied(self) -> bool:
        return self.value == TRUE

    @property
    def partial(self) -> bool:
        return self.value == UNDEFINED


def _condition_status(evidence: Dict[str, str], ref: str) -> str:
    status = str(evidence.get(ref, "unknown") or "unknown").lower()
    if status == "matched":
        return TRUE
    if status in ("contradicted", "uncertain"):
        return FALSE
    return UNDEFINED  # unknown and anything else


def evaluate_logic_node(
    node: LogicNode,
    evidence: Dict[str, str],
) -> TristateResult:
    """Kleene three-valued evaluation of the condition tree.

    ``evidence`` maps condition_id → status string (matched / uncertain /
    contradicted / unknown). Missing ids count as unknown.
    """
    matched: list[str] = []
    unknown: list[str] = []
    contradicted: list[str] = []

    def _visit(n: LogicNode) -> str:
        if n.ref is not None:
            status = _condition_status(evidence, n.ref)
            if status == TRUE:
                matched.append(n.ref)
            elif status == FALSE:
                contradicted.append(n.ref)
            else:
                unknown.append(n.ref)
            return status

        if n.not_ is not None:
            inner = _visit(n.not_)
            if inner == TRUE:
                return FALSE
            if inner == FALSE:
                return TRUE
            return UNDEFINED

        if n.and_:
            values = [_visit(child) for child in n.and_]
            if FALSE in values:
                return FALSE
            if UNDEFINED in values:
                return UNDEFINED
            return TRUE

        if n.or_:
            values = [_visit(child) for child in n.or_]
            if TRUE in values:
                return TRUE
            if UNDEFINED in values:
                return UNDEFINED
            return FALSE

        # Empty node (shouldn't happen after validation) — unknown.
        return UNDEFINED

    value = _visit(node)
    return TristateResult(
        value=value,
        matched_refs=tuple(matched),
        unknown_refs=tuple(unknown),
        contradicted_refs=tuple(contradicted),
    )
