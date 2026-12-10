"""Text reranking of relation conditions with the configured language model.

The model only sees the text already stored for a photo (caption, tags, OCR)
and the relations the query asks about. It is asked whether that text
*supports* a relation; it is never asked who a person is (names in the prompt
are references to faces already assigned by the face pipeline) and it can
never refute a relation from text alone.

Because this is a text judgement about a visual relation, a supported verdict
raises an ``unknown`` relation to ``uncertain`` only. Raising it to ``matched``
is possible but off by default: it must first be validated on a real annotated
set (see the status document).
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Any, Callable, Dict, List, Mapping, Optional

from .....photo_understanding.evidence import EvidenceSource, UNKNOWN
from ..contracts import EntityCondition, QueryPlanV3, RelationCondition, SemanticCondition
from ..evidence import PartialMatchPolicy, PhotoEvaluation, evaluate_photo
from ..evidence.facts import normalize_text
from ..grounding.contracts import GroundedQueryPlan
from ..planner import extract_json_object
from .base import RERANKER_NONE, RerankOutcome, Reranker

PROMPT_VERSION = "v3_rerank_text_v1"
MAX_TEXT_LENGTH = 800
SUPPORTED = "supported"
INSUFFICIENT = "insufficient"

SYSTEM_PROMPT = """You verify relations for a photo search engine.
You get the relations a search query asks about and the text that is stored about one photo (caption, tags, OCR).
Decide, for each relation separately, whether the stored text alone supports it.
Person references are labels for faces that were already identified in this photo by a separate system. Never guess or discuss who a person might be.
A relation that mentions taking part, wearing, holding, riding, chasing or similar needs the text to say it about the named participants; things merely being in the same photo is not enough.
Answer with JSON only:
{"verdicts": [{"condition_id": "<id>", "status": "supported" | "insufficient", "confidence": 0.0, "evidence_description": "<short quote or reason>"}]}
Use a confidence between 0 and 1. When the text does not settle the relation, answer "insufficient"."""


def relation_targets(plan: QueryPlanV3) -> List[RelationCondition]:
    """Relation conditions the verifier may look at, in plan order."""
    return [condition for condition in plan.conditions if isinstance(condition, RelationCondition)]


def relation_line(plan: QueryPlanV3, relation: RelationCondition) -> str:
    conditions = plan.condition_by_id()
    parts: List[str] = []
    for role, values in sorted(relation.arguments.items()):
        ids = values if isinstance(values, (list, tuple)) else [values]
        rendered: List[str] = []
        for condition_id in ids:
            condition = conditions.get(str(condition_id))
            if isinstance(condition, EntityCondition):
                rendered.append(f"{condition.reference} ({condition.entity_type})")
            elif isinstance(condition, SemanticCondition):
                rendered.append(condition.concept)
        if rendered:
            parts.append(f"{role}: {', '.join(rendered)}")
    described = relation.description or relation.predicate
    return f"- {relation.id}: {described}" + (f" [{'; '.join(parts)}]" if parts else "")


class LLMTextVerifier(Reranker):
    """Asks the configured model whether stored text supports each relation."""

    name = "llm_text_verifier"

    def __init__(
        self,
        *,
        transport: Callable[..., Any],
        planner_settings: Mapping[str, Any],
        allow_relation_match: bool = False,
        min_confidence: float = 0.6,
        match_confidence: float = 0.8,
        max_tokens: int = 256,
        timeout_seconds: float = 8.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        self._settings = dict(planner_settings or {})
        self._allow_match = bool(allow_relation_match)
        self._min_confidence = float(min_confidence)
        self._match_confidence = float(match_confidence)
        self._max_tokens = int(max_tokens)
        self._timeout = float(timeout_seconds)
        self._clock = clock

    def refine(
        self,
        *,
        plan: QueryPlanV3,
        grounded: GroundedQueryPlan,
        evaluations: List[PhotoEvaluation],
        policy: PartialMatchPolicy,
        texts_by_photo: Mapping[int, str],
        deadline: Optional[float] = None,
    ) -> RerankOutcome:
        relations = relation_targets(plan)
        info: Dict[str, Any] = {
            "mode": self.name,
            "prompt_version": PROMPT_VERSION,
            "model": str(self._settings.get("model_name") or ""),
            "candidates": 0,
            "calls": 0,
            "upgraded": 0,
            "errors": 0,
            "latency_ms": 0,
        }
        if not relations or not evaluations:
            return RerankOutcome(list(evaluations), info)
        started = self._clock()
        targets = [
            evaluation
            for evaluation in evaluations
            if any(evaluation.evidence.get(relation.id) is None or evaluation.evidence[relation.id].status == UNKNOWN for relation in relations)
            and normalize_text(texts_by_photo.get(evaluation.photo_id, ""))
        ]
        info["candidates"] = len(targets)
        refined: Dict[int, PhotoEvaluation] = {}
        for evaluation in targets:
            if deadline is not None and self._clock() >= deadline:
                # The photos that were not verified keep their unknown evidence.
                info["stopped"] = "deadline"
                break
            verdicts = self._ask(plan, relations, texts_by_photo.get(evaluation.photo_id, ""), info, deadline)
            if verdicts is None:
                continue
            evidence = dict(evaluation.evidence)
            for relation in relations:
                verdict = verdicts.get(relation.id)
                current = evidence.get(relation.id)
                if verdict is None or current is None or current.status != UNKNOWN:
                    continue  # only an unknown relation can be refined
                confidence = _confidence(verdict.get("confidence"))
                description = str(verdict.get("evidence_description") or "")[:200]
                if str(verdict.get("status") or "").strip().lower() != SUPPORTED or confidence < self._min_confidence:
                    evidence[relation.id] = replace(
                        current,
                        reason=f"{current.reason}; text verifier: insufficient ({description})".strip("; "),
                    )
                    continue
                as_match = self._allow_match and confidence >= self._match_confidence
                evidence[relation.id] = replace(
                    current,
                    status="matched" if as_match else "uncertain",
                    score=0.8 if as_match else 0.5,
                    sources=current.sources
                    + [
                        EvidenceSource(
                            type="llm_text_verifier",
                            value=description,
                            detail={"model": info["model"], "confidence": confidence, "prompt_version": PROMPT_VERSION},
                        )
                    ],
                    reason="stored text supports the relation" + ("" if as_match else " (text judgement only, not visually verified)"),
                )
                info["upgraded"] += 1
            refined[evaluation.photo_id] = evaluate_photo(evaluation.photo_id, plan, evidence, policy)
        info["latency_ms"] = int(round((self._clock() - started) * 1000))
        return RerankOutcome([refined.get(item.photo_id, item) for item in evaluations], info)

    # ── Internals ───────────────────────────────────────────────────────────

    def _ask(
        self,
        plan: QueryPlanV3,
        relations: List[RelationCondition],
        text: str,
        info: Dict[str, Any],
        deadline: Optional[float] = None,
    ) -> Optional[Dict[str, Dict[str, Any]]]:
        digest = str(text or "").strip()[:MAX_TEXT_LENGTH]
        user_prompt = (
            "Relations to verify:\n"
            + "\n".join(relation_line(plan, relation) for relation in relations)
            + "\n\nStored text about the photo:\n"
            + digest
        )
        info["calls"] += 1
        timeout = self._timeout
        if deadline is not None:
            # Never ask for more time than the search has left.
            timeout = max(0.5, min(timeout, deadline - self._clock()))
        try:
            result = self._transport(
                endpoint_url=str(self._settings.get("endpoint_url") or ""),
                api_key=str(self._settings.get("api_key") or ""),
                model_name=str(self._settings.get("model_name") or ""),
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                temperature=0.0,
                top_p=0.8,
                max_tokens=self._max_tokens,
                timeout_seconds=timeout,
                json_schema=None,
            )
        except Exception:  # noqa: BLE001 - an unavailable verifier leaves the evidence unknown
            info["errors"] += 1
            return None
        payload = extract_json_object(getattr(result, "text", "") or "")
        verdicts = (payload or {}).get("verdicts")
        if not isinstance(verdicts, list):
            info["errors"] += 1
            return None
        parsed: Dict[str, Dict[str, Any]] = {}
        for item in verdicts:
            if isinstance(item, dict) and item.get("condition_id"):
                parsed[str(item["condition_id"])] = item
        return parsed


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, number))


class VisionVerifier(Reranker):
    """Second look at the actual image. Not implemented: declared, never faked."""

    name = "vision_verifier"
    available = False

    def refine(
        self,
        *,
        plan: QueryPlanV3,
        grounded: GroundedQueryPlan,
        evaluations: List[PhotoEvaluation],
        policy: PartialMatchPolicy,
        texts_by_photo: Mapping[int, str],
        deadline: Optional[float] = None,
    ) -> RerankOutcome:
        return RerankOutcome(list(evaluations), {"mode": self.name, "status": "not_implemented", "candidates": 0, "upgraded": 0})


__all__ = ["PROMPT_VERSION", "LLMTextVerifier", "RERANKER_NONE", "VisionVerifier", "relation_line", "relation_targets"]
