"""The V3 execution engine: candidates first, then evidence for every candidate.

Retrieval never decides whether a photo matches. It builds a bounded candidate
set; the evidence engine then judges every required condition of every
candidate, so "not retrieved" and "does not match" stay different things.

Candidate strategy (plan sections 7.1, 7.4, 7.5):

* Facts on an AND-only path are pushed into SQL. When the resulting strict
  scope fits in the budget, every photo of the scope is a candidate and its
  semantic evidence is computed exactly. Otherwise the scope only narrows the
  ANN search (``allowed_photo_ids``).
* A second, unscoped retrieval adds candidates for the partial-match group:
  a photo without a capture time must not disappear because time was pushed.
* The union is capped by ``candidate_budget``; hitting the cap is reported.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from .....photo_understanding.evidence import (
    MATCHED,
    UNKNOWN,
    ConditionEvidence,
    clauses_from_plan,
    unknown_evidence,
)
from .....photo_understanding.retrieval import RecallResult, RetrievalHit, SemanticEvidenceService
from ..contracts import EntityCondition, QueryPlanV3
from ..evidence.facts import FactEvaluator, FactRows
from ..grounding.contracts import GroundedQueryPlan, GroundingStatus, ResolvedTemporal
from ..settings import V3SearchSettings
from ..retrievers.base import RetrievalStats
from ..retrievers.lexical import lexical_recall
from .compiler import (
    CompiledPlan,
    compile_plan,
    library_years,
    pushdown_predicates,
    relaxed_scopes,
    scope_page,
    strict_scope_ids,
    boolean_scope_ids,
    boolean_scope_terms,
)

ServiceFactory = Callable[[Session], SemanticEvidenceService]
SessionFactory = Callable[[], Session]


@dataclass
class ExecutionResult:
    candidate_ids: List[int]
    evidence_by_photo: Dict[int, Dict[str, ConditionEvidence]]
    compiled: CompiledPlan
    stats: RetrievalStats
    rows: Optional[FactRows] = None
    scope_ids: Optional[List[int]] = None
    fact_only: bool = False
    semantic_available: bool = True
    warnings: List[str] = field(default_factory=list)
    latencies_ms: Dict[str, int] = field(default_factory=dict)

    @property
    def counts_exact(self) -> bool:
        """True when the complete-match count is not limited by retrieval.

        The partial-match group is always a bounded sample (ANN top-k, relaxed
        scopes), so its count is never presented as an exact total. A scope
        that is proven by SQL but had to be cut is a lower bound as well.
        """
        if self.stats.exact_total is not None:
            return True
        if self.stats.budget_exhausted or self.stats.scope_overflow:
            return False
        return self.fact_only or (self.stats.exact_evaluation and not self.stats.scope_approximate)

    @property
    def partial_count_exact(self) -> bool:
        return False


class V3Executor:
    """Runs one grounded plan against one project."""

    def __init__(
        self,
        db: Session,
        *,
        project_id: int,
        plan: QueryPlanV3,
        grounded: GroundedQueryPlan,
        settings: V3SearchSettings,
        service_factory: Optional[ServiceFactory] = None,
        folder_subquery: Optional[Select] = None,
        session_factory: Optional[SessionFactory] = None,
        compiled: Optional[CompiledPlan] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._db = db
        self._project_id = int(project_id)
        self._plan = plan
        self._grounded = grounded
        self._settings = settings
        self._service_factory = service_factory
        self._folder_subquery = folder_subquery
        self._session_factory = session_factory
        self._compiled = compiled
        self._clock = clock

    # ── Public entry ────────────────────────────────────────────────────────

    def run(
        self, deadline: Optional[float] = None, page_window: Optional[Tuple[int, int]] = None
    ) -> ExecutionResult:
        """``page_window = (offset, limit)``: a fact-only answer is counted
        exactly and read one page at a time instead of being cut (R11)."""
        started = self._clock()
        latencies: Dict[str, int] = {}
        warnings: List[str] = []
        compiled = self._compiled if self._compiled is not None else compile_plan(self._plan, self._grounded)
        stats = RetrievalStats(
            candidate_budget=self._settings.candidate_budget,
            retriever_top_k=self._settings.retriever_top_k,
        )
        clauses = clauses_from_plan(self._plan)
        folder_ids = self._folder_ids()

        # 1. Scope from facts.
        mark = self._clock()
        scope_ids: Optional[List[int]] = None
        scope_groups: List[Tuple[str, List[Any]]] = []
        boolean_scope = False
        paged = self._paged_scope(compiled, page_window, stats) if page_window is not None else None
        if paged is not None:
            scope_ids, boolean_scope = paged
        elif compiled.pushable_ids:
            scope_groups = pushdown_predicates(
                self._plan,
                self._grounded,
                compiled,
                project_id=self._project_id,
                years=self._years_if_recurring(compiled),
            )
            if scope_groups:
                scope_ids, overflow = strict_scope_ids(
                    self._db,
                    project_id=self._project_id,
                    predicates=[item for _name, made in scope_groups for item in made],
                    limit=self._settings.scope_limit,
                    folder_subquery=self._folder_subquery,
                    # A scope that has to be cut keeps the newest photos.
                    order="recent" if compiled.scope_is_the_answer else "id",
                )
                if overflow:
                    if compiled.scope_is_the_answer:
                        # Nothing will be recalled for this plan, so the scope is
                        # not thrown away: what was read is kept and the count is
                        # reported as a lower bound.
                        warnings.append(
                            f"more than {self._settings.scope_limit} photos satisfy the facts that can be checked: "
                            "the result is cut and the count is a lower bound"
                        )
                    else:
                        warnings.append(
                            f"strict scope is larger than {self._settings.scope_limit} photos: retrieval is not scoped to it"
                        )
                        scope_ids = None
                stats.scope_overflow = overflow
        elif not compiled.needs_recall:
            # Facts combined with OR / NOT: the tree itself becomes SQL.
            scope_ids, overflow, approximate = boolean_scope_ids(
                self._db,
                plan=self._plan,
                grounded=self._grounded,
                compiled=compiled,
                project_id=self._project_id,
                limit=self._settings.scope_limit,
                folder_subquery=self._folder_subquery,
                order="recent",
            )
            boolean_scope = bool(scope_ids)
            if overflow:
                warnings.append(
                    f"complete-match scope is larger than {self._settings.scope_limit} photos: results are truncated"
                )
            stats.scope_overflow = overflow
            stats.scope_approximate = approximate
        latencies["scope_sql"] = _ms(mark, self._clock)
        stats.strict_scope_condition_ids = list(compiled.pushable_ids)
        stats.not_pushed = dict(compiled.not_pushed)
        stats.scope_applied = scope_ids is not None
        stats.scope_size = len(scope_ids) if scope_ids is not None else None

        # 2. Candidates.
        mark = self._clock()
        recall: Dict[str, Any] = {}
        fact_only = compiled.fact_only and scope_ids is not None
        semantic_hits: List[RetrievalHit] = []
        lexical_hits: List[RetrievalHit] = []
        partial_ids: List[int] = []
        complete_ids: List[int] = []
        if fact_only or boolean_scope:
            complete_ids = list(scope_ids or [])
            stats.exact_evaluation = True
        elif compiled.needs_recall:
            complete_ids, partial_ids, semantic_hits, lexical_hits, recall = self._collect(
                compiled, clauses, scope_ids, scope_groups, folder_ids, stats, warnings
            )
        elif scope_ids:
            # Only conditions that are evaluated per photo remain (an unbound
            # person, a relation) and nothing will be recalled. The strict scope
            # of the checked facts still holds every photo that can satisfy
            # them; the other conditions decide the group photo by photo.
            complete_ids = list(scope_ids)
            stats.exact_evaluation = True
        else:
            # Nothing retrievable and no complete scope: the plan only holds
            # conditions that cannot be executed (unbound entities, relations
            # without a retrieval source, ...).
            warnings.append("the query has no condition that can be executed against the library")
        latencies["retrieval"] = _ms(mark, self._clock)

        merged = _ordered_union(complete_ids, partial_ids, folder_ids)
        stats.retrieved_count = len(complete_ids) + len(partial_ids)
        stats.merged_candidates = len(merged)
        stats.semantic_hits = len(semantic_hits)
        stats.lexical_candidates = len({hit.photo_id for hit in lexical_hits})
        stats.metadata_candidates = len(scope_ids) if scope_ids is not None else 0
        stats.people_candidates = (
            len(scope_ids)
            if scope_ids is not None and any(self._is_person(item) for item in compiled.pushable_ids)
            else 0
        )
        if recall:
            stats.semantic_candidates_by_condition = {
                condition_id: len({hit.photo_id for hit in semantic_hits if hit.condition_id == condition_id})
                for condition_id in compiled.semantic_ids
            }
            stats.legacy_fallback_hits = int(recall.get("legacy_fallback_hits") or 0)
            stats.embedded_texts = int(recall.get("embedded_texts") or 0)
            stats.query_texts_truncated = int(recall.get("query_texts_truncated") or 0)
            stats.embedding_model = recall.get("embedding_model")
            stats.embedding_version = recall.get("embedding_version")
        candidates = merged[: self._settings.candidate_budget]
        stats.budget_exhausted = len(merged) > self._settings.candidate_budget
        if stats.budget_exhausted:
            # After an overflow only the ids that were read can be counted.
            dropped = f"at least {len(merged) - len(candidates)}" if stats.scope_overflow else str(len(merged) - len(candidates))
            warnings.append(
                f"candidate budget of {self._settings.candidate_budget} reached: {dropped} candidates were not evaluated"
            )
        stats.rescored_candidates = len(candidates)
        # A scope proven by SQL is still cut when it does not fit the budget.
        stats.retrieval_truncated = (
            stats.budget_exhausted
            or stats.scope_overflow
            or (not fact_only and (not stats.exact_evaluation or stats.scope_approximate))
        )

        # 3. Evidence for every candidate.
        mark = self._clock()
        if deadline is not None and mark > deadline:
            warnings.append("execution time budget exhausted before evidence collection")
            stats.deadline_exceeded = True
        evidence, rows, semantic_available = self._evidence(candidates, clauses, warnings, fact_only)
        latencies["evidence"] = _ms(mark, self._clock)
        latencies["execution"] = _ms(started, self._clock)
        return ExecutionResult(
            candidate_ids=candidates,
            evidence_by_photo=evidence,
            compiled=compiled,
            stats=stats,
            rows=rows,
            scope_ids=scope_ids,
            fact_only=fact_only,
            semantic_available=semantic_available,
            warnings=warnings,
            latencies_ms=latencies,
        )

    def _paged_scope(
        self, compiled: CompiledPlan, page_window: Tuple[int, int], stats: RetrievalStats
    ) -> Optional[Tuple[List[int], bool]]:
        """``(page ids, boolean scope)`` of a fact-only plan; None when it cannot be paged."""
        if getattr(self._plan, "preferences", None):
            return None  # preferences rank by score, which is not an SQL order
        boolean = False
        if compiled.pushable_ids:
            if not compiled.fact_only:
                return None
            groups = pushdown_predicates(
                self._plan,
                self._grounded,
                compiled,
                project_id=self._project_id,
                years=self._years_if_recurring(compiled),
            )
            if not groups:
                return None
            predicates = [item for _name, made in groups for item in made]
        elif not compiled.needs_recall:
            terms, approximate = boolean_scope_terms(
                self._db, plan=self._plan, grounded=self._grounded, compiled=compiled, project_id=self._project_id
            )
            if terms is None or approximate:
                return None  # an approximate tree is decided photo by photo: no exact count
            if not terms:
                stats.exact_total, stats.page_offset = 0, int(page_window[0])
                return [], True
            predicates, boolean = [or_(*terms)], True
        else:
            return None
        sort = getattr(self._plan, "sort", None)
        total, ids = scope_page(
            self._db,
            project_id=self._project_id,
            predicates=predicates,
            offset=page_window[0],
            limit=page_window[1],
            folder_subquery=self._folder_subquery,
            sort_field=str(getattr(sort, "field", "relevance") or "relevance"),
            direction=str(getattr(sort, "direction", "desc") or "desc"),
        )
        stats.exact_total, stats.page_offset = total, int(page_window[0])
        return ids, boolean

    # ── Candidate collection ────────────────────────────────────────────────

    def _collect(
        self,
        compiled: CompiledPlan,
        clauses: Any,
        scope_ids: Optional[List[int]],
        scope_groups: List[Tuple[str, List[Any]]],
        folder_ids: Optional[set],
        stats: RetrievalStats,
        warnings: List[str],
    ) -> Tuple[List[int], List[int], List[RetrievalHit], List[RetrievalHit], Dict[str, Any]]:
        top_k = self._settings.retriever_top_k
        exact_scope = scope_ids is not None and len(scope_ids) <= self._settings.candidate_budget
        stats.exact_evaluation = exact_scope
        scoped_for_ann = None if exact_scope else scope_ids

        def semantic_task(session: Session) -> Dict[str, Any]:
            service = self._service_factory(session) if self._service_factory is not None else None
            if service is None:
                raise RuntimeError("embedding is not configured for the project")
            output: Dict[str, Any] = {"complete": [], "partial": [], "hits": []}
            if exact_scope:
                # Every photo of the strict scope is already a complete-match
                # candidate; the unscoped retrieval only adds partial ones.
                unscoped = service.recall(clauses, limit_per_condition=top_k, allowed_photo_ids=None)
                inside = set(scope_ids or [])
                output["complete"] = [item for item in unscoped.candidate_ids if item in inside]
                output["partial"] = [item for item in unscoped.candidate_ids if item not in inside]
                output["hits"] = list(unscoped.hits)
                _absorb_recall(output, unscoped.stats)
                return output
            scoped = service.recall(clauses, limit_per_condition=top_k, allowed_photo_ids=scoped_for_ann)
            output["complete"] = list(scoped.candidate_ids)
            output["hits"] = list(scoped.hits)
            _absorb_recall(output, scoped.stats)
            if scope_ids is not None:
                # Photos outside the strict scope can only be partial matches,
                # but they must stay reachable when they merely lack the fact.
                known = set(scoped.candidate_ids)
                unscoped = service.recall(clauses, limit_per_condition=top_k, allowed_photo_ids=None)
                output["partial"] = [item for item in unscoped.candidate_ids if item not in known]
                output["hits"].extend(unscoped.hits)
                _absorb_recall(output, unscoped.stats)
            return output

        def lexical_task(session: Session) -> List[RetrievalHit]:
            hits: List[RetrievalHit] = []
            for condition in self._plan.conditions:
                if getattr(condition, "kind", "") == "text":
                    hits.extend(
                        lexical_recall(
                            session,
                            project_id=self._project_id,
                            condition=condition,
                            limit=top_k,
                            folder_subquery=self._folder_subquery,
                        )
                    )
            return hits

        tasks: Dict[str, Callable[[Session], Any]] = {}
        if compiled.needs_semantic_recall:
            tasks["semantic"] = semantic_task
        if compiled.needs_lexical_recall:
            tasks["lexical"] = lexical_task
        results = _run_tasks(tasks, self._db, self._session_factory, self._settings.retrieval_concurrency, warnings)

        semantic: Dict[str, Any] = results.get("semantic") if isinstance(results.get("semantic"), dict) else {}
        lexical_hits: List[RetrievalHit] = results.get("lexical") or []
        complete_ids: List[int] = list(scope_ids) if exact_scope else list(semantic.get("complete") or [])
        partial_ids: List[int] = list(semantic.get("partial") or [])
        for hit in lexical_hits:
            if exact_scope and hit.photo_id in set(scope_ids or []):
                continue
            if hit.photo_id not in complete_ids and hit.photo_id not in partial_ids:
                partial_ids.append(hit.photo_id)
        if scope_ids is not None:
            # Photos that miss exactly one pushed fact (no capture time, only
            # one of the persons, ...) cannot be complete matches, but they
            # must stay reachable as partial candidates even when no semantic
            # vector points at them.
            known = set(complete_ids) | set(partial_ids)
            relaxed = relaxed_scopes(
                self._db,
                project_id=self._project_id,
                groups=scope_groups,
                limit=top_k,
                folder_subquery=self._folder_subquery,
            )
            for ids in relaxed.values():
                for photo_id in ids:
                    if photo_id not in known:
                        known.add(photo_id)
                        partial_ids.append(photo_id)
            stats.relaxed_candidates = sum(len(ids) for ids in relaxed.values())
            stats.relaxed_scopes = {name: len(ids) for name, ids in relaxed.items()}
        if folder_ids is not None:
            complete_ids = [item for item in complete_ids if item in folder_ids]
        return complete_ids, partial_ids, list(semantic.get("hits") or []), lexical_hits, semantic

    # ── Evidence ────────────────────────────────────────────────────────────

    def _evidence(
        self,
        candidates: Sequence[int],
        clauses: Any,
        warnings: List[str],
        fact_only: bool,
    ) -> Tuple[Dict[int, Dict[str, ConditionEvidence]], Optional[FactRows], bool]:
        fact_evaluator = FactEvaluator(self._db, project_id=self._project_id, grounded=self._grounded)
        if fact_only:
            # The strict SQL scope already proves every required fact.
            rows = fact_evaluator.load(candidates)
            evidence = {
                photo_id: {
                    condition_id: ConditionEvidence(photo_id, condition_id, MATCHED, 1.0)
                    for condition_id in fact_evaluator.condition_ids()
                }
                for photo_id in candidates
            }
            return evidence, rows, True

        rows = fact_evaluator.load(candidates)
        evidence = fact_evaluator.evaluate(candidates, rows)
        file_names = fact_evaluator.file_name_evidence(candidates, rows)
        if not (clauses.semantic or clauses.text or clauses.relation):
            return evidence, rows, True
        if self._service_factory is None:
            for photo_id in candidates:
                for clause in (*clauses.semantic, *clauses.text, *clauses.relation):
                    evidence[photo_id][clause.condition_id] = unknown_evidence(
                        photo_id, clause.condition_id, "semantic evidence unavailable: embedding is not configured for the project"
                    )
            warnings.append("semantic evidence unavailable: embedding is not configured for the project")
            return evidence, rows, False
        try:
            service = self._service_factory(self._db)
            image_evidence = service.evaluate(candidates, clauses, entity_person_ids=self._entity_person_ids())
        except Exception as exc:  # noqa: BLE001 - degrade explicitly, never silently
            warnings.append(f"semantic evidence unavailable: {type(exc).__name__}")
            for photo_id in candidates:
                for clause in (*clauses.semantic, *clauses.text, *clauses.relation):
                    evidence[photo_id][clause.condition_id] = unknown_evidence(
                        photo_id, clause.condition_id, f"semantic evidence unavailable: {type(exc).__name__}"
                    )
            return evidence, rows, False
        for photo_id in candidates:
            merged = dict(image_evidence.get(photo_id, {}))
            for condition_id, item in file_names.get(photo_id, {}).items():
                current = merged.get(condition_id)
                if item.status == MATCHED and (current is None or current.status == UNKNOWN):
                    merged[condition_id] = item
            merged.update(evidence.get(photo_id, {}))
            evidence[photo_id] = merged
        return evidence, rows, True

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _is_person(self, condition_id: str) -> bool:
        condition = self._plan.condition_by_id().get(condition_id)
        return isinstance(condition, EntityCondition) and condition.entity_type == "person"

    def _entity_person_ids(self) -> Dict[str, List[int]]:
        bound: Dict[str, List[int]] = {}
        for condition in self._plan.conditions:
            if not isinstance(condition, EntityCondition) or condition.entity_type != "person":
                continue
            result = self._grounded.result_for(condition.id)
            value = result.resolved_value if result is not None and result.status == GroundingStatus.RESOLVED else None
            if isinstance(value, Mapping) and value.get("person_id") is not None:
                try:
                    bound[condition.id] = [int(value["person_id"])]
                except (TypeError, ValueError):
                    continue
        return bound

    def _folder_ids(self) -> Optional[set]:
        if self._folder_subquery is None:
            return None
        return {int(value) for value in self._db.execute(select(self._folder_subquery)).scalars().all()}

    def _years_if_recurring(self, compiled: CompiledPlan) -> List[int]:
        for condition_id in compiled.pushable_ids:
            result = self._grounded.result_for(condition_id)
            if result is not None and isinstance(result.resolved_value, ResolvedTemporal) and result.resolved_value.recurring:
                return library_years(self._db, self._project_id)
        return []


def _absorb_recall(output: Dict[str, Any], stats_map: Mapping[str, Any]) -> None:
    """Merge the counters of one recall call into the task's output."""
    for key in ("legacy_fallback_hits", "embedded_texts", "query_texts_truncated"):
        output[key] = int(output.get(key) or 0) + int(stats_map.get(key) or 0)
    for key in ("embedding_model", "embedding_version"):
        output[key] = output.get(key) or stats_map.get(key)


def _ordered_union(
    complete: Sequence[int], partial: Sequence[int], folder_ids: Optional[set]
) -> List[int]:
    """Complete-match candidates first, then the rest, without duplicates."""
    ordered: List[int] = []
    seen = set()
    for photo_id in (*complete, *partial):
        if folder_ids is not None and photo_id not in folder_ids:
            continue
        if photo_id in seen:
            continue
        seen.add(photo_id)
        ordered.append(int(photo_id))
    return ordered


def _ms(started: float, clock: Callable[[], float]) -> int:
    return int(round((clock() - started) * 1000))


def _run_tasks(
    tasks: Mapping[str, Callable[[Session], Any]],
    default_session: Session,
    session_factory: Optional[SessionFactory],
    concurrency: int,
    warnings: List[str],
) -> Dict[str, Any]:
    """Run independent retrievers, in parallel when the caller allows it.

    A thread never shares a session with another thread: parallel tasks get a
    session each from ``session_factory``. A task that fails is reported; the
    other tasks' candidates are still used.
    """
    if len(tasks) < 2 or session_factory is None or concurrency < 2:
        return {name: _guarded(name, task, default_session, warnings) for name, task in tasks.items()}

    results: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    lock = threading.Lock()

    def worker(name: str, task: Callable[[Session], Any], session: Session) -> None:
        try:
            value = task(session)
        except Exception as exc:  # noqa: BLE001 - reported through errors
            value = None
            error = type(exc).__name__
        else:
            error = ""
        finally:
            session.close()
        with lock:
            if error:
                errors[name] = error
            else:
                results[name] = value

    threads = []
    for name, task in list(tasks.items())[: max(1, int(concurrency))]:
        session = session_factory()
        thread = threading.Thread(target=worker, args=(name, task, session), name=f"v3-retrieval-{name}", daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    for name in tasks:
        if name not in results and name not in errors:
            errors[name] = "not started: concurrency limit"
    for name, error in errors.items():
        warnings.append(f"{name} retrieval unavailable: {error}")
    return results


def _guarded(name: str, task: Callable[[Session], Any], session: Session, warnings: List[str]) -> Any:
    try:
        return task(session)
    except Exception as exc:  # noqa: BLE001 - degrade explicitly
        warnings.append(f"{name} retrieval unavailable: {type(exc).__name__}")
        return None


__all__ = ["ExecutionResult", "V3Executor"]
