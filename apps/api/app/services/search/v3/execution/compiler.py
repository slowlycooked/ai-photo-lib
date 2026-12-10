"""Execution planning: which required facts may be pushed into SQL.

Predicate pushdown is only sound when the condition's position in the tree
lets it narrow the *complete-match* candidate set without changing the
query's meaning:

* the condition occurs on an AND-only path (no OR above it), and
* it is wanted (not under an odd number of NOTs), and
* the database alone decides it (a bound fact).

The pushed scope is used to pick complete-match candidates. Photos outside
the scope are still retrieved for the partial-match group, so a pushdown
never hides a photo that merely lacks data for that fact.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
import itertools
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.sql import Select
from sqlalchemy.orm import Session

from .....models.face import FaceDetection, PersonFaceAssignment
from .....models.photo import Photo
from ....people_assignment_constants import SEARCH_RECALL_ASSIGNMENT_STATUSES
from .....photo_understanding.evidence import CONTRADICTED, MATCHED, UNCERTAIN, clauses_from_plan
from ..contracts import EntityCondition, MetadataCondition, QueryPlanV3, TextCondition
from ..evidence.boolean_logic import TriState, evaluate_expression, node_parts
from ..evidence.facts import CAMERA_COLUMNS, SPECIFIC_LOCATION_COLUMNS
from ..grounding.contracts import GroundedQueryPlan, GroundingStatus, ResolvedTemporal
from ..grounding.geographic import LOCATION_COLUMNS, escape_like, place_aliases
from ..limits import METADATA_FIELDS

MAX_EXPANDED_YEARS = 60
#: Leave-one-out relaxation is only worth its extra queries for a few facts.
MAX_RELAXED_SCOPES = 4
#: Above this many fact leaves the boolean scope stops enumerating assignments.
MAX_BOOLEAN_LEAVES = 8
#: Above this many distinct SQL terms the boolean scope falls back to wanted facts.
MAX_BOOLEAN_TERMS = 200

REASON_OR = "condition sits under OR: not safely pushable"
REASON_NEGATED = "condition is negated: not pushable as a positive filter"
REASON_SEMANTIC = "semantic conditions are retrieved, not pushed"
REASON_TEXT = "text conditions are retrieved, not pushed"
REASON_RELATION = "relation conditions are verified per photo, never pushed"
REASON_UNBOUND = "entity is not bound to a person"
REASON_TIME = "time range is not resolved"
REASON_LOWER_BOUND = "a face count is only a lower bound on the number of people"
REASON_RECURRING = "recurring range spans too many years to expand"


@dataclass
class CompiledPlan:
    required_ids: List[str]
    pushable_ids: List[str] = field(default_factory=list)
    not_pushed: Dict[str, str] = field(default_factory=dict)
    semantic_ids: List[str] = field(default_factory=list)
    text_ids: List[str] = field(default_factory=list)
    relation_ids: List[str] = field(default_factory=list)
    entity_ids: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def needs_semantic_recall(self) -> bool:
        return bool(self.semantic_ids)

    @property
    def needs_lexical_recall(self) -> bool:
        return bool(self.text_ids)

    @property
    def needs_recall(self) -> bool:
        return self.needs_semantic_recall or self.needs_lexical_recall

    @property
    def fact_only(self) -> bool:
        """Nothing has to be retrieved: the strict scope itself is the answer."""
        return (
            bool(self.required_ids)
            and not self.needs_recall
            and not self.relation_ids
            and len(self.pushable_ids) == len(self.required_ids)
        )

    @property
    def scope_is_the_answer(self) -> bool:
        """Nothing will be recalled: candidates can only come from the scope.

        True for a plan whose checked facts are pushed and whose other
        conditions (an unbound person, a relation, ...) are evaluated per
        photo. The scope is then never dropped: it is read newest first and
        cut when it does not fit.
        """
        return bool(self.pushable_ids) and not self.needs_recall

    def to_dict(self) -> Dict[str, Any]:
        return {
            "required": list(self.required_ids),
            "strict_scope": list(self.pushable_ids),
            "not_pushed": dict(self.not_pushed),
            "semantic": list(self.semantic_ids),
            "text": list(self.text_ids),
            "relation": list(self.relation_ids),
            "entity": list(self.entity_ids),
            "notes": list(self.notes),
        }


def _positions(expression: Any) -> Dict[str, List[Tuple[bool, int]]]:
    """For every referenced condition: where it occurs (under OR? negated?)."""
    positions: Dict[str, List[Tuple[bool, int]]] = {}

    def walk(node: Any, under_or: bool, polarity: int) -> None:
        op, ref, child, children = node_parts(node)
        if op == "ref" and ref is not None:
            positions.setdefault(ref, []).append((under_or, polarity))
        elif op == "not" and child is not None:
            walk(child, under_or, -polarity)
        elif op == "and":
            for item in children or []:
                walk(item, under_or, polarity)
        elif op == "or":
            for item in children or []:
                walk(item, True, polarity)

    walk(expression, False, 1)
    return positions


def compile_plan(plan: QueryPlanV3, grounded: GroundedQueryPlan) -> CompiledPlan:
    conditions = plan.condition_by_id()
    compiled = CompiledPlan(required_ids=plan.required_condition_ids())
    clauses = clauses_from_plan(plan)
    compiled.semantic_ids = [clause.condition_id for clause in clauses.semantic]
    compiled.text_ids = [clause.condition_id for clause in clauses.text]
    compiled.relation_ids = [clause.condition_id for clause in clauses.relation]
    compiled.entity_ids = list(clauses.entity_ids())
    positions = _positions(plan.expression)

    for condition_id in compiled.required_ids:
        condition = conditions.get(condition_id)
        if condition is None:
            continue
        places = positions.get(condition_id, [])
        if any(under_or for under_or, _ in places):
            compiled.not_pushed[condition_id] = REASON_OR
            continue
        if any(polarity < 0 for _, polarity in places):
            compiled.not_pushed[condition_id] = REASON_NEGATED
            continue
        reason = _pushable_reason(condition, grounded)
        if reason is None:
            compiled.pushable_ids.append(condition_id)
        else:
            compiled.not_pushed[condition_id] = reason
    return compiled


def _pushable_reason(condition: Any, grounded: GroundedQueryPlan) -> Optional[str]:
    kind = getattr(condition, "kind", "")
    if kind == "semantic":
        return REASON_SEMANTIC
    if kind == "text":
        return REASON_TEXT
    if kind == "relation":
        return REASON_RELATION
    result = grounded.result_for(condition.id)
    if isinstance(condition, MetadataCondition):
        spec = METADATA_FIELDS.get(condition.field)
        if condition.field == "people_count":
            return REASON_LOWER_BOUND
        if spec is not None and spec.value_type == "temporal" and (
            result is None or result.status != GroundingStatus.RESOLVED
        ):
            return REASON_TIME
        return None
    if isinstance(condition, EntityCondition):
        if condition.entity_type == "person" and (result is None or result.status != GroundingStatus.RESOLVED):
            return REASON_UNBOUND
        return None
    return f"condition kind {kind!r} is not pushable"


# ── SQL predicates ───────────────────────────────────────────────────────────


def pushdown_predicates(
    plan: QueryPlanV3,
    grounded: GroundedQueryPlan,
    compiled: CompiledPlan,
    *,
    project_id: int,
    years: Sequence[int],
    assignment_statuses: Sequence[str] = SEARCH_RECALL_ASSIGNMENT_STATUSES,
) -> List[Tuple[str, List[Any]]]:
    """Strict predicates per pushed condition: ``[(condition_id, predicates)]``.

    A recurring range that cannot be expanded drops its condition from the
    scope (recorded in ``compiled``) instead of being approximated. Every
    value is bound by SQLAlchemy; nothing is interpolated into SQL.
    """
    conditions = plan.condition_by_id()
    groups: List[Tuple[str, List[Any]]] = []
    for condition_id in list(compiled.pushable_ids):
        condition = conditions.get(condition_id)
        if condition is None:
            compiled.pushable_ids.remove(condition_id)
            continue
        result = grounded.result_for(condition_id)
        made: Optional[List[Any]]
        if isinstance(condition, MetadataCondition):
            made = _metadata_predicate(condition, result, years)
        elif isinstance(condition, EntityCondition):
            made = _entity_predicate(condition, result, project_id, assignment_statuses)
        else:  # pragma: no cover - compile_plan only admits facts
            made = None
        if made is None:
            compiled.pushable_ids.remove(condition_id)
            compiled.not_pushed[condition_id] = REASON_RECURRING
            compiled.notes.append(f"{condition_id}: {REASON_RECURRING}")
            continue
        groups.append((condition_id, made))
    return groups


def _metadata_predicate(condition: MetadataCondition, result: Any, years: Sequence[int]) -> Optional[List[Any]]:
    spec = METADATA_FIELDS.get(condition.field)
    if spec is None:  # pragma: no cover - validated plans only
        return []
    operator = str(condition.operator or "eq").strip().lower()
    if spec.value_type == "temporal":
        span = result.resolved_value if result is not None else None
        if not isinstance(span, ResolvedTemporal):
            return []
        if not span.recurring:
            return _range(
                (
                    span.start.date() if span.start else None,
                    span.end_exclusive.date() if span.end_exclusive else None,
                )
            )
        if not years or len(years) > MAX_EXPANDED_YEARS:
            return None
        return [or_(*[and_(*_range(_season_range(year, span.start_month, span.end_month_exclusive))) for year in years])]
    column = getattr(Photo, spec.column)
    if spec.value_type == "text":
        columns: Tuple[Any, ...] = CAMERA_COLUMNS
        if result is not None and isinstance(result.resolved_value, dict):
            bound = tuple(getattr(Photo, name) for name in result.resolved_value.get("columns") or ())
            if bound:
                columns = bound
        values = condition.value if isinstance(condition.value, (list, tuple)) else [condition.value]
        matches = or_(
            *[_contains(bound_column, str(item)) for item in values for bound_column in columns]
        )
        if operator == "ne":
            return [or_(*[col.isnot(None) for col in CAMERA_COLUMNS]), not_(matches)]
        return [matches]
    if spec.value_type == "media_type":
        values = condition.value if isinstance(condition.value, (list, tuple)) else [condition.value]
        matches = or_(*[column.like(f"{str(item).strip().lower()}/%") for item in values])
        return [column.isnot(None), not_(matches)] if operator == "ne" else [matches]
    if spec.value_type == "boolean":
        present = or_(Photo.gps_latitude.isnot(None), Photo.gps_longitude.isnot(None))
        return [present if bool(condition.value) else not_(present)]
    return _number_predicate(operator, condition.value, column)


def _range(bounds: Tuple[Optional[date], Optional[date]]) -> List[Any]:
    """Half-open ``[start, end)`` on the naive local ``taken_at``."""
    start, end = bounds
    predicates: List[Any] = [Photo.taken_at.isnot(None)]
    if start is not None:
        predicates.append(Photo.taken_at >= datetime.combine(start, time.min))
    if end is not None:
        predicates.append(Photo.taken_at < datetime.combine(end, time.min))
    return predicates


def _season_range(year: int, start_month: Optional[int], end_month_exclusive: Optional[int]) -> Tuple[date, date]:
    start = date(year, int(start_month or 1), 1)
    end_month = int(end_month_exclusive or 1)
    end = date(year, end_month, 1) if int(start_month or 1) < end_month else date(year + 1, end_month, 1)
    return start, end


def _number_predicate(operator: str, value: Any, column: Any) -> List[Any]:
    if operator == "range" and isinstance(value, (list, tuple)) and len(value) == 2:
        return [column.isnot(None), column >= float(value[0]), column <= float(value[1])]
    if operator == "in" and isinstance(value, (list, tuple)) and value:
        return [column.in_([float(item) for item in value])]
    comparisons = {
        "eq": column == float(value),  # type: ignore[comparison-overlap]
        "ne": and_(column.isnot(None), column != float(value)),  # type: ignore[comparison-overlap]
        "gt": column > float(value),  # type: ignore[comparison-overlap]
        "gte": column >= float(value),  # type: ignore[comparison-overlap]
        "lt": column < float(value),  # type: ignore[comparison-overlap]
        "lte": column <= float(value),  # type: ignore[comparison-overlap]
    }
    if operator not in comparisons:  # pragma: no cover - validated plans only
        return []
    return [comparisons[operator]]


def _entity_predicate(
    condition: EntityCondition,
    result: Any,
    project_id: int,
    assignment_statuses: Sequence[str],
) -> List[Any]:
    if condition.entity_type == "person":
        value = result.resolved_value if result is not None else None
        person_id = value.get("person_id") if isinstance(value, dict) else None
        if person_id is None:  # pragma: no cover - compile_plan only admits bound persons
            return []
        assigned = (
            select(FaceDetection.photo_id)
            .join(PersonFaceAssignment, PersonFaceAssignment.face_detection_id == FaceDetection.id)
            .where(
                FaceDetection.project_id == int(project_id),
                PersonFaceAssignment.project_id == int(project_id),
                PersonFaceAssignment.person_id == int(person_id),
                PersonFaceAssignment.assignment_status.in_(list(assignment_statuses)),
            )
        )
        return [Photo.id.in_(assigned)]
    aliases: List[str] = []
    if result is not None and isinstance(result.resolved_value, dict):
        aliases = [str(item) for item in result.resolved_value.get("aliases") or []]
    if not aliases:
        aliases = place_aliases(condition.reference)
    return [
        or_(
            *[_contains(getattr(Photo, column), alias) for alias in aliases for column in LOCATION_COLUMNS]
        )
    ]


def _contains(column: Any, needle: str) -> Any:
    """``column LIKE '%needle%'`` that is FALSE (not NULL) when the column is NULL.

    Without the coalesce ``NOT (… LIKE …)`` is NULL for a row without a
    value, and such a row silently drops out of a refuted-fact scope.
    """
    needle = unicodedata.normalize("NFKC", str(needle)).strip()  # same normalisation as grounding
    return func.coalesce(column.ilike(f"%{escape_like(needle)}%", escape="\\"), False)


def library_years(db: Session, project_id: int) -> List[int]:
    """Calendar years that occur in the project's capture times."""
    first, last = (
        db.query(func.min(Photo.taken_at), func.max(Photo.taken_at))
        .filter(Photo.project_id == int(project_id), Photo.deleted_at.is_(None))
        .one()
    )
    if first is None or last is None:
        return []
    return list(range(int(first.year), int(last.year) + 1))


def strict_scope_ids(
    db: Session,
    *,
    project_id: int,
    predicates: Sequence[Any],
    limit: int,
    folder_subquery: Optional[Select] = None,
    order: str = "id",
) -> Tuple[List[int], bool]:
    """``(ids, overflow)``: photos satisfying every pushed fact."""
    query = (
        db.query(Photo.id)
        .filter(Photo.project_id == int(project_id), Photo.deleted_at.is_(None), *predicates)
    )
    if folder_subquery is not None:
        query = query.filter(Photo.id.in_(folder_subquery))
    query = (
        query.order_by(Photo.taken_at.desc().nullslast(), Photo.id.desc())
        if order == "recent"
        else query.order_by(Photo.id)
    )
    rows = query.limit(int(limit) + 1).all()
    ids = [int(row[0]) for row in rows]
    return ids[: int(limit)], len(ids) > int(limit)


def scope_page(
    db: Session,
    *,
    project_id: int,
    predicates: Sequence[Any],
    offset: int,
    limit: int,
    folder_subquery: Optional[Select] = None,
    sort_field: str = "relevance",
    direction: str = "desc",
) -> Tuple[int, List[int]]:
    """``(exact total, ids of one page)`` of a fact-only answer (R11).

    The page order is the order ``ranking.sort_key`` gives photos of equal
    score: the sort column with missing values last, then the id descending
    (``relevance`` is the id alone).
    """
    query = db.query(Photo.id).filter(Photo.project_id == int(project_id), Photo.deleted_at.is_(None), *predicates)
    if folder_subquery is not None:
        query = query.filter(Photo.id.in_(folder_subquery))
    total = int(query.with_entities(func.count(Photo.id)).scalar() or 0)
    order: List[Any] = []
    if sort_field in {"taken_at", "created_at"}:
        column = getattr(Photo, sort_field)
        order.append((column.asc() if str(direction).lower() == "asc" else column.desc()).nullslast())
    order.append(Photo.id.desc())
    # shortcut: OFFSET paging re-reads the skipped rows; switch to a keyset cursor if deep pages get slow.
    rows = query.order_by(*order).offset(max(0, int(offset))).limit(max(0, int(limit))).all()
    return total, [int(row[0]) for row in rows]


# ── Boolean scope: facts only, OR and NOT included ──────────────────────────


def boolean_scope_ids(
    db: Session,
    *,
    plan: QueryPlanV3,
    grounded: GroundedQueryPlan,
    compiled: CompiledPlan,
    project_id: int,
    limit: int,
    folder_subquery: Optional[Select] = None,
    order: str = "id",
) -> Tuple[Optional[List[int]], bool, bool]:
    """Ids of :func:`boolean_scope_terms`: ``(ids, overflow, approximate)``."""
    terms, approximate = boolean_scope_terms(
        db, plan=plan, grounded=grounded, compiled=compiled, project_id=project_id
    )
    if terms is None:
        return None, False, False
    if not terms:
        return [], False, approximate
    ids, overflow = strict_scope_ids(
        db,
        project_id=project_id,
        predicates=[or_(*terms)],
        limit=limit,
        folder_subquery=folder_subquery,
        order=order,
    )
    return ids, overflow, approximate


def boolean_scope_terms(
    db: Session,
    *,
    plan: QueryPlanV3,
    grounded: GroundedQueryPlan,
    compiled: CompiledPlan,
    project_id: int,
) -> Tuple[Optional[List[Any]], bool]:
    """Complete-match set of a tree that contains bound facts only.

    Each fact leaf has three states in a row: *satisfied* (its predicate),
    *refuted* (the null-safe complement: the value is known and differs) or
    unknown. The scope enumerates the leaf states for which the tree is TRUE
    and turns each into one AND term of satisfied / refuted predicates;
    unknown leaves do not enter the term. A row whose facts are all unknown
    therefore belongs to no term and is never taken for a complete match.
    Returns ``(terms, approximate)``; the rows are the ``OR`` of the terms.
    ``terms`` is None when the tree holds no bound fact at all.

    A fact that SQL cannot decide (an unbound person, a face count, ...) only
    ever has the value unknown here: a row is a complete match only where the
    tree is TRUE whatever that fact turns out to be. An OR over one bound and
    one unbound person therefore still returns the photos of the bound one.
    """
    tree = _rename_refs(plan.expression)
    leaves = _renamed_leaves(tree, plan)
    if not leaves:
        return None, False
    years = library_years(db, project_id)

    satisfied_of: Dict[str, List[Any]] = {}
    refuted_of: Dict[str, Optional[List[Any]]] = {}
    undecidable: set = set()
    for key, condition, _polarity in leaves:
        predicates = _condition_predicates(plan, grounded, condition, project_id, years)
        if not predicates:
            undecidable.add(key)
            continue
        satisfied_of[key] = predicates
        refuted_of[key] = _refuted_predicates(condition, predicates)

    terms: List[Any] = []
    approximate = False
    if len(leaves) <= MAX_BOOLEAN_LEAVES:
        # A row is a complete match when the tree is TRUE for the row's leaf
        # values. A leaf that is UNKNOWN in such an assignment never matters
        # (a formula that is TRUE stays TRUE whatever that leaf turns out to
        # be), so only satisfied and refuted leaves enter the term.
        seen: set = set()
        domains = [
            (UNCERTAIN,) if key in undecidable else (MATCHED, CONTRADICTED, UNCERTAIN)
            for key, _condition, _polarity in leaves
        ]
        for assignment in itertools.product(*domains):
            # The tree still contains its NOT nodes: the evaluator flips a
            # negated leaf itself, so the fact's state is passed unchanged.
            status = {key: leaf for (key, _condition, _polarity), leaf in zip(leaves, assignment)}
            if evaluate_expression(tree, status.get) != TriState.TRUE:
                continue
            parts: List[Any] = []
            signature: List[Tuple[str, str]] = []
            for (key, _condition, _polarity), leaf in zip(leaves, assignment):
                if leaf == UNCERTAIN:
                    continue
                if leaf == MATCHED:
                    parts.extend(satisfied_of[key])
                    signature.append((key, "+"))
                    continue
                if refuted_of[key] is None:
                    # The fact cannot be refuted in SQL: this assignment has
                    # no selectable rows (other assignments still cover them).
                    parts = []
                    break
                parts.extend(refuted_of[key] or [])
                signature.append((key, "-"))
            if not parts or tuple(signature) in seen:
                continue
            seen.add(tuple(signature))
            terms.append(and_(*parts))
            if len(terms) > MAX_BOOLEAN_TERMS:
                approximate = True
                break
    if approximate or len(leaves) > MAX_BOOLEAN_LEAVES:
        # Too many leaves or terms to enumerate: at least follow every wanted fact.
        approximate = True
        terms = [and_(*(satisfied_of[key] or [])) for key, _c, polarity in leaves if polarity > 0]
    return terms, approximate


def _rename_refs(expression: Any) -> Any:
    """Copy of the tree whose refs are unique ``id#polarity`` keys."""

    def walk(node: Any, polarity: int) -> Any:
        op, ref, child, children = node_parts(node)
        if op == "ref" and ref is not None:
            return {"op": "ref", "ref": f"{ref}#{polarity:+d}"}
        if op == "not" and child is not None:
            return {"op": "not", "child": walk(child, -polarity)}
        if op in {"and", "or"}:
            return {"op": op, "children": [walk(item, polarity) for item in children or []]}
        return {"op": op}

    return walk(expression, 1)


def _renamed_leaves(tree: Any, plan: QueryPlanV3) -> List[Tuple[str, Any, int]]:
    """``(key, condition, polarity)`` for every fact leaf, in tree order."""
    conditions = plan.condition_by_id()
    leaves: List[Tuple[str, Any, int]] = []
    for key in _ref_keys(tree):
        condition_id, polarity = key.rsplit("#", 1)
        condition = conditions.get(condition_id)
        if condition is not None:
            leaves.append((key, condition, int(polarity)))
    return leaves


def _ref_keys(tree: Any) -> List[str]:
    keys: List[str] = []

    def walk(node: Any) -> None:
        op, ref, child, children = node_parts(node)
        if op == "ref" and ref is not None:
            if str(ref) not in keys:
                keys.append(str(ref))
        elif op == "not" and child is not None:
            walk(child)
        elif op in {"and", "or"}:
            for item in children or []:
                walk(item)

    walk(tree)
    return keys


def _condition_predicates(
    plan: QueryPlanV3,
    grounded: GroundedQueryPlan,
    condition: Any,
    project_id: int,
    years: Sequence[int],
) -> List[Any]:
    if _pushable_reason(condition, grounded) is not None:
        return []
    single = CompiledPlan(required_ids=[condition.id], pushable_ids=[condition.id])
    groups = pushdown_predicates(plan, grounded, single, project_id=project_id, years=years)
    if condition.id in single.not_pushed:
        return []
    return [item for _name, made in groups for item in made]


def _refuted_predicates(condition: Any, predicates: List[Any]) -> Optional[List[Any]]:
    """Rows where the fact is contradicted: the value is known and differs."""
    if isinstance(condition, EntityCondition):
        if condition.entity_type != "place":
            return None  # a missing face assignment never refutes a person
        named = [
            and_(getattr(Photo, column).isnot(None), getattr(Photo, column) != "")
            for column in SPECIFIC_LOCATION_COLUMNS
        ]
        return [or_(*named), not_(and_(*predicates))]
    if not isinstance(condition, MetadataCondition):
        return None
    spec = METADATA_FIELDS.get(condition.field)
    if spec is None:
        return None
    if spec.value_type == "temporal":
        return [Photo.taken_at.isnot(None), not_(and_(*predicates))]
    if spec.value_type == "boolean":
        return [not_(and_(*predicates))]
    if spec.value_type == "text":
        return [or_(Photo.camera_make.isnot(None), Photo.camera_model.isnot(None)), not_(and_(*predicates))]
    return [getattr(Photo, spec.column).isnot(None), not_(and_(*predicates))]


def relaxed_scopes(
    db: Session,
    *,
    project_id: int,
    groups: Sequence[Tuple[str, List[Any]]],
    limit: int,
    folder_subquery: Optional[Select] = None,
) -> Dict[str, List[int]]:
    """Leave-one-out scopes: ``{relaxed condition id: photo ids}``.

    Each scope satisfies every pushed fact but one. Such photos can never be
    complete matches on that fact alone, but they are legitimate partial
    candidates — a photo with no capture time must stay reachable.
    """
    if len(groups) < 2 or len(groups) > MAX_RELAXED_SCOPES:
        return {}
    result: Dict[str, List[int]] = {}
    for index, (dropped, _predicates) in enumerate(groups):
        predicates = [item for position, (_name, made) in enumerate(groups) if position != index for item in made]
        ids, _overflow = strict_scope_ids(
            db,
            project_id=project_id,
            predicates=predicates,
            limit=limit,
            folder_subquery=folder_subquery,
            order="recent",
        )
        result[dropped] = ids
    return result


__all__ = [
    "MAX_BOOLEAN_LEAVES",
    "MAX_EXPANDED_YEARS",
    "MAX_RELAXED_SCOPES",
    "CompiledPlan",
    "boolean_scope_ids",
    "compile_plan",
    "library_years",
    "pushdown_predicates",
    "relaxed_scopes",
    "strict_scope_ids",
]
