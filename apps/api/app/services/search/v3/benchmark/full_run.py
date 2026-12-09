"""Full-mode run: one fresh V3 engine per query, optional baseline per query.

Dependencies are injected (session, embedding function, planner settings), so
the same code is exercised by tests with fakes and by the CLI against a real,
read-only database. The V2 baseline is built by the caller: this package must
not import the V2 pipeline.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional

from ..cache import EmbeddingCache
from ..engine import V3SearchEngine
from ..planner import V3QueryPlanner
from ..settings import V3SearchSettings
from .dataset import BenchmarkQuerySet
from .engine_runner import Baseline, EngineQueryRun, TimedEmbed, run_engine_benchmark, summarize_engine_runs


@dataclass
class FullRunConfig:
    project_id: int
    planner_settings: Mapping[str, Any]
    v3_settings: V3SearchSettings
    embed_cfg: Optional[Mapping[str, Any]]
    session: Any
    embed_fn: Optional[Callable[..., Any]]
    baseline: Optional[Baseline] = None
    preset: str = "full"
    legacy_fallback: bool = True
    after_query: Optional[Callable[[], None]] = None
    #: Transport of the per-query planner. None means the real HTTP client.
    planner_transport: Optional[Callable[..., Any]] = None


def build_engine_factory(config: FullRunConfig, holder: Dict[str, Any]) -> Callable[[], V3SearchEngine]:
    """One engine per call: a fresh planner (no plan reuse) around a shared
    embedding cache whose time in the model is measured per query."""
    cache = (
        EmbeddingCache(config.embed_fn, ttl_seconds=config.v3_settings.embedding_cache_ttl_seconds)
        if config.embed_fn is not None
        else None
    )

    def factory() -> V3SearchEngine:
        timed = TimedEmbed(cache) if cache is not None else None
        holder["timed"] = timed
        return V3SearchEngine(
            config.session,
            project_id=config.project_id,
            settings=config.v3_settings,
            planner=V3QueryPlanner(preset=config.preset, transport=config.planner_transport)
            if config.planner_transport is not None
            else V3QueryPlanner(preset=config.preset),
            planner_settings=config.planner_settings,
            embed_cfg=config.embed_cfg,
            embed_fn=timed,
            legacy_fallback=config.legacy_fallback,
        )

    return factory


def run_full_benchmark(
    config: FullRunConfig,
    query_set: BenchmarkQuerySet,
    *,
    split: str = "all",
    clock: Callable[[], float] = time.monotonic,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Run every selected query and return the complete report."""
    holder: Dict[str, Any] = {}
    factory = build_engine_factory(config, holder)

    def progress(index: int, total: int, run: EngineQueryRun) -> None:
        timed = holder.get("timed")
        run.latencies_ms["embedding"] = int(timed.elapsed_ms) if timed is not None else 0
        if config.after_query is not None:
            config.after_query()
        if log is not None:
            state = "ok" if run.ok else f"ERROR {run.error}"
            log(
                f"[{index}/{total}] {run.query_id} {state} degraded={run.degraded} "
                f"matched={len(run.matched_ids)} partial={len(run.partial_ids)} "
                f"planner={run.latencies_ms.get('planner')}ms total={run.latencies_ms.get('total')}ms"
            )

    runs = run_engine_benchmark(factory, query_set, split=split, baseline=config.baseline, progress=progress, clock=clock)
    summary = summarize_engine_runs(runs)
    return {
        "meta": {
            "mode": "full",
            "project_id": config.project_id,
            "split": split,
            "planner_model": config.planner_settings.get("model_name"),
            "planner_endpoint_configured": bool(config.planner_settings.get("endpoint_url")),
            "preset": config.preset,
            "legacy_fallback": config.legacy_fallback,
            "embedding_configured": config.embed_cfg is not None,
            "v3_settings": config.v3_settings.to_dict(),
            "queries": len(runs),
            "reference_now": query_set.now,
            "timezone": query_set.timezone,
            "baseline": "caller-supplied (V2 unless stated otherwise)",
        },
        "summary": summary,
        "by_split": {name: summarize_engine_runs([run for run in runs if run.split == name]) for name in sorted({run.split for run in runs})},
        "per_query": [run.to_dict() for run in runs],
    }


def render_full_markdown(report: Mapping[str, Any]) -> str:
    """V2 / V3 table in the shape of plan section 5.5.3; unmeasured = NOT RUN."""
    summary = report["summary"]
    latency = summary["latency_ms"]
    baseline = summary["baseline"]
    meta = report["meta"]

    def cell(value: Any) -> str:
        if value is None:
            return "NOT RUN"
        if isinstance(value, float):
            return f"{value:.3f}" if abs(value) <= 1.5 else f"{value:.0f}"
        return str(value)

    rows = [
        ("Queries", summary["queries"], baseline["queries"], "Measured"),
        ("Errors", summary["errors"], baseline["errors"], "Measured"),
        ("Degraded plans", f"{summary['degraded']} ({cell(summary.get('degraded_rate'))})", "—", "Measured"),
        ("Queries with a complete match", summary["complete_match_queries"], "—", "Measured"),
        ("Zero-result queries", summary["zero_result_queries"], baseline["zero_result_queries"], "Measured"),
        ("Median results per query", summary["median_candidates"], "—", "Measured"),
        ("Planner calls (total)", summary["planner_calls_total"], "—", "Measured"),
        ("Single-invocation rate", cell(summary["single_invocation_rate"]), "—", "Measured"),
        ("Complete-match count exact (share)", cell(summary["exact_count_share"]), "—", "Measured"),
        ("Retrieval truncated (share)", cell(summary["truncated_share"]), "—", "Measured"),
        ("Cold search latency P50 (ms)", cell(latency["total"]["p50"]), cell(baseline["latency_ms"]["p50"]), "Measured"),
        ("Cold search latency P95 (ms)", cell(latency["total"]["p95"]), cell(baseline["latency_ms"]["p95"]), "Measured"),
        ("Non-model overhead P50 (ms)", cell(summary["non_model_ms"]["p50"]), "—", "Measured"),
        ("Non-model overhead P95 (ms)", cell(summary["non_model_ms"]["p95"]), "—", "Measured"),
        ("Planner latency P50 / P95 (ms)", f"{cell(latency['planner']['p50'])} / {cell(latency['planner']['p95'])}", "—", "Measured"),
        ("Embedding latency P50 / P95 (ms)", f"{cell(latency['embedding']['p50'])} / {cell(latency['embedding']['p95'])}", "—", "Measured"),
        ("Top-10 overlap with baseline (mean share)", cell(baseline["overlap_at_10_mean"]), "—", "Measured (overlap, not quality)"),
        ("Precision@10", None, None, "NOT RUN: needs relevance labels"),
        ("Recall@50", None, None, "NOT RUN: needs relevance labels"),
        ("NDCG@20", None, None, "NOT RUN: needs relevance labels"),
        ("Required condition violation rate", None, None, "NOT RUN: needs labelled violations"),
    ]
    lines = [f"Search Engine V3 full run — project {meta['project_id']}, split {meta['split']}, planner {meta.get('planner_model')}", "",
             "| Metric | V3 | Baseline | Status |", "| --- | --- | --- | --- |"]
    lines += [f"| {label} | {cell(v3)} | {cell(base) if base != '—' else '—'} | {status} |" for label, v3, base, status in rows]
    codes = summary.get("unbound_codes") or {}
    if codes:
        lines += [
            "",
            "Unbound entity codes: " + ", ".join(f"{key} ({value})" for key, value in codes.items()),
        ]
    reasons = summary.get("degraded_reasons") or {}
    if reasons:
        lines += [
            "",
            "Degraded reasons: " + ", ".join(f"{key} ({value})" for key, value in reasons.items()),
        ]
    return "\n".join(lines)


__all__ = ["FullRunConfig", "build_engine_factory", "render_full_markdown", "run_full_benchmark"]
