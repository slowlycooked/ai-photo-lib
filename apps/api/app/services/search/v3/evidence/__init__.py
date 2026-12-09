"""Condition-level evidence: three-valued logic, result groups, fact evidence."""
from .boolean_logic import LeafOutcome, TriState, evaluate_expression, expression_text, leaf_outcomes, tri_state
from .evaluator import (
    GROUP_EXCLUDED,
    GROUP_MATCHED,
    GROUP_PARTIAL,
    RESULT_GROUPS,
    PartialMatchPolicy,
    PhotoEvaluation,
    by_group,
    evaluate_candidates,
    evaluate_photo,
    summarize_evaluations,
)
from .facts import FactEvaluator, FactRows, observed_people_count, time_holds

__all__ = [
    "GROUP_EXCLUDED",
    "GROUP_MATCHED",
    "GROUP_PARTIAL",
    "RESULT_GROUPS",
    "FactEvaluator",
    "FactRows",
    "LeafOutcome",
    "PartialMatchPolicy",
    "PhotoEvaluation",
    "TriState",
    "by_group",
    "evaluate_candidates",
    "evaluate_expression",
    "evaluate_photo",
    "expression_text",
    "leaf_outcomes",
    "observed_people_count",
    "summarize_evaluations",
    "time_holds",
    "tri_state",
]
