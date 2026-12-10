"""Engine-agnostic search benchmark: datasets, metrics, planner comparison.

Everything here is pure Python (no database, no network) so V2 and V3 can be
measured with the same data and the same code.
"""
from .compare import (
    ConditionMatch,
    PlannerComparison,
    collect_variables,
    compare_plan,
    condition_key,
    evaluate_expression,
    logically_equivalent,
    match_conditions,
)
from .dataset import (
    BenchmarkQuery,
    BenchmarkQuerySet,
    CoreCompositeCase,
    SyntheticPhoto,
    load_core_composite_case,
    load_query_set,
)
from .metrics import (
    candidate_recall_at_k,
    mrr,
    ndcg_at_k,
    percentile,
    precision_at_k,
    rate,
    recall_at_k,
    required_condition_violation_rate,
    schema_valid_rate,
    zero_result_rate,
)
from .runner import (
    GROUP_CONVENTION,
    EngineRunResult,
    PlannerRunRecord,
    build_report,
    evaluate_planner,
    render_markdown_report,
    summarize_by_group,
    summarize_planner_runs,
)
from .engine_runner import (  # noqa: E402
    EngineQueryRun,
    TimedEmbed,
    run_engine_benchmark,
    summarize_engine_runs,
)
from .full_run import (  # noqa: E402
    FullRunConfig,
    build_engine_factory,
    render_full_markdown,
    run_full_benchmark,
)

__all__ = [
    "BenchmarkQuery",
    "BenchmarkQuerySet",
    "ConditionMatch",
    "CoreCompositeCase",
    "EngineQueryRun",
    "EngineRunResult",
    "FullRunConfig",
    "GROUP_CONVENTION",
    "PlannerComparison",
    "PlannerRunRecord",
    "SyntheticPhoto",
    "build_report",
    "build_engine_factory",
    "candidate_recall_at_k",
    "collect_variables",
    "compare_plan",
    "condition_key",
    "evaluate_expression",
    "evaluate_planner",
    "load_core_composite_case",
    "load_query_set",
    "logically_equivalent",
    "match_conditions",
    "mrr",
    "ndcg_at_k",
    "percentile",
    "precision_at_k",
    "rate",
    "recall_at_k",
    "render_markdown_report",
    "render_full_markdown",
    "required_condition_violation_rate",
    "run_engine_benchmark",
    "run_full_benchmark",
    "schema_valid_rate",
    "summarize_by_group",
    "summarize_engine_runs",
    "summarize_planner_runs",
    "zero_result_rate",
]
