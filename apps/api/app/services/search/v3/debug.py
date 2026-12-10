"""Search Debug trace for V3 (plan section 13).

The trace explains a search without dumping data: counts per stage, the plan
and its grounding, per-stage latency, and — only when the caller asks for it
and is allowed to — the condition-level evidence of a few sample photos.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from .contracts import QueryPlanV3
from .evidence import PhotoEvaluation, summarize_evaluations
from .evidence.boolean_logic import expression_text

DEFAULT_EVIDENCE_SAMPLE = 10
MAX_EVIDENCE_SAMPLE = 50


def build_debug(
    outcome: Any,
    *,
    trace_id: str,
    include_evidence: bool = False,
    sample_photo_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Assemble the trace. Evidence is included only for ``sample_photo_ids``."""
    stats = outcome.execution.stats.to_dict()
    evaluation_summary = summarize_evaluations(outcome.evaluations)
    trace: Dict[str, Any] = {
        "search_version": "v3",
        "trace_id": trace_id,
        "search_status": outcome.search_status,
        "planner": _planner(outcome.planner),
        "query_plan": _plan_dict(outcome.plan),
        "grounding": outcome.grounded.to_debug_list(),
        "execution_plan": outcome.execution.compiled.to_dict(),
        "retrieval": _retrieval(outcome, stats),
        "evaluation": {
            "matched": evaluation_summary["matched"],
            "partial_match": evaluation_summary["partial_match"],
            "excluded": evaluation_summary["excluded"],
            "unknown_conditions": evaluation_summary["unknown_conditions"],
            "excluded_reasons": evaluation_summary["excluded_reasons"],
            "matched_ids": [int(value) for value in outcome.matched_ids[:20]],
            "partial_ids": [int(value) for value in outcome.partial_ids[:20]],
        },
        "latency_ms": dict(outcome.latencies_ms),
        "warnings": list(outcome.warnings),
        "counts_exact": bool(outcome.counts_exact),
    }
    if outcome.reranking:
        trace["reranking"] = dict(outcome.reranking)
    if include_evidence:
        wanted = {int(value) for value in (sample_photo_ids or [])}
        trace["evidence_sample"] = [
            _evidence_row(item, outcome.plan)
            for item in outcome.evaluations
            if item.photo_id in wanted
        ][:MAX_EVIDENCE_SAMPLE]
    return trace


def _planner(diagnostics: Any) -> Dict[str, Any]:
    data = diagnostics.to_dict()
    return {key: data.get(key) for key in (
        "model", "route_used", "route_profile_name", "prompt_version", "preset", "latency_ms",
        "invocation_count", "repair_count", "cache_hit", "status", "reason", "truncated",
        "prompt_tokens", "completion_tokens", "normalizations", "issues",
    )}


def _plan_dict(plan: QueryPlanV3) -> Dict[str, Any]:
    data = plan.model_dump(mode="json")
    data["expression_text"] = expression_text(plan.expression)
    return data


def _retrieval(outcome: Any, stats: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "metadata_candidates": int(stats.get("metadata_candidates") or 0),
        "people_candidates": int(stats.get("people_candidates") or 0),
        "lexical_candidates": int(stats.get("lexical_candidates") or 0),
        "semantic_candidates_by_condition": dict(stats.get("semantic_candidates_by_condition") or {}),
        "semantic_hits": int(stats.get("semantic_hits") or 0),
        "legacy_fallback_hits": int(stats.get("legacy_fallback_hits") or 0),
        "embedded_texts": int(stats.get("embedded_texts") or 0),
        "query_texts_truncated": int(stats.get("query_texts_truncated") or 0),
        "candidate_budget": int(stats.get("candidate_budget") or 0),
        "retriever_top_k": int(stats.get("retriever_top_k") or 0),
        "scope_applied": bool(stats.get("scope_applied")),
        "scope_size": stats.get("scope_size"),
        "scope_overflow": bool(stats.get("scope_overflow")),
        "strict_scope_conditions": list(stats.get("strict_scope_condition_ids") or []),
        "not_pushed": dict(stats.get("not_pushed") or {}),
        "relaxed_scopes": dict(stats.get("relaxed_scopes") or {}),
        "retrieved_count": int(stats.get("retrieved_count") or 0),
        "merged_candidates": int(stats.get("merged_candidates") or 0),
        "rescored_candidates": int(stats.get("rescored_candidates") or 0),
        "budget_exhausted": bool(stats.get("budget_exhausted")),
        "truncated": bool(stats.get("retrieval_truncated")),
        "exact_evaluation": bool(stats.get("exact_evaluation")),
        "embedding_model": stats.get("embedding_model"),
        "embedding_version": stats.get("embedding_version"),
    }


def _evidence_row(evaluation: PhotoEvaluation, plan: QueryPlanV3) -> Dict[str, Any]:
    row = evaluation.to_debug_dict()
    row["evidence"] = {
        condition_id: record.to_dict() for condition_id, record in evaluation.evidence.items()
    }
    return row


__all__ = ["DEFAULT_EVIDENCE_SAMPLE", "MAX_EVIDENCE_SAMPLE", "build_debug"]
