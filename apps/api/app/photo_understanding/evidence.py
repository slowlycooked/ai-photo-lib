"""Per-condition evidence over stored photo evidence (photo side of Search V3).

The query planner splits a query into independent conditions. For every
candidate photo and every condition this module produces one evidence record:

``{"photo_id", "condition_id", "status", "score", "sources", "reason"}``

with ``status`` in ``matched`` / ``contradicted`` / ``uncertain`` / ``unknown``.
Boolean evaluation of the plan expression stays with the search engine; this
module only supplies evidence and never decides a whole query.

Guarantees (design sections 6, 8.2, 9):

* A low vector similarity is *not* a contradiction — semantic evidence is
  never ``contradicted`` by a distance.
* "Not retrieved" and "no evidence" are different: a photo without a document
  for a facet is ``unknown``.
* A relation is never inferred from co-occurrence. It needs a verified
  object↔person binding plus structured participants/attributes, and an
  automatic (probable) binding caps the result at ``uncertain``.
* No intent list, no domain dictionary: concepts are compared by normalized
  exact/containment or by embedding similarity.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import (
    SOURCE_KIND_LEGACY,
    SOURCE_KIND_V3,
)
from .contract import EMBEDDABLE_STATUSES, LEGACY_SCHEMA_VERSION, normalize_concept
from .grounding import LEVEL_VERIFIED, PersonObject

MATCHED = "matched"
CONTRADICTED = "contradicted"
UNCERTAIN = "uncertain"
UNKNOWN = "unknown"
EVIDENCE_STATUSES: Tuple[str, ...] = (MATCHED, CONTRADICTED, UNCERTAIN, UNKNOWN)

SCORE_EXACT = 1.0
SCORE_CONTAINS = 0.85
SCORE_INFERRED = 0.8
SCORE_UNCERTAIN = 0.5

#: Defaults mirror the existing search quality gates (``vector_strict_score``
#: 0.42 and the entity/object vector-only gate 0.62).
DEFAULT_MATCH_SIMILARITY = 0.62
DEFAULT_UNCERTAIN_SIMILARITY = 0.42
DEFAULT_INFERRED_MATCH_CONFIDENCE = 0.80


@dataclass(frozen=True)
class EvidenceThresholds:
    match_similarity: float = DEFAULT_MATCH_SIMILARITY
    uncertain_similarity: float = DEFAULT_UNCERTAIN_SIMILARITY
    inferred_match_confidence: float = DEFAULT_INFERRED_MATCH_CONFIDENCE


#: Plan facet → document facets to use, most specific first. The last entry is
#: always a general fallback so an unknown concept is never refused.
FACET_ROUTES: Dict[str, Tuple[str, ...]] = {
    "scene": ("scene", "global"),
    "activity": ("activity", "global"),
    "object": ("object", "global"),
    "attribute": ("attribute", "global"),
    "appearance": ("attribute", "object", "global"),
    "composition": ("global", "attribute"),
    "style": ("global", "attribute"),
    "emotion": ("global",),
    "general": ("global", "object", "scene", "activity", "attribute"),
}
DEFAULT_FACET = "general"

#: Structured dimensions of a V3 payload that hold evidence for a document facet.
STRUCTURAL_DIMENSIONS: Dict[str, Tuple[str, ...]] = {
    "scene": ("scenes",),
    "activity": ("activities",),
    "object": ("objects",),
    "attribute": ("objects.attributes", "visual_attributes"),
}
#: Legacy tag columns that really hold evidence for a facet (Stage A).
LEGACY_TAG_COLUMNS: Dict[str, str] = {
    "scene": "scene_tags",
    "activity": "activity_tags",
    "object": "object_tags",
}
#: Legacy composite vector to consult when no semantic vector exists.
LEGACY_COMPOSITE_FIELDS: Dict[str, str] = {
    "scene": "tag_embedding",
    "activity": "tag_embedding",
    "object": "tag_embedding",
    "general": "content_embedding",
}
DEFAULT_LEGACY_COMPOSITE_FIELD = "content_embedding"

_MAX_QUERIES_PER_CONDITION = 3
_MAX_TOTAL_QUERY_TEXTS = 24


def document_facets_for(facet: Optional[str]) -> Tuple[str, ...]:
    normalized = str(facet or "").strip().lower()
    return FACET_ROUTES.get(normalized, FACET_ROUTES[DEFAULT_FACET])


# ── Clauses (duck-typed view of a QueryPlan V3) ──────────────────────────────


@dataclass(frozen=True)
class SemanticClause:
    condition_id: str
    facet: str
    concept: str
    retrieval_queries: Tuple[str, ...] = ()

    @property
    def query_texts(self) -> Tuple[str, ...]:
        texts: List[str] = []
        for text in (self.concept, *self.retrieval_queries):
            cleaned = str(text or "").strip()
            if cleaned and cleaned not in texts:
                texts.append(cleaned)
        return tuple(texts[:_MAX_QUERIES_PER_CONDITION])


@dataclass(frozen=True)
class TextClause:
    condition_id: str
    target: str
    text: str


@dataclass(frozen=True)
class EntityClause:
    condition_id: str
    entity_type: str
    reference: str


@dataclass(frozen=True)
class RelationClause:
    """``arguments`` is a tuple of ``(role, condition ids)`` pairs."""

    condition_id: str
    predicate: str
    description: str
    arguments: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()

    def argument_ids(self, *roles: str) -> Tuple[str, ...]:
        ids: List[str] = []
        for role, values in self.arguments:
            if role in roles:
                for value in values:
                    if value not in ids:
                        ids.append(value)
        return tuple(ids)

    def participants(self) -> Tuple[str, ...]:
        return self.argument_ids("participants", "participant", "person", "people", "subject")

    def referenced_ids(self) -> Tuple[str, ...]:
        ids: List[str] = []
        for _role, values in self.arguments:
            for value in values:
                if value not in ids:
                    ids.append(value)
        return tuple(ids)


@dataclass
class PlanClauses:
    """Conditions of a plan grouped by what the photo side can evaluate."""

    semantic: List[SemanticClause] = field(default_factory=list)
    text: List[TextClause] = field(default_factory=list)
    relation: List[RelationClause] = field(default_factory=list)
    entity: List[EntityClause] = field(default_factory=list)
    unsupported: List[str] = field(default_factory=list)

    def semantic_by_id(self) -> Dict[str, SemanticClause]:
        return {clause.condition_id: clause for clause in self.semantic}

    def text_by_id(self) -> Dict[str, TextClause]:
        return {clause.condition_id: clause for clause in self.text}

    def relation_by_id(self) -> Dict[str, RelationClause]:
        return {clause.condition_id: clause for clause in self.relation}

    def entity_ids(self) -> Tuple[str, ...]:
        return tuple(clause.condition_id for clause in self.entity)


def _field(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _as_id_list(value: Any) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return (str(value),)


def clauses_from_plan(plan: Any) -> PlanClauses:
    """Group plan conditions. Works with QueryPlan V3 models or plain dicts.

    Nothing is mapped back to V2 intents or term tiers; unknown condition
    kinds are reported in ``unsupported`` and simply not evaluated here.
    """
    conditions = plan if isinstance(plan, (list, tuple)) else _field(plan, "conditions", []) or []
    clauses = PlanClauses()
    for condition in conditions:
        kind = str(_field(condition, "kind", "") or "").strip().lower()
        condition_id = str(_field(condition, "id", "") or "")
        if not condition_id:
            continue
        if kind == "semantic":
            clauses.semantic.append(
                SemanticClause(
                    condition_id=condition_id,
                    facet=str(_field(condition, "facet", DEFAULT_FACET) or DEFAULT_FACET),
                    concept=str(_field(condition, "concept", "") or ""),
                    retrieval_queries=_as_id_list(_field(condition, "retrieval_queries")),
                )
            )
        elif kind == "text":
            clauses.text.append(
                TextClause(
                    condition_id=condition_id,
                    target=str(_field(condition, "target", "any") or "any"),
                    text=str(_field(condition, "text", "") or ""),
                )
            )
        elif kind == "relation":
            raw_arguments = _field(condition, "arguments", {}) or {}
            arguments: List[Tuple[str, Tuple[str, ...]]] = []
            if isinstance(raw_arguments, dict):
                for role, values in raw_arguments.items():
                    arguments.append((str(role), _as_id_list(values)))
            clauses.relation.append(
                RelationClause(
                    condition_id=condition_id,
                    predicate=str(_field(condition, "predicate", "") or ""),
                    description=str(_field(condition, "description", "") or ""),
                    arguments=tuple(arguments),
                )
            )
        elif kind == "entity":
            clauses.entity.append(
                EntityClause(
                    condition_id=condition_id,
                    entity_type=str(_field(condition, "entity_type", "") or ""),
                    reference=str(_field(condition, "reference", "") or ""),
                )
            )
        else:
            # metadata and anything new: evaluated by other retrievers.
            clauses.unsupported.append(condition_id)
    return clauses


# ── Analysis view ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AnalysisView:
    """Read-only view of one stored analysis (V3 payload or legacy columns)."""

    source_kind: str
    caption: str
    scene_tags: Tuple[str, ...]
    object_tags: Tuple[str, ...]
    activity_tags: Tuple[str, ...]
    ocr_text: str
    payload: Optional[Dict[str, Any]]
    is_stale: bool = False

    @classmethod
    def from_analysis(cls, analysis: Any) -> "AnalysisView":
        def tags(name: str) -> Tuple[str, ...]:
            values = getattr(analysis, name, None) or []
            return tuple(str(value).strip() for value in values if str(value).strip())

        payload = getattr(analysis, "semantic_payload", None)
        schema_version = str(getattr(analysis, "schema_version", None) or LEGACY_SCHEMA_VERSION)
        if not isinstance(payload, dict) or schema_version == LEGACY_SCHEMA_VERSION:
            payload = None
        return cls(
            source_kind=SOURCE_KIND_V3 if payload else SOURCE_KIND_LEGACY,
            caption=str(getattr(analysis, "caption", None) or ""),
            scene_tags=tags("scene_tags"),
            object_tags=tags("object_tags"),
            activity_tags=tags("activity_tags"),
            ocr_text=str(getattr(analysis, "ocr_text", None) or ""),
            payload=payload,
            is_stale=str(getattr(analysis, "analysis_status", "ready") or "ready") != "ready",
        )


# ── Evidence records ─────────────────────────────────────────────────────────


@dataclass
class EvidenceSource:
    type: str
    value: Optional[str] = None
    raw_score: Optional[float] = None
    model_version: Optional[str] = None
    facet: Optional[str] = None
    detail: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {"type": self.type}
        if self.value is not None:
            result["value"] = self.value
        if self.raw_score is not None:
            result["raw_score"] = round(float(self.raw_score), 6)
        if self.model_version is not None:
            result["model_version"] = self.model_version
        if self.facet is not None:
            result["facet"] = self.facet
        if self.detail:
            result["detail"] = self.detail
        return result


@dataclass
class ConditionEvidence:
    photo_id: int
    condition_id: str
    status: str
    score: float
    sources: List[EvidenceSource] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "photo_id": int(self.photo_id),
            "condition_id": self.condition_id,
            "status": self.status,
            "score": round(float(self.score), 6),
            "sources": [source.to_dict() for source in self.sources],
            "reason": self.reason,
        }


def unknown_evidence(photo_id: int, condition_id: str, reason: str) -> ConditionEvidence:
    return ConditionEvidence(
        photo_id=photo_id, condition_id=condition_id, status=UNKNOWN, score=0.0, reason=reason
    )


# ── Concept comparison ────────────────────────────────────────────────────────


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def concept_match(query: str, candidate: str) -> Optional[str]:
    """``"exact"`` / ``"contains"`` / ``None`` — no synonyms, no dictionary."""
    left = normalize_concept(query)
    right = normalize_concept(candidate)
    if not left or not right:
        return None
    if left == right:
        return "exact"
    # Substring containment is only safe for scripts without word spacing;
    # for spaced scripts an exact match or an embedding is required.
    if len(left) >= 2 and len(right) >= 2 and (_has_cjk(left) or _has_cjk(right)):
        if left in right or right in left:
            return "contains"
    return None


def _status_of(item: Any) -> str:
    return str(_field(item, "status", "observed") or "observed")


def _confidence_of(item: Any) -> Optional[float]:
    value = _field(item, "confidence")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _items(payload: Optional[Dict[str, Any]], name: str) -> List[Dict[str, Any]]:
    if not payload:
        return []
    values = payload.get(name)
    return [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []


@dataclass(frozen=True)
class _StructuredHit:
    status: str
    score: float
    source: EvidenceSource
    reason: str


def _rank_key(hit: _StructuredHit) -> Tuple[int, float]:
    order = {MATCHED: 2, UNCERTAIN: 1, UNKNOWN: 0}
    return (order.get(hit.status, 0), hit.score)


def _hit_for_item(
    item: Any,
    concept: str,
    source_type: str,
    ref_id: Any,
    thresholds: EvidenceThresholds,
) -> Optional[_StructuredHit]:
    match = concept_match(concept, str(_field(item, "concept", "") or ""))
    if match is None or _status_of(item) not in EMBEDDABLE_STATUSES + ("uncertain",):
        return None
    status_value = _status_of(item)
    confidence = _confidence_of(item)
    base = SCORE_EXACT if match == "exact" else SCORE_CONTAINS
    if status_value == "observed":
        status = MATCHED
        score = base
    elif status_value == "inferred":
        status = MATCHED if (confidence or 0.0) >= thresholds.inferred_match_confidence else UNCERTAIN
        score = base if status == MATCHED else SCORE_UNCERTAIN
    else:
        status = UNCERTAIN
        score = SCORE_UNCERTAIN
    label = str(_field(item, "concept", "") or "")
    return _StructuredHit(
        status=status,
        score=score,
        source=EvidenceSource(type=source_type, value=label, detail={"ref_id": ref_id} if ref_id else None),
        reason=f"{source_type} reports '{label}' ({match}, {status_value})",
    )


def _v3_structured(clause: SemanticClause, view: AnalysisView, thresholds: EvidenceThresholds) -> Optional[_StructuredHit]:
    if view.payload is None:
        return None
    hits: List[_StructuredHit] = []
    for facet in document_facets_for(clause.facet):
        if facet not in STRUCTURAL_DIMENSIONS:
            continue
        for dimension in STRUCTURAL_DIMENSIONS[facet]:
            if dimension == "objects.attributes":
                for obj in _items(view.payload, "objects"):
                    if _status_of(obj) not in EMBEDDABLE_STATUSES:
                        continue
                    for attribute in _get_list(obj, "attributes"):
                        if _status_of(attribute) not in EMBEDDABLE_STATUSES + ("uncertain",):
                            continue
                        name = str(_field(attribute, "name", "") or "")
                        value = str(_field(attribute, "value", "") or "")
                        match = concept_match(clause.concept, value) or concept_match(clause.concept, f"{value}{name}")
                        if match is None:
                            continue
                        status_value = _status_of(attribute)
                        confidence = _confidence_of(attribute)
                        base = SCORE_EXACT if match == "exact" else SCORE_CONTAINS
                        if status_value == "observed":
                            status, score = MATCHED, base
                        elif status_value == "inferred" and (confidence or 0.0) >= thresholds.inferred_match_confidence:
                            status, score = MATCHED, SCORE_INFERRED
                        else:
                            status, score = UNCERTAIN, SCORE_UNCERTAIN
                        hits.append(
                            _StructuredHit(
                                status=status,
                                score=score,
                                source=EvidenceSource(
                                    type="objects.attributes",
                                    value=f"{value}",
                                    detail={"ref_id": _field(obj, "id"), "name": name},
                                ),
                                reason=f"object attribute '{name}: {value}' ({match}, {status_value})",
                            )
                        )
                continue
            for index, item in enumerate(_items(view.payload, dimension)):
                hit = _hit_for_item(
                    item,
                    clause.concept,
                    source_type=dimension,
                    ref_id=_field(item, "id") or index,
                    thresholds=thresholds,
                )
                if hit is not None:
                    hits.append(hit)
    if not hits and view.caption:
        match = concept_match(clause.concept, view.caption)
        if match is not None:
            hits.append(
                _StructuredHit(
                    status=UNCERTAIN,
                    score=SCORE_UNCERTAIN,
                    source=EvidenceSource(type="caption", value=view.caption[:120]),
                    reason=f"caption mentions the concept ({match}) without structured evidence",
                )
            )
    return max(hits, key=_rank_key) if hits else None


def _get_list(item: Any, name: str) -> List[Any]:
    values = _field(item, name)
    if isinstance(values, list):
        return [value for value in values if isinstance(value, dict)]
    return []


def _ocr_items(payload: Optional[Dict[str, Any]]) -> List[Any]:
    ocr = payload.get("ocr") if payload else None
    return _get_list(ocr, "items") if isinstance(ocr, dict) else []


def _legacy_structured(clause: SemanticClause, view: AnalysisView) -> Optional[_StructuredHit]:
    columns = {
        "scene_tags": view.scene_tags,
        "activity_tags": view.activity_tags,
        "object_tags": view.object_tags,
    }
    hits: List[_StructuredHit] = []
    for facet in document_facets_for(clause.facet):
        column = LEGACY_TAG_COLUMNS.get(facet)
        if column is None:
            continue
        for tag in columns[column]:
            match = concept_match(clause.concept, tag)
            if match is None:
                continue
            hits.append(
                _StructuredHit(
                    status=MATCHED,
                    score=SCORE_EXACT if match == "exact" else SCORE_CONTAINS,
                    source=EvidenceSource(type=column, value=tag),
                    reason=f"legacy {column} contains '{tag}' ({match})",
                )
            )
    if not hits and view.caption:
        match = concept_match(clause.concept, view.caption)
        if match is not None:
            hits.append(
                _StructuredHit(
                    status=UNCERTAIN,
                    score=SCORE_UNCERTAIN,
                    source=EvidenceSource(type="caption", value=view.caption[:120]),
                    reason="legacy caption mentions the concept without a facet tag",
                )
            )
    return max(hits, key=_rank_key) if hits else None


def evaluate_structured(
    clause: SemanticClause,
    view: Optional[AnalysisView],
    thresholds: EvidenceThresholds = EvidenceThresholds(),
) -> Optional[_StructuredHit]:
    """Strongest structured (non-vector) evidence for a semantic condition."""
    if view is None:
        return None
    if view.source_kind == SOURCE_KIND_V3:
        return _v3_structured(clause, view, thresholds)
    return _legacy_structured(clause, view)


@dataclass(frozen=True)
class VectorVerdict:
    status: str
    score: float
    facet: str
    fallback_facet: bool


def evaluate_vector(
    clause: SemanticClause,
    similarities: Dict[str, float],
    thresholds: EvidenceThresholds = EvidenceThresholds(),
) -> Optional[VectorVerdict]:
    """Vector evidence per facet. Low similarity yields ``None`` (unknown)."""
    route = document_facets_for(clause.facet)
    candidates = [
        (facet, float(score)) for facet, score in similarities.items() if score == score and score >= 0.0
    ]
    if not candidates:
        return None
    primary = [item for item in candidates if item[0] == route[0]]
    chosen_facet, best = max(primary, key=lambda item: item[1]) if primary else max(candidates, key=lambda item: item[1])
    if best >= thresholds.match_similarity:
        status = MATCHED
    elif best >= thresholds.uncertain_similarity:
        status = UNCERTAIN
    else:
        return None
    return VectorVerdict(
        status=status,
        score=best,
        facet=chosen_facet,
        fallback_facet=chosen_facet != route[0],
    )


def combine_evidence(
    *,
    photo_id: int,
    clause: SemanticClause,
    structured: Optional[_StructuredHit],
    vector: Optional[VectorVerdict],
    model_version: Optional[str],
    legacy_fallback: bool = False,
) -> ConditionEvidence:
    """Merge structured and vector evidence for one photo and one condition."""
    sources: List[EvidenceSource] = []
    statuses: List[Tuple[int, float]] = []
    reasons: List[str] = []
    if structured is not None:
        sources.append(structured.source)
        order = {MATCHED: 2, UNCERTAIN: 1}
        statuses.append((order.get(structured.status, 0), structured.score))
        reasons.append(structured.reason)
    if vector is not None:
        source = EvidenceSource(
            type="legacy_composite_embedding" if legacy_fallback else "text_embedding",
            raw_score=vector.score,
            model_version=model_version,
            facet=vector.facet,
        )
        if legacy_fallback:
            source.detail = {
                "limitation": "legacy composite vector mixes caption/tags with path, time and GPS text"
            }
        elif vector.fallback_facet:
            source.detail = {"limitation": "general facet fallback; no dedicated facet vector matched"}
        sources.append(source)
        order = {MATCHED: 2, UNCERTAIN: 1}
        statuses.append((order.get(vector.status, 0), vector.score))
        reasons.append(f"{vector.facet} document similarity {vector.score:.3f} ({vector.status})")
    if not statuses:
        return unknown_evidence(
            photo_id,
            clause.condition_id,
            "no structured evidence and no vector similarity reached the uncertain threshold",
        )
    best_level = max(level for level, _ in statuses)
    score = max(score for level, score in statuses if level == best_level)
    status = MATCHED if best_level == 2 else UNCERTAIN
    return ConditionEvidence(
        photo_id=photo_id,
        condition_id=clause.condition_id,
        status=status,
        score=score,
        sources=sources,
        reason="; ".join(reasons),
    )


# ── Text conditions ──────────────────────────────────────────────────────────


def evaluate_text(clause: TextClause, view: Optional[AnalysisView], photo_id: int = 0) -> ConditionEvidence:
    if view is None:
        return unknown_evidence(photo_id, clause.condition_id, "no analysis")
    if clause.target == "file_name":
        return unknown_evidence(photo_id, clause.condition_id, "file names are evaluated by the lexical retriever")
    needle = str(clause.text or "").strip().lower()
    if not needle:
        return unknown_evidence(photo_id, clause.condition_id, "empty text condition")
    haystack = view.ocr_text.lower()
    if view.payload is not None:
        ocr_items = [str(_field(item, "text", "") or "") for item in _ocr_items(view.payload)]
        haystack = "\n".join(ocr_items).lower()
    if needle in haystack:
        return ConditionEvidence(
            photo_id=photo_id,
            condition_id=clause.condition_id,
            status=MATCHED,
            score=SCORE_EXACT,
            sources=[EvidenceSource(type="ocr_text", value=clause.text)],
            reason="OCR text contains the literal text",
        )
    return unknown_evidence(photo_id, clause.condition_id, "OCR text does not contain the literal text (not a contradiction)")


# ── Relation conditions ──────────────────────────────────────────────────────


def _activity_participation_ok(
    activity_clause: SemanticClause,
    payload: Dict[str, Any],
    required_objects: Sequence[Sequence[str]],
) -> Tuple[Optional[bool], List[EvidenceSource]]:
    """``(verified, sources)``: do all participants' objects share one activity?"""
    activities = [
        item
        for item in _items(payload, "activities")
        if _status_of(item) in EMBEDDABLE_STATUSES
        and concept_match(activity_clause.concept, str(_field(item, "concept", "") or "")) is not None
    ]
    if not activities:
        return None, []
    sources = [
        EvidenceSource(
            type="activities",
            value=str(_field(item, "concept", "") or ""),
            detail={"ref_id": _field(item, "id"), "participants": list(_as_id_list(_field(item, "participants")))},
        )
        for item in activities
    ]
    with_participants = [item for item in activities if _as_id_list(_field(item, "participants"))]
    if not with_participants:
        return False, sources  # activity present, participants not reported
    for item in with_participants:
        declared = set(_as_id_list(_field(item, "participants")))
        if all(any(obj_id in declared for obj_id in objects) for objects in required_objects):
            return True, sources
    return False, sources


def _attribute_held(
    attribute_clause: SemanticClause,
    payload: Dict[str, Any],
    object_ids: Sequence[str],
) -> List[EvidenceSource]:
    sources: List[EvidenceSource] = []
    for obj in _items(payload, "objects"):
        if str(_field(obj, "id", "")) not in object_ids:
            continue
        for attribute in _get_list(obj, "attributes"):
            if _status_of(attribute) not in EMBEDDABLE_STATUSES:
                continue
            name = str(_field(attribute, "name", "") or "")
            value = str(_field(attribute, "value", "") or "")
            if concept_match(attribute_clause.concept, value) or concept_match(attribute_clause.concept, f"{value}{name}"):
                sources.append(
                    EvidenceSource(
                        type="objects.attributes",
                        value=f"{name}: {value}",
                        detail={"ref_id": _field(obj, "id")},
                    )
                )
    return sources


def evaluate_relation(
    clause: RelationClause,
    *,
    photo_id: int,
    view: Optional[AnalysisView],
    clauses: PlanClauses,
    person_objects: Dict[str, List[PersonObject]],
) -> ConditionEvidence:
    """Role-based relation evaluation. Co-occurrence alone never matches.

    ``person_objects`` maps an entity condition id to the visual objects bound
    to that (grounded) person in this photo. Roles used: ``participants``
    (entity ids), ``activity`` and ``attribute`` (semantic condition ids).
    """
    if view is None or view.payload is None:
        return unknown_evidence(
            photo_id,
            clause.condition_id,
            "relation needs a PhotoUnderstanding V3 analysis of this photo",
        )
    participants = clause.participants()
    if not participants:
        return unknown_evidence(photo_id, clause.condition_id, "relation has no participant arguments")
    if any(not person_objects.get(participant) for participant in participants):
        return unknown_evidence(
            photo_id,
            clause.condition_id,
            "no verified or probable object is bound to every participant in this photo",
        )

    per_participant = [person_objects[participant] for participant in participants]
    required_objects: List[Sequence[str]] = [
        list(dict.fromkeys(obj.object_id for obj in objects)) for objects in per_participant
    ]
    weak = any(obj.level != LEVEL_VERIFIED for objects in per_participant for obj in objects)
    binding_sources = [
        EvidenceSource(
            type="object_person_binding",
            value=f"person:{obj.person_id} object:{obj.object_id}",
            detail={"level": obj.level, "face_detection_id": obj.face_detection_id},
        )
        for objects in per_participant
        for obj in objects
    ]
    semantic_by_id = clauses.semantic_by_id()

    def _result(status: str, score: float, sources: List[EvidenceSource], reason: str) -> ConditionEvidence:
        return ConditionEvidence(
            photo_id=photo_id, condition_id=clause.condition_id, status=status, score=score, sources=sources, reason=reason
        )

    activity_ids = clause.argument_ids("activity", "action")
    if activity_ids:
        activity_clause = semantic_by_id.get(activity_ids[0])
        if activity_clause is None:
            return unknown_evidence(photo_id, clause.condition_id, "referenced activity condition not found")
        ok, activity_sources = _activity_participation_ok(activity_clause, view.payload, required_objects)
        if ok is None:
            return unknown_evidence(photo_id, clause.condition_id, "the referenced activity is not reported for this photo")
        if ok is False:
            return unknown_evidence(
                photo_id,
                clause.condition_id,
                "the activity is reported, but its participants do not include every bound person object",
            )
        status = UNCERTAIN if weak else MATCHED
        return _result(status, SCORE_EXACT if status == MATCHED else SCORE_UNCERTAIN, binding_sources + activity_sources,
                       "every participant's object is declared as a participant of the same activity"
                       + (" (automatic binding only)" if weak else ""))

    attribute_ids = clause.argument_ids("attribute", "appearance", "wears", "wearing")
    if attribute_ids:
        attribute_clause = semantic_by_id.get(attribute_ids[0])
        if attribute_clause is None:
            return unknown_evidence(photo_id, clause.condition_id, "referenced attribute condition not found")
        sources: List[EvidenceSource] = []
        for objects in required_objects:
            held = _attribute_held(attribute_clause, view.payload, objects)
            if not held:
                return unknown_evidence(
                    photo_id,
                    clause.condition_id,
                    "the attribute is not reported on the participant's object (not a contradiction)",
                )
            sources.extend(held)
        status = UNCERTAIN if weak else MATCHED
        return _result(status, SCORE_EXACT if status == MATCHED else SCORE_UNCERTAIN, binding_sources + sources,
                       "the attribute is bound to every participant's object"
                       + (" (automatic binding only)" if weak else ""))

    # Participants only: co-presence of distinct, bound person objects.
    all_objects = [obj_id for objects in required_objects for obj_id in objects]
    if len(set(all_objects)) < len(all_objects):
        return unknown_evidence(photo_id, clause.condition_id, "participants resolve to the same visual object")
    status = UNCERTAIN if weak else MATCHED
    return _result(
        status,
        SCORE_EXACT if status == MATCHED else SCORE_UNCERTAIN,
        binding_sources,
        "every participant is bound to a distinct person object in this photo"
        + (" (automatic binding only)" if weak else ""),
    )
