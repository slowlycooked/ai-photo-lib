"""Benchmark runner and reports.

``evaluate_planner`` drives any object exposing ``plan(query, *, settings,
now, timezone, ...)`` like :class:`~..planner.V3QueryPlanner`, so a fake
planner in tests and the real planner in the CLI share one code path.

Numbers are only produced where something was actually measured. Everything
else stays ``None`` and is rendered as ``NOT RUN``.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .compare import PlannerComparison, compare_plan
from .dataset import BenchmarkQuery, BenchmarkQuerySet
from .metrics import percentile, rate

GROUP_CONVENTION = "matched; and separately matched + partial_match (in that order)"


@dataclass
class EngineRunResult:
    """What one engine returned for one query (used from Milestone 3 on)."""

    query_id: str
    matched_ids: List[str] = field(default_factory=list)
    partial_ids: List[str] = field(default_factory=list)
    excluded_ids: List[str] = field(default_factory=list)
    candidate_ids: List[str] = field(default_factory=list)
    evidence: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    planner_invocation_count: int = 0
    latencies_ms: Dict[str, int] = field(default_factory=dict)
    degraded: bool = False
    debug: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PlannerRunRecord:
    query: BenchmarkQuery
    outcome: Any  # PlannerOutcome
    comparison: Optional[PlannerComparison]


def evaluate_planner(
    planner: Any,
    query_set: BenchmarkQuerySet,
    *,
    settings: Mapping[str, Any],
    project_id: Optional[int] = None,
    baseline_target: Any = None,
) -> List[PlannerRunRecord]:
    """Plan every query once and compare each plan with its expectation."""
    now = query_set.reference_now()
    records: List[PlannerRunRecord] = []
    for query in query_set.queries:
        outcome = planner.plan(
            query.query,
            settings=dict(settings),
            now=now,
            timezone=query_set.timezone,
            project_id=project_id,
            baseline_target=baseline_target,
        )
        comparison = (
            None
            if outcome.degraded
            else compare_plan(
                outcome.plan,
                query.expected_conditions,
                query.expected_logic,
                query.expected_preferences,
                query.optional_conditions,
            )
        )
        records.append(PlannerRunRecord(query=query, outcome=outcome, comparison=comparison))
    return records


def summarize_planner_runs(records: Sequence[PlannerRunRecord]) -> Dict[str, Any]:
    """Planner metrics for one group of runs. Unmeasurable values stay None."""
    valid = [record for record in records if record.comparison is not None]
    expected_total = sum(len(record.query.expected_conditions) for record in records)
    matched_total = sum(
        sum(len(ids) for ids in record.comparison.matched.values()) for record in valid
    )
    preference_queries = [record for record in valid if record.query.expected_preferences]
    latencies = [record.outcome.diagnostics.latency_ms for record in records]
    summary: Dict[str, Any] = {
        "queries": len(records),
        "valid_plans": len(valid),
        "degraded_plans": len(records) - len(valid),
        "schema_valid_rate": rate(len(valid), len(records)),
        "condition_recall": rate(matched_total, expected_total),
        "logic_accuracy": rate(
            sum(1 for record in valid if record.comparison.logic_equivalent), len(records)
        ),
        "preference_accuracy": rate(
            sum(1 for record in preference_queries if record.comparison.preference_matched),
            len(preference_queries),
        ),
        "invented_required_conditions": sum(
            len(record.comparison.extra_required) for record in valid
        ),
        "degraded_reasons": dict(
            Counter(
                record.outcome.diagnostics.reason.value
                for record in records
                if record.outcome.degraded and record.outcome.diagnostics.reason
            )
        ),
        "planner_calls_total": sum(record.outcome.diagnostics.invocation_count for record in records),
        "single_invocation_rate": rate(
            sum(1 for record in records if record.outcome.diagnostics.invocation_count == 1),
            len(records),
        ),
        "repairs": sum(record.outcome.diagnostics.repair_count for record in records),
        "latency_ms_p50": percentile(latencies, 50),
        "latency_ms_p95": percentile(latencies, 95),
    }
    return summary


def summarize_by_group(records: Sequence[PlannerRunRecord]) -> Dict[str, Any]:
    """Overall, per split and per capability, so hard groups cannot hide."""
    groups: Dict[str, List[PlannerRunRecord]] = {"all": list(records)}
    for split in ("dev", "holdout"):
        groups[f"split:{split}"] = [record for record in records if record.query.split == split]
    capabilities: Dict[str, List[PlannerRunRecord]] = {}
    for record in records:
        capabilities.setdefault(record.query.capability or "uncategorised", []).append(record)
    for name, items in sorted(capabilities.items()):
        groups[f"capability:{name}"] = items
    return {name: summarize_planner_runs(items) for name, items in groups.items() if items}


NOT_RUN = "NOT RUN"


def build_report(engines: Mapping[str, Mapping[str, Any]], meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Assemble the V2/V3 comparison in the shape of plan 五.5.3."""
    metrics = [
        ("Planner Schema Valid Rate", "schema_valid_rate"),
        ("Planner Condition Recall", "condition_recall"),
        ("Planner Logic Accuracy", "logic_accuracy"),
        ("Invented Required Conditions", "invented_required_conditions"),
        ("Planner Calls", "planner_calls_total"),
        ("Single-Invocation Rate", "single_invocation_rate"),
        ("Planner Latency P50 (ms)", "latency_ms_p50"),
        ("Planner Latency P95 (ms)", "latency_ms_p95"),
    ]
    return {
        "meta": dict(meta or {}, group_convention=GROUP_CONVENTION),
        "metrics": [{"label": label, "key": key} for label, key in metrics],
        "engines": {name: dict(summary) for name, summary in engines.items()},
    }


def _format(value: Any) -> str:
    if value is None:
        return NOT_RUN
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def render_markdown_report(report: Mapping[str, Any]) -> str:
    engines = list(report["engines"].items())
    lines: List[str] = ["| Metric | " + " | ".join(name for name, _ in engines) + " | Status |"]
    lines.append("| --- | " + " | ".join("---" for _ in engines) + " | --- |")
    for metric in report["metrics"]:
        cells = [_format(summary.get(metric["key"])) for _, summary in engines]
        measured = sum(1 for _, summary in engines if summary.get(metric["key"]) is not None)
        status = "Measured" if measured == len(engines) and engines else "Partial" if measured else "Pending"
        lines.append(f"| {metric['label']} | " + " | ".join(cells) + f" | {status} |")
    meta = report.get("meta") or {}
    if meta:
        lines.append("")
        lines.append("Conditions: " + ", ".join(f"{key}={value}" for key, value in meta.items()))
    return "\n".join(lines)
