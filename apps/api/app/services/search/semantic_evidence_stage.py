"""SemanticConditionStage: V3 per-condition recall + evidence in the hybrid path.

Runs immediately after RRF fusion and before the existing evidence-filter
stage. For every candidate produced by fusion it:

1. Builds a QueryPlanV3 from the SearchQueryPlan (upgrade_v3 if V2/rule plan).
2. Calls SemanticEvidenceService.recall() to retrieve candidate photo ids
   per semantic condition.
3. Calls SemanticEvidenceService.evaluate() on the fusion candidates to get
   per-condition three-valued evidence.
4. Evaluates the required/preferred logic trees (Kleene tristate).
5. Writes results back to SearchCandidate.condition_evidence / plan_tristate.

The stage is a no-op when:
  * project_id is None
  * the project has no embedding settings configured
  * the plan produces zero semantic/text/relation conditions

Errors are non-fatal: a failed stage logs and returns candidates unchanged.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from time import perf_counter
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from ...photo_understanding.evidence import clauses_from_plan
from ...photo_understanding.retrieval import SemanticEvidenceService
from ...services.project_embedding_settings_service import resolve_embedding_settings_strict
from .query_planner.plan_v3 import QueryPlanV3, to_plan_clauses
from .query_planner.tristate import evaluate_logic_node
from .query_planner.upgrade_v3 import upgrade_plan_to_v3
from .types import SearchCandidate

logger = logging.getLogger(__name__)

_MAX_SEMANTIC_CANDIDATES = 500


@dataclass(frozen=True)
class SemanticConditionStageResult:
    candidates: List[SearchCandidate]
    recall_photo_ids: frozenset
    condition_count: int
    skipped_reason: str
    latency_ms: int


def run_semantic_condition_stage(
    db: Session,
    candidates: List[SearchCandidate],
    *,
    query_plan: object,
    project_id: Optional[int],
) -> SemanticConditionStageResult:
    """Run V3 per-condition evidence for a fused candidate list."""
    started = perf_counter()

    def _skip(reason: str) -> SemanticConditionStageResult:
        return SemanticConditionStageResult(
            candidates=candidates,
            recall_photo_ids=frozenset(),
            condition_count=0,
            skipped_reason=reason,
            latency_ms=max(0, round((perf_counter() - started) * 1000)),
        )

    if project_id is None:
        return _skip("no project_id")
    if not candidates:
        return _skip("no candidates")

    # ── Build V3 plan ────────────────────────────────────────────────────────
    if isinstance(query_plan, QueryPlanV3):
        v3 = query_plan
    else:
        # Use cached v3_plan if already built for this SearchQueryPlan
        cached = getattr(query_plan, "v3_plan", None)
        if isinstance(cached, QueryPlanV3):
            v3 = cached
        else:
            try:
                original_query = str(getattr(query_plan, "original_query", "") or "")
                v3 = upgrade_plan_to_v3(original_query, query_plan)
                # Cache for subsequent pipeline passes
                try:
                    object.__setattr__(query_plan, "v3_plan", v3)
                except (AttributeError, TypeError):
                    try:
                        query_plan.v3_plan = v3  # type: ignore[assignment]
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("[semantic_stage] upgrade_v3 failed: %s", exc)
                return _skip(f"upgrade_v3 error: {exc}")

    clauses = to_plan_clauses(v3)
    if not clauses.semantic and not clauses.text and not clauses.relation:
        return _skip("no semantic/text/relation conditions")

    # ── Boot embedding service ────────────────────────────────────────────────
    try:
        embed_cfg = resolve_embedding_settings_strict(db, project_id)
    except RuntimeError as exc:
        logger.info("[semantic_stage] no embedding config: %s", exc)
        return _skip(f"no embed config: {exc}")

    svc = SemanticEvidenceService(db, project_id=project_id, embed_cfg=embed_cfg)

    # ── Recall ────────────────────────────────────────────────────────────────
    candidate_ids = [c.photo_id for c in candidates[:_MAX_SEMANTIC_CANDIDATES]]
    try:
        recall_result = svc.recall(clauses, allowed_photo_ids=candidate_ids)
    except Exception as exc:
        logger.warning("[semantic_stage] recall failed: %s", exc, exc_info=True)
        return _skip(f"recall error: {exc}")

    recall_photo_ids = frozenset(recall_result.candidate_ids)

    # ── Evidence ──────────────────────────────────────────────────────────────
    try:
        evidence_map = svc.evaluate(
            list(recall_photo_ids | set(candidate_ids)),
            clauses,
        )
    except Exception as exc:
        logger.warning("[semantic_stage] evaluate failed: %s", exc, exc_info=True)
        return _skip(f"evaluate error: {exc}")

    evidence_dicts = svc.evidence_dicts(evidence_map)

    # ── Write back to candidates ──────────────────────────────────────────────
    for candidate in candidates:
        per_condition = evidence_dicts.get(candidate.photo_id) or {}
        candidate.condition_evidence = per_condition

        # Build a flat status map for tree evaluation: cid → status string.
        status_map: Dict[str, str] = {
            cid: str(ev.get("status") or "unknown")
            for cid, ev in per_condition.items()
        }

        if v3.required is not None:
            r = evaluate_logic_node(v3.required, status_map)
            candidate.plan_tristate = r.value
        else:
            candidate.plan_tristate = None

        if v3.preferred is not None:
            p = evaluate_logic_node(v3.preferred, status_map)
            candidate.preferred_tristate = p.value
        else:
            candidate.preferred_tristate = None

    ms = max(0, round((perf_counter() - started) * 1000))
    logger.debug(
        "[semantic_stage] conditions=%d recall_hits=%d candidates=%d latency_ms=%d",
        len(v3.conditions),
        len(recall_photo_ids),
        len(candidates),
        ms,
    )
    return SemanticConditionStageResult(
        candidates=candidates,
        recall_photo_ids=recall_photo_ids,
        condition_count=len(v3.conditions),
        skipped_reason="",
        latency_ms=ms,
    )
