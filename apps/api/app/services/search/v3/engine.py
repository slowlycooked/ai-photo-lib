"""V3 search engine: plan → ground → execute → evaluate → rank.

The engine is the single entry point of the V3 search path. It owns no
settings lookups and no caches: the caller passes a planner (with its plan
cache), already resolved planner and embedding settings, and optionally an
embedding cache, a session factory for parallel retrieval and a reranker.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from ....photo_understanding.evidence import EvidenceThresholds
from ....photo_understanding.retrieval import SemanticEvidenceService, legacy_composite_scores
from ...folder_service import build_folder_photo_ids_subquery
from ...semantic_index_service import build_embedding_identity
from .contracts import QueryPlanV3
from .evidence import PartialMatchPolicy, PhotoEvaluation, evaluate_candidates
from .execution import ExecutionResult, V3Executor
from .grounding import GroundedQueryPlan, GroundingService
from .interpretation import build_interpretation
from .planner import PlannerDiagnostics, PlannerOutcome, PlannerTarget, V3QueryPlanner
from .ranking import Ranker, RankingBreakdown, order_groups
from .settings import V3SearchSettings

DEFAULT_TIMEZONE = "Asia/Shanghai"
STATUS_COMPLETE = "complete"
STATUS_DEGRADED = "degraded"


@dataclass
class SearchOutcomeV3:
    """Everything one V3 search produced, before it is shaped for the API."""

    query: str
    project_id: int
    plan: QueryPlanV3
    grounded: GroundedQueryPlan
    planner: PlannerDiagnostics
    execution: ExecutionResult
    evaluations: List[PhotoEvaluation]
    matched_ids: List[int]
    partial_ids: List[int]
    breakdowns: Dict[int, RankingBreakdown]
    interpretation: Dict[str, Any]
    latencies_ms: Dict[str, int]
    warnings: List[str] = field(default_factory=list)
    search_status: str = STATUS_COMPLETE
    reranking: Dict[str, Any] = field(default_factory=dict)
    debug: Dict[str, Any] = field(default_factory=dict)

    @property
    def degraded(self) -> bool:
        return self.search_status == STATUS_DEGRADED

    @property
    def counts_exact(self) -> bool:
        """True when the complete-match count is not limited by retrieval."""
        return self.execution.counts_exact


def build_service_factory(
    *,
    project_id: int,
    embed_cfg: Optional[Mapping[str, Any]],
    settings: V3SearchSettings,
    embed_fn: Optional[Callable[..., Any]] = None,
    legacy_fallback: bool = True,
) -> Optional[Callable[[Session], SemanticEvidenceService]]:
    """``session → SemanticEvidenceService`` for one project and vector space.

    Returns None when the project has no usable embedding configuration: the
    executor then reports semantic evidence as unavailable instead of failing.
    ``legacy_fallback`` lets a condition whose facet is not indexed yet read
    the older composite vectors, labelled as such by the photo side.
    """
    if not embed_cfg:
        return None
    config = dict(embed_cfg)
    try:
        identity = build_embedding_identity(config)
    except Exception:  # noqa: BLE001 - reported by the executor as unavailable
        return None
    thresholds = EvidenceThresholds(
        match_similarity=settings.match_similarity,
        uncertain_similarity=settings.uncertain_similarity,
    )

    def factory(session: Session) -> SemanticEvidenceService:
        lookup = None
        if legacy_fallback:

            def lookup(
                field: str, vector: List[float], limit: int, allowed_photo_ids: Optional[Sequence[int]] = None
            ) -> Dict[int, float]:
                return legacy_composite_scores(
                    session,
                    project_id=project_id,
                    field=field,
                    identity=identity,
                    query_vector=vector,
                    limit=limit,
                    allowed_photo_ids=allowed_photo_ids,
                )

        return SemanticEvidenceService(
            session,
            project_id=project_id,
            embed_cfg=config,
            thresholds=thresholds,
            embed_fn=embed_fn,
            legacy_lookup=lookup,
        )

    return factory


class V3SearchEngine:
    """One search per call. The instance holds no per-request state."""

    def __init__(
        self,
        db: Session,
        *,
        project_id: int,
        settings: V3SearchSettings,
        planner: V3QueryPlanner,
        planner_settings: Mapping[str, Any],
        embed_cfg: Optional[Mapping[str, Any]] = None,
        timezone: str = DEFAULT_TIMEZONE,
        now: Optional[datetime] = None,
        self_person_resolver: Optional[Callable[[int], Optional[int]]] = None,
        embed_fn: Optional[Callable[..., Any]] = None,
        legacy_fallback: bool = True,
        session_factory: Optional[Callable[[], Session]] = None,
        baseline_target: Optional[PlannerTarget] = None,
        reranker: Optional[Any] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._db = db
        self._project_id = int(project_id)
        self._settings = settings
        self._planner = planner
        self._planner_settings = dict(planner_settings or {})
        self._embed_cfg = dict(embed_cfg) if embed_cfg else None
        self._timezone = timezone
        self._now = now
        self._self_resolver = self_person_resolver
        self._embed_fn = embed_fn
        self._legacy_fallback = legacy_fallback
        self._session_factory = session_factory
        self._baseline_target = baseline_target
        self._reranker = reranker
        self._clock = clock

    # ── Public entry ────────────────────────────────────────────────────────

    def search(
        self,
        query: str,
        *,
        folder_id: Optional[int] = None,
        folder_scope: str = "subtree",
        page_window: Optional[Tuple[int, int]] = None,
    ) -> SearchOutcomeV3:
        """``page_window = (offset, limit)`` of the requested result page: a
        fact-only answer is then counted in SQL and only that page is read."""
        started = self._clock()
        latencies: Dict[str, int] = {}
        now = self._now or datetime.now(dt_timezone.utc)

        # 1. Plan.
        # R12: the planner (route fallback and repair included) must finish
        # inside the search budget, leaving execution its guaranteed window.
        planner_settings = dict(self._planner_settings)
        cap = float(self._settings.execution_timeout_seconds) - float(self._settings.execution_min_seconds)
        route_timeout = float(planner_settings.get("timeout_seconds") or cap)
        planner_settings["timeout_seconds"] = max(1.0, min(route_timeout, cap))
        outcome: PlannerOutcome = self._planner.plan(
            query,
            settings=planner_settings,
            now=now,
            timezone=self._timezone,
            project_id=self._project_id,
            baseline_target=self._baseline_target,
        )
        latencies["planner"] = int(outcome.diagnostics.latency_ms)
        plan = outcome.plan

        # 2. Ground.
        mark = self._clock()
        grounded = GroundingService(
            self._db,
            project_id=self._project_id,
            self_person_resolver=self._self_resolver,
            timezone=self._timezone,
        ).ground(plan, now=now)
        latencies["grounding"] = _ms(mark, self._clock)

        # 3. Execute and collect evidence, inside one time budget. The budget
        #    is counted from the start of the search and the planner lives in
        #    it, but the planner has its own timeout and may use the budget up
        #    or time out after it: execution still gets a short guaranteed
        #    window, otherwise the degraded retrieval could never run.
        mark = self._clock()
        budget_end = started + float(self._settings.execution_timeout_seconds)
        deadline = max(budget_end, mark + float(self._settings.execution_min_seconds))
        execution = V3Executor(
            self._db,
            project_id=self._project_id,
            plan=plan,
            grounded=grounded,
            settings=self._settings,
            service_factory=build_service_factory(
                project_id=self._project_id,
                embed_cfg=self._embed_cfg,
                settings=self._settings,
                embed_fn=self._budgeted_embed_fn(deadline),
                legacy_fallback=self._legacy_fallback,
            ),
            folder_subquery=self._folder_subquery(folder_id, folder_scope),
            session_factory=self._session_factory,
            clock=self._clock,
        ).run(deadline=deadline, page_window=page_window)
        latencies["execution"] = _ms(mark, self._clock)
        latencies["retrieval"] = int(execution.latencies_ms.get("retrieval", 0))
        latencies["scope_sql"] = int(execution.latencies_ms.get("scope_sql", 0))
        latencies["evidence"] = int(execution.latencies_ms.get("evidence", 0))

        # 4. Evaluate every candidate.
        mark = self._clock()
        policy = PartialMatchPolicy(
            min_positive_leaves=self._settings.partial_min_positive_leaves,
            min_leaf_coverage=self._settings.partial_min_leaf_coverage,
        )
        evaluations = evaluate_candidates(plan, execution.evidence_by_photo, policy)
        latencies["evaluation"] = _ms(mark, self._clock)

        # 5. Optional reranking of the best few candidates (off by default).
        ranker = Ranker(self._settings)
        breakdowns = ranker.rank(plan, evaluations)
        reranking_info: Dict[str, Any] = {}
        if (
            self._reranker is not None
            and self._settings.reranker_mode != "none"
            and self._settings.reranker_top_k > 0
        ):
            mark = self._clock()
            best_first, rest = order_groups(plan, evaluations, breakdowns, execution.rows)
            top_ids = set((best_first + rest)[: self._settings.reranker_top_k])
            reranked = self._reranker.refine(
                plan=plan,
                grounded=grounded,
                evaluations=[item for item in evaluations if item.photo_id in top_ids],
                policy=policy,
                texts_by_photo=self._texts_for(top_ids),
                # Refinement is optional: it only uses what is left of the
                # budget itself, never the window guaranteed to retrieval.
                deadline=budget_end,
            )
            refined = {item.photo_id: item for item in reranked.evaluations}
            evaluations = [refined.get(item.photo_id, item) for item in evaluations]
            reranking_info = dict(reranked.info)
            breakdowns = ranker.rank(plan, evaluations)
            latencies["reranking"] = _ms(mark, self._clock)

        # 6. Rank inside the groups (eligibility never changes here).
        mark = self._clock()
        matched_ids, partial_ids = order_groups(plan, evaluations, breakdowns, execution.rows)
        latencies["ranking"] = _ms(mark, self._clock)

        warnings = list(execution.warnings)
        if outcome.degraded and outcome.reason:
            warnings.append(f"query plan degraded: {outcome.reason}")
        latencies["total"] = _ms(started, self._clock)
        return SearchOutcomeV3(
            query=query,
            project_id=self._project_id,
            plan=plan,
            grounded=grounded,
            planner=outcome.diagnostics,
            execution=execution,
            evaluations=evaluations,
            matched_ids=matched_ids,
            partial_ids=partial_ids,
            breakdowns=breakdowns,
            interpretation=build_interpretation(plan, grounded),
            latencies_ms=latencies,
            warnings=warnings,
            search_status=STATUS_DEGRADED if (outcome.degraded or not execution.semantic_available) else STATUS_COMPLETE,
            reranking=reranking_info,
        )

    # ── Internals ───────────────────────────────────────────────────────────

    def _folder_subquery(self, folder_id: Optional[int], folder_scope: str) -> Optional[Select]:
        if folder_id is None:
            return None
        return build_folder_photo_ids_subquery(self._db, self._project_id, int(folder_id), folder_scope)

    def _budgeted_embed_fn(self, deadline: float) -> Optional[Callable[..., Any]]:
        """Wrap the embedding call so it never outlives the search's time budget."""
        inner = self._embed_fn
        if inner is None:
            return None
        clock = self._clock

        def call(texts: List[str], **kwargs: Any) -> List[List[float]]:
            remaining = deadline - clock()
            if remaining <= 0:
                raise TimeoutError("execution time budget exhausted before embedding")
            requested = float(kwargs.get("timeout_seconds") or remaining)
            kwargs["timeout_seconds"] = max(0.5, min(requested, remaining))
            return inner(texts, **kwargs)

        return call

    def _texts_for(self, photo_ids: Any) -> Dict[int, str]:
        """Stored text of a few photos for the reranker (one query)."""
        from ....models.ai import PhotoAIAnalysis

        ids = [int(value) for value in photo_ids]
        if not ids:
            return {}
        rows = (
            self._db.query(PhotoAIAnalysis)
            .filter(
                PhotoAIAnalysis.project_id == self._project_id,
                PhotoAIAnalysis.photo_id.in_(ids),
                PhotoAIAnalysis.analysis_status == "ready",
            )
            .all()
        )
        texts: Dict[int, str] = {}
        for row in rows:
            parts = [str(row.caption or "")]
            for name in ("scene_tags", "object_tags", "activity_tags"):
                tags = [str(item) for item in (getattr(row, name, None) or []) if str(item).strip()]
                if tags:
                    parts.append(f"{name.replace('_tags', '')}: {', '.join(tags)}")
            if row.ocr_text:
                parts.append(f"ocr: {str(row.ocr_text)[:400]}")
            text = "\n".join(part for part in parts if part.strip())
            if text:
                texts[int(row.photo_id)] = text
        return texts


def _ms(started: float, clock: Callable[[], float]) -> int:
    return int(round((clock() - started) * 1000))


__all__ = [
    "DEFAULT_TIMEZONE",
    "STATUS_COMPLETE",
    "STATUS_DEGRADED",
    "SearchOutcomeV3",
    "V3SearchEngine",
    "build_service_factory",
]
