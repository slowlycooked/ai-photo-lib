"""Full-mode benchmark: run the whole V3 engine for every query and summarise.

The runner knows nothing about databases or models: the caller hands it a
factory that builds one engine per query (fresh planner, so no plan is reused)
and, optionally, a baseline function that returns ``(total, top_ids,
latency_ms)`` for another engine. Numbers are only produced where something
was measured; quality metrics that need relevance labels stay ``None``.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from .dataset import BenchmarkQuerySet
from .metrics import mean, percentile, rate

StageClock = Callable[[], float]


@dataclass
class EngineQueryRun:
    query_id: str
    split: str
    capability: str
    query: str
    ok: bool = True
    error: str = ""
    degraded: bool = False
    degraded_reason: Optional[str] = None
    planner_invocation_count: int = 0
    planner_cache_hit: bool = False
    matched_ids: List[int] = field(default_factory=list)
    partial_ids: List[int] = field(default_factory=list)
    evaluated: int = 0
    candidate_count: int = 0
    counts_exact: Optional[bool] = None
    truncated: Optional[bool] = None
    unbound_codes: List[str] = field(default_factory=list)
    unknown_conditions: Dict[str, int] = field(default_factory=dict)
    latencies_ms: Dict[str, int] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    execution_plan: Dict[str, Any] = field(default_factory=dict)
    baseline_total: Optional[int] = None
    baseline_top_ids: List[int] = field(default_factory=list)
    baseline_latency_ms: Optional[int] = None
    baseline_error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = dict(self.__dict__)
        # The full lists stay out of the report; the counts do not.
        data["matched_count"] = len(self.matched_ids)
        data["partial_count"] = len(self.partial_ids)
        data["matched_top_ids"] = self.matched_ids[:20]
        data["partial_top_ids"] = self.partial_ids[:20]
        del data["matched_ids"], data["partial_ids"]
        return data


EngineFactory = Callable[[], Any]
Baseline = Callable[[str], Dict[str, Any]]


class TimedEmbed:
    """Embedding wrapper that adds up the time spent in the embedding model."""

    def __init__(self, inner: Callable[..., Any], clock: StageClock = time.monotonic) -> None:
        self.inner = inner
        self._clock = clock
        self.elapsed_ms = 0

    def __call__(self, texts, **kwargs):  # noqa: ANN001, ANN003
        started = self._clock()
        try:
            return self.inner(list(texts), **kwargs)
        finally:
            self.elapsed_ms += int(round((self._clock() - started) * 1000))


def run_engine_benchmark(
    engine_factory: EngineFactory,
    query_set: BenchmarkQuerySet,
    *,
    split: str = "all",
    baseline: Optional[Baseline] = None,
    progress: Optional[Callable[[int, int, EngineQueryRun], None]] = None,
    clock: StageClock = time.monotonic,
) -> List[EngineQueryRun]:
    """Run every selected query once through a fresh engine."""
    selected = [query for query in query_set.queries if split == "all" or query.split == split]
    runs: List[EngineQueryRun] = []
    for index, query in enumerate(selected, start=1):
        run = EngineQueryRun(query.query_id, query.split, query.capability or "uncategorised", query.query)
        try:
            started = clock()
            outcome = engine_factory().search(query.query)
            run.latencies_ms = dict(outcome.latencies_ms)
            run.latencies_ms.setdefault("total", int(round((clock() - started) * 1000)))
            run.degraded = bool(outcome.degraded)
            run.degraded_reason = outcome.planner.reason if outcome.planner.status == "degraded" else None
            run.planner_invocation_count = int(outcome.planner.invocation_count)
            run.planner_cache_hit = bool(outcome.planner.cache_hit)
            run.matched_ids = [int(value) for value in outcome.matched_ids]
            run.partial_ids = [int(value) for value in outcome.partial_ids]
            run.evaluated = len(outcome.evaluations)
            run.candidate_count = len(outcome.execution.candidate_ids)
            run.counts_exact = bool(outcome.counts_exact)
            run.truncated = bool(outcome.execution.stats.retrieval_truncated)
            run.unbound_codes = sorted({str(item.get("code") or "") for item in outcome.interpretation.get("unbound", [])})
            evaluation = _summary(outcome)
            run.unknown_conditions = dict(evaluation.get("unknown_conditions") or {})
            run.warnings = list(outcome.warnings)
            run.execution_plan = outcome.execution.compiled.to_dict()
        except Exception as exc:  # noqa: BLE001 - a failed query is reported, never skipped silently
            run.ok = False
            run.error = f"{type(exc).__name__}: {exc}"[:300]
        if baseline is not None and run.ok:
            try:
                measured = baseline(query.query)
                run.baseline_total = measured.get("total")
                run.baseline_top_ids = [int(value) for value in measured.get("top_ids") or []]
                run.baseline_latency_ms = measured.get("latency_ms")
            except Exception as exc:  # noqa: BLE001
                run.baseline_error = f"{type(exc).__name__}: {exc}"[:300]
        runs.append(run)
        if progress is not None:
            progress(index, len(selected), run)
    return runs


def _summary(outcome: Any) -> Dict[str, Any]:
    from ..evidence import summarize_evaluations

    return summarize_evaluations(outcome.evaluations)


def _latency(runs: Sequence[EngineQueryRun], stage: str) -> List[float]:
    values = [float(run.latencies_ms[stage]) for run in runs if run.ok and stage in run.latencies_ms]
    return values


def summarize_engine_runs(runs: Sequence[EngineQueryRun]) -> Dict[str, Any]:
    """Measured counts and latencies. Label-dependent quality stays None."""
    ok = [run for run in runs if run.ok]
    non_model = [
        float(run.latencies_ms.get("total", 0)) - float(run.latencies_ms.get("planner", 0)) - float(run.latencies_ms.get("embedding", 0))
        for run in ok
    ]
    totals = _latency(ok, "total")
    baseline = [run for run in ok if run.baseline_latency_ms is not None]
    overlaps = [
        len(set(run.matched_ids[:10]) & set(run.baseline_top_ids[:10])) / max(1, min(10, len(run.baseline_top_ids[:10]) or 10))
        for run in baseline
    ]
    return {
        "queries": len(runs),
        "ok": len(ok),
        "errors": len(runs) - len(ok),
        "degraded": sum(1 for run in ok if run.degraded),
        "degraded_rate": rate(sum(1 for run in ok if run.degraded), len(ok)),
        "degraded_reasons": _count(run.degraded_reason for run in ok if run.degraded),
        "complete_match_queries": sum(1 for run in ok if run.matched_ids),
        "partial_only_queries": sum(1 for run in ok if not run.matched_ids and run.partial_ids),
        "zero_result_queries": sum(1 for run in ok if not run.matched_ids and not run.partial_ids),
        "zero_result_rate": rate(sum(1 for run in ok if not run.matched_ids and not run.partial_ids), len(ok)),
        "complete_match_rate": rate(sum(1 for run in ok if run.matched_ids), len(ok)),
        "exact_count_share": rate(sum(1 for run in ok if run.counts_exact), len(ok)),
        "truncated_share": rate(sum(1 for run in ok if run.truncated), len(ok)),
        "planner_calls_total": sum(run.planner_invocation_count for run in ok),
        "single_invocation_rate": rate(sum(1 for run in ok if run.planner_invocation_count == 1), len(ok)),
        "unbound_codes": _count(code for run in ok for code in run.unbound_codes),
        "median_matched": percentile([len(run.matched_ids) for run in ok], 50),
        "median_partial": percentile([len(run.partial_ids) for run in ok], 50),
        "median_candidates": percentile([len(run.matched_ids) + len(run.partial_ids) for run in ok], 50),
        "latency_ms": {stage: {"p50": percentile(_latency(ok, stage), 50), "p95": percentile(_latency(ok, stage), 95)}
                       for stage in ("planner", "grounding", "embedding", "scope_sql", "retrieval", "evidence", "evaluation", "ranking", "total")},
        "non_model_ms": {"p50": percentile(non_model, 50), "p95": percentile(non_model, 95)},
        "baseline": {
            "queries": len(baseline),
            "zero_result_queries": sum(1 for run in baseline if not run.baseline_total),
            "latency_ms": {"p50": percentile([float(run.baseline_latency_ms or 0) for run in baseline], 50),
                           "p95": percentile([float(run.baseline_latency_ms or 0) for run in baseline], 95)},
            "overlap_at_10_mean": mean(overlaps),
            "errors": sum(1 for run in ok if run.baseline_error),
        },
        "not_run": [
            "Precision@10, Recall@50, NDCG@20: need relevance labels for real photos",
            "Required condition violation rate: needs labelled violations",
        ],
    }


def _count(values) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for value in values:
        if value:
            counts[str(value)] = counts.get(str(value), 0) + 1
    return dict(sorted(counts.items(), key=lambda item: -item[1]))


__all__ = ["EngineQueryRun", "TimedEmbed", "run_engine_benchmark", "summarize_engine_runs"]
