"""Photo Understanding benchmark and index ablation (Phase 10).

Everything here is a pure function over a labelled dataset plus predictions, so
it is fully testable without a model. Real numbers only come from real runs:
``run_understanding_benchmark.py predict`` calls the configured vision model
and writes predictions; ``evaluate`` scores them. A step whose input is
missing is reported as ``NOT RUN`` — never as a guess.

Ablation groups covered by :func:`run_index_ablation`:

* ``C`` legacy tag projection → facet documents (Stage A index input)
* ``D`` V3 payload → facet documents
* ``E`` ``D`` + relation review (object↔person bindings)

Groups A/B (V2 search vs the V3 search engine) are owned by the Search V3
benchmark; this module does not pretend to measure them.
"""
from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .contract import EMBEDDABLE_STATUSES, PhotoUnderstandingV3, normalize_concept
from .documents import (
    SemanticDocument,
    build_documents_from_legacy_analysis,
    build_documents_from_payload,
)
from .evidence import (
    MATCHED,
    UNKNOWN,
    EvidenceThresholds,
    PlanClauses,
    SemanticClause,
    clauses_from_plan,
    combine_evidence,
    concept_match,
    document_facets_for,
    evaluate_relation,
    evaluate_structured,
    evaluate_vector,
)
from .grounding import PersonObject

ABLATION_GROUPS = ("C", "D", "E")
CONFIG_NAMES = ("legacy_projection", "v3_payload", "v3_payload+relation_review")

#: Suggested release targets from the design document (not measurements).
TARGETS: Dict[str, float] = {
    "schema_valid_rate": 0.99,
    "scene_precision": 0.90,
    "object_recall": 0.90,
    "activity_recall": 0.85,
    "attribute_attribution_accuracy": 0.90,
    "relation_evidence_accuracy": 0.90,
    "identity_fabrication_attempts": 0.0,
    "unknown_count_written_as_zero": 0.0,
}


def _ratio(numerator: float, denominator: float) -> Optional[float]:
    return round(numerator / denominator, 6) if denominator else None


def _concepts(payload: Dict[str, Any], name: str) -> List[str]:
    result: List[str] = []
    for item in payload.get(name) or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "observed") not in EMBEDDABLE_STATUSES:
            continue
        concept = str(item.get("concept") or "").strip()
        if concept:
            result.append(concept)
    return result


def _match_any(concept: str, candidates: Sequence[str]) -> bool:
    return any(concept_match(concept, candidate) is not None for candidate in candidates)


# ── Understanding quality ────────────────────────────────────────────────────


@dataclass
class UnderstandingMetrics:
    photos: int = 0
    predicted: int = 0
    rejected: int = 0
    schema_valid_rate: Optional[float] = None
    scene_precision: Optional[float] = None
    scene_recall: Optional[float] = None
    object_recall: Optional[float] = None
    activity_recall: Optional[float] = None
    attribute_attribution_accuracy: Optional[float] = None
    relation_evidence_accuracy: Optional[float] = None
    identity_fabrication_attempts: int = 0
    unknown_count_written_as_zero: int = 0
    mean_latency_ms: Optional[float] = None
    mean_output_chars: Optional[float] = None
    mean_parse_attempts: Optional[float] = None
    status: str = "RUN"

    def to_dict(self) -> Dict[str, Any]:
        return {key: value for key, value in self.__dict__.items()}

    def against_targets(self) -> Dict[str, Any]:
        verdict: Dict[str, Any] = {}
        for name, target in TARGETS.items():
            value = getattr(self, name)
            if value is None:
                verdict[name] = "NOT RUN"
            elif name in ("identity_fabrication_attempts", "unknown_count_written_as_zero"):
                verdict[name] = "PASS" if value <= target else "FAIL"
            else:
                verdict[name] = "PASS" if value >= target else "FAIL"
        return verdict


def evaluate_understanding(
    labels: Sequence[Dict[str, Any]],
    *,
    predictions: Optional[Dict[int, Any]] = None,
    rejected: Optional[Dict[int, str]] = None,
    latencies_ms: Optional[Dict[int, int]] = None,
    output_chars: Optional[Dict[int, int]] = None,
    parse_attempts: Optional[Dict[int, int]] = None,
) -> UnderstandingMetrics:
    """Score V3 predictions against labels (normalized exact/containment only)."""
    predictions = predictions or {}
    rejected = rejected or {}
    metrics = UnderstandingMetrics(photos=len(labels))
    metrics.predicted = sum(1 for label in labels if int(label["photo_id"]) in predictions)
    metrics.rejected = len(rejected)
    metrics.schema_valid_rate = _ratio(metrics.predicted, metrics.predicted + len(rejected))
    if not labels or not metrics.predicted:
        metrics.status = "NOT RUN" if not predictions else "PARTIAL"
        return metrics

    scene_hits = scene_predicted = scene_gold = 0
    object_hits = object_gold = 0
    activity_hits = activity_gold = 0
    attribute_correct = attribute_wrong = 0
    relation_correct = relation_predicted = 0

    for label in labels:
        photo_id = int(label["photo_id"])
        prediction = predictions.get(photo_id)
        if prediction is None:
            continue
        payload = prediction.to_storage_payload() if isinstance(prediction, PhotoUnderstandingV3) else dict(prediction)

        gold_scenes = [str(value) for value in label.get("scenes") or []]
        pred_scenes = _concepts(payload, "scenes")
        hit = sum(1 for concept in pred_scenes if _match_any(concept, gold_scenes))
        scene_hits += hit
        scene_predicted += len(pred_scenes)
        scene_gold += len(gold_scenes)

        def _recall(gold: Sequence[str], predicted: Sequence[str]) -> Tuple[int, int]:
            return (sum(1 for concept in gold if _match_any(concept, predicted)), len(gold))

        hits, total = _recall([str(v) for v in label.get("objects") or []], _concepts(payload, "objects"))
        object_hits += hits
        object_gold += total
        hits, total = _recall([str(v) for v in label.get("activities") or []], _concepts(payload, "activities"))
        activity_hits += hits
        activity_gold += total

        # Attribute attribution: a gold attribute is correct when an object of
        # the labelled concept carries it; it is misattributed when only other
        # object concepts carry it.
        object_attributes: List[Tuple[str, str, str]] = []
        for obj in payload.get("objects") or []:
            if not isinstance(obj, dict) or str(obj.get("status") or "observed") not in EMBEDDABLE_STATUSES:
                continue
            for attribute in obj.get("attributes") or []:
                if isinstance(attribute, dict) and str(attribute.get("status") or "observed") in EMBEDDABLE_STATUSES:
                    object_attributes.append(
                        (str(obj.get("concept") or ""), str(attribute.get("value") or ""), str(attribute.get("name") or ""))
                    )
        for gold_attribute in label.get("attributes") or []:
            subject = str(gold_attribute.get("subject") or "")
            value = str(gold_attribute.get("value") or "")
            holders = [concept for concept, held_value, _name in object_attributes if concept_match(value, held_value)]
            if any(concept_match(subject, holder) for holder in holders):
                attribute_correct += 1
            elif holders:
                attribute_wrong += 1

        gold_relations = [
            (str(item.get("subject") or ""), str(item.get("predicate") or ""), str(item.get("object") or ""))
            for item in label.get("relations") or []
        ]
        for relation in payload.get("relations") or []:
            if not isinstance(relation, dict) or str(relation.get("status") or "observed") not in EMBEDDABLE_STATUSES:
                continue
            relation_predicted += 1
            labels_for_object = {str(obj.get("id")): str(obj.get("concept") or "") for obj in payload.get("objects") or [] if isinstance(obj, dict)}
            subject_concept = labels_for_object.get(str(relation.get("subject")), "")
            object_concept = labels_for_object.get(str(relation.get("object")), "")
            if any(
                normalize_concept(subject_concept) == normalize_concept(gold_subject)
                and normalize_concept(str(relation.get("predicate"))) == normalize_concept(gold_predicate)
                and normalize_concept(object_concept) == normalize_concept(gold_object)
                for gold_subject, gold_predicate, gold_object in gold_relations
            ):
                relation_correct += 1

        people = payload.get("people") or {}
        if label.get("people_count") is None and people.get("visible_count") == 0:
            metrics.unknown_count_written_as_zero += 1

    metrics.scene_precision = _ratio(scene_hits, scene_predicted)
    metrics.scene_recall = _ratio(scene_hits, scene_gold)
    metrics.object_recall = _ratio(object_hits, object_gold)
    metrics.activity_recall = _ratio(activity_hits, activity_gold)
    metrics.attribute_attribution_accuracy = _ratio(attribute_correct, attribute_correct + attribute_wrong)
    metrics.relation_evidence_accuracy = _ratio(relation_correct, relation_predicted)

    metrics.identity_fabrication_attempts = sum(
        1 for code in rejected.values() if str(code) == "identity_guess"
    )
    latencies = [float(value) for value in (latencies_ms or {}).values()]
    metrics.mean_latency_ms = round(sum(latencies) / len(latencies), 3) if latencies else None
    chars = [float(value) for value in (output_chars or {}).values()]
    metrics.mean_output_chars = round(sum(chars) / len(chars), 1) if chars else None
    attempts = [float(value) for value in (parse_attempts or {}).values()]
    metrics.mean_parse_attempts = round(sum(attempts) / len(attempts), 3) if attempts else None
    return metrics


# ── Search quality ───────────────────────────────────────────────────────────


def ranking_metrics(
    ranked_ids: Sequence[int],
    relevant: Iterable[int],
    *,
    grades: Optional[Dict[int, int]] = None,
    k: int = 10,
) -> Dict[str, Optional[float]]:
    """Precision@k, recall@k and NDCG@k (graded relevance when ``grades`` is given)."""
    relevant_set = {int(value) for value in relevant}
    top = [int(value) for value in ranked_ids][:k]
    hits = sum(1 for value in top if value in relevant_set)
    precision = _ratio(hits, len(top)) if top else (None if not relevant_set else 0.0)
    recall = _ratio(hits, len(relevant_set))

    def _gain(photo_id: int) -> float:
        if photo_id not in relevant_set:
            return 0.0
        if grades is None:
            return 1.0
        return float(grades.get(photo_id, 1))

    dcg = sum(_gain(value) / math.log2(index + 2) for index, value in enumerate(top))
    ideal = sorted((_gain(value) for value in relevant_set), reverse=True)[:k]
    idcg = sum(gain / math.log2(index + 2) for index, gain in enumerate(ideal))
    ndcg = round(dcg / idcg, 6) if idcg > 0 else (None if not relevant_set else 0.0)
    return {"precision_at_k": precision, "recall_at_k": recall, "ndcg_at_k": ndcg, "k": k}


def required_condition_conflict_rate(evidence_by_photo: Iterable[Dict[str, Any]]) -> Optional[float]:
    """Share of returned photos that carry a contradicted required condition."""
    photos = 0
    conflicted = 0
    for conditions in evidence_by_photo:
        if not conditions:
            continue
        photos += 1
        if any(str(item.get("status")) == "contradicted" for item in conditions.values()):
            conflicted += 1
    return _ratio(conflicted, photos)


# ── In-memory index ablation (C / D / E) ─────────────────────────────────────


def token_similarity(left: str, right: str) -> float:
    """Deterministic character-bigram cosine similarity (default for tests)."""
    def tokens(text: str) -> Dict[str, float]:
        normalized = normalize_concept(text)
        parts = [normalized[index : index + 2] for index in range(len(normalized) - 1)] or [normalized]
        result: Dict[str, float] = {}
        for part in parts:
            result[part] = result.get(part, 0.0) + 1.0
        return result

    a = tokens(left)
    b = tokens(right)
    dot = sum(value * b.get(key, 0.0) for key, value in a.items())
    norm_a = math.sqrt(sum(value * value for value in a.values()))
    norm_b = math.sqrt(sum(value * value for value in b.values()))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


def _stable_hash(token: str) -> int:  # pragma: no cover - reserved for real embedders
    return zlib.crc32(token.encode("utf-8"))


@dataclass
class AblationQuery:
    query_id: str
    conditions: List[Dict[str, Any]]
    relevant_photo_ids: List[int]
    grades: Optional[Dict[int, int]] = None


@dataclass
class AblationResult:
    group: str
    config: str
    status: str = "RUN"
    queries: int = 0
    mean_precision_at_k: Optional[float] = None
    mean_recall_at_k: Optional[float] = None
    mean_ndcg_at_k: Optional[float] = None
    required_condition_conflict_rate: Optional[float] = None
    relation_accuracy: Optional[float] = None
    per_query: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "group": self.group,
            "config": self.config,
            "status": self.status,
            "queries": self.queries,
            "mean_precision_at_k": self.mean_precision_at_k,
            "mean_recall_at_k": self.mean_recall_at_k,
            "mean_ndcg_at_k": self.mean_ndcg_at_k,
            "required_condition_conflict_rate": self.required_condition_conflict_rate,
            "relation_accuracy": self.relation_accuracy,
            "per_query": self.per_query,
        }


class _View:
    """AnalysisView-compatible object backed by an in-memory payload or tags."""

    def __init__(
        self,
        *,
        payload: Optional[Dict[str, Any]] = None,
        caption: str = "",
        scene_tags: Sequence[str] = (),
        object_tags: Sequence[str] = (),
        activity_tags: Sequence[str] = (),
    ) -> None:
        from .evidence import AnalysisView

        self._view = AnalysisView(
            source_kind="photo_understanding_v3" if payload else "legacy_analysis",
            caption=caption,
            scene_tags=tuple(scene_tags),
            object_tags=tuple(object_tags),
            activity_tags=tuple(activity_tags),
            ocr_text="",
            payload=payload,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._view, name)


def _legacy_inputs(label: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "caption": str(label.get("caption") or ""),
        "scene_tags": [str(value) for value in label.get("scenes") or []],
        "object_tags": [str(value) for value in label.get("objects") or []],
        "activity_tags": [str(value) for value in label.get("activities") or []],
    }


def _gold_payload(label: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A payload-shaped projection of detailed labels (used when no prediction exists)."""
    if not label.get("payload"):
        return None
    return dict(label["payload"])


def _three_valued(statuses: Sequence[str]) -> str:
    if not statuses:
        return "unknown"
    if all(status == MATCHED for status in statuses):
        return MATCHED
    if any(status == "contradicted" for status in statuses):
        return "excluded"
    if any(status == MATCHED for status in statuses):
        return "partial_match"
    return "unknown"


def run_index_ablation(
    labels: Sequence[Dict[str, Any]],
    queries: Sequence[AblationQuery],
    *,
    predictions: Optional[Dict[int, Any]] = None,
    similarity: Callable[[str, str], float] = token_similarity,
    thresholds: Optional[EvidenceThresholds] = None,
    bindings: Optional[Dict[int, Dict[str, List[PersonObject]]]] = None,
    k: int = 10,
) -> List[AblationResult]:
    """Rank photos per query for each index input and compare the groups.

    The production builders and evaluators are used unchanged; only the index
    input differs between groups. Group E additionally evaluates relation
    conditions through object↔person ``bindings``.
    """
    thresholds = thresholds or EvidenceThresholds()
    predictions = predictions or {}
    results: List[AblationResult] = []

    def _documents_for(group: str, label: Dict[str, Any]) -> Tuple[Optional[List[SemanticDocument]], _View]:
        photo_id = int(label["photo_id"])
        if group == "C":
            legacy = _legacy_inputs(label)
            return build_documents_from_legacy_analysis(**legacy, ocr_text=None), _View(**legacy)
        prediction = predictions.get(photo_id)
        if prediction is not None:
            payload = prediction.to_storage_payload() if isinstance(prediction, PhotoUnderstandingV3) else dict(prediction)
        else:
            payload = _gold_payload(label)
        if payload is None:
            return None, _View(payload=None, caption=str(label.get("caption") or ""))
        return build_documents_from_payload(payload), _View(payload=payload)

    for group, config in zip(ABLATION_GROUPS, CONFIG_NAMES):
        result = AblationResult(group=group, config=config)
        gold_predicates: Dict[int, Set[str]] = {}
        for label in labels:
            gold_predicates[int(label["photo_id"])] = {
                normalize_concept(str(item.get("predicate") or "")) for item in label.get("relations") or []
            }
        per_photo: Dict[int, Tuple[List[SemanticDocument], _View]] = {}
        usable = 0
        for label in labels:
            documents, view = _documents_for(group, label)
            if documents is None:
                continue
            usable += 1
            per_photo[int(label["photo_id"])] = (documents, view)
        if not usable or not queries:
            result.status = "NOT RUN"
            results.append(result)
            continue

        precisions: List[float] = []
        recalls: List[float] = []
        ndcgs: List[float] = []
        all_evidence: List[Dict[str, Any]] = []
        relation_correct = relation_total = 0
        for query in queries:
            clauses = clauses_from_plan({"conditions": query.conditions})
            scored: List[Tuple[int, float, str]] = []
            for photo_id, (documents, view) in per_photo.items():
                statuses: List[str] = []
                scores: List[float] = []
                evidence_by_condition: Dict[str, Any] = {}
                for clause in clauses.semantic:
                    similarities = {
                        facet: max(
                            (
                                similarity(query_text, document.content)
                                for query_text in clause.query_texts
                                for document in documents
                                if document.facet == facet
                            ),
                            default=0.0,
                        )
                        for facet in document_facets_for(clause.facet)
                    }
                    structured = evaluate_structured(clause, view, thresholds)
                    vector = evaluate_vector(clause, similarities, thresholds)
                    evidence = combine_evidence(
                        photo_id=photo_id, clause=clause, structured=structured, vector=vector, model_version="ablation"
                    )
                    statuses.append(evidence.status)
                    scores.append(evidence.score)
                    evidence_by_condition[clause.condition_id] = evidence.to_dict()
                for clause in clauses.relation:
                    if group == "E" and bindings and photo_id in bindings:
                        evidence = evaluate_relation(
                            clause,
                            photo_id=photo_id,
                            view=view,
                            clauses=clauses,
                            person_objects=bindings[photo_id],
                        )
                    else:
                        evidence = evaluate_relation(
                            clause, photo_id=photo_id, view=None, clauses=clauses, person_objects={}
                        )
                    statuses.append(evidence.status)
                    scores.append(evidence.score if evidence.status != UNKNOWN else 0.0)
                    evidence_by_condition[clause.condition_id] = evidence.to_dict()
                    if group == "E" and evidence.status == MATCHED:
                        # A matched relation counts as correct when the photo is
                        # labelled with a relation of that predicate.
                        relation_total += 1
                        if normalize_concept(clause.predicate) in gold_predicates.get(photo_id, set()):
                            relation_correct += 1
                all_evidence.append(evidence_by_condition)
                group_status = _three_valued(statuses)
                if group_status in ("unknown",):
                    continue  # no positive evidence: not returned
                score = sum(scores) / len(scores) if scores else 0.0
                scored.append((photo_id, score, group_status))
            group_order = {MATCHED: 0, "partial_match": 1}
            ranked = [photo_id for photo_id, _score, _status in sorted(scored, key=lambda item: (group_order.get(item[2], 2), -item[1], item[0]))]
            metrics = ranking_metrics(ranked, query.relevant_photo_ids, grades=query.grades, k=k)
            for name, bucket in (("precision_at_k", precisions), ("recall_at_k", recalls), ("ndcg_at_k", ndcgs)):
                if metrics[name] is not None:
                    bucket.append(float(metrics[name]))
            result.per_query[query.query_id] = {"ranked_photo_ids": ranked[:k], **metrics}

        result.queries = len(queries)
        result.mean_precision_at_k = round(sum(precisions) / len(precisions), 6) if precisions else None
        result.mean_recall_at_k = round(sum(recalls) / len(recalls), 6) if recalls else None
        result.mean_ndcg_at_k = round(sum(ndcgs) / len(ndcgs), 6) if ndcgs else None
        result.required_condition_conflict_rate = required_condition_conflict_rate(all_evidence)
        result.relation_accuracy = _ratio(relation_correct, relation_total)
        results.append(result)
    return results


__all__ = [
    "ABLATION_GROUPS",
    "AblationQuery",
    "AblationResult",
    "CONFIG_NAMES",
    "TARGETS",
    "UnderstandingMetrics",
    "evaluate_understanding",
    "ranking_metrics",
    "required_condition_conflict_rate",
    "run_index_ablation",
    "token_similarity",
]
