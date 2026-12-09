"""Execution engine: predicate pushdown, candidate retrieval, evidence collection."""
from .compiler import CompiledPlan, compile_plan, pushdown_predicates, strict_scope_ids
from .executor import ExecutionResult, V3Executor

__all__ = [
    "CompiledPlan",
    "ExecutionResult",
    "V3Executor",
    "compile_plan",
    "pushdown_predicates",
    "strict_scope_ids",
]
