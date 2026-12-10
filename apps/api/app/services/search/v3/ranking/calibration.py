"""Score calibration: turn evidence of different kinds into comparable strength.

Raw cosine similarities of different embedding models are not comparable, and
a structured tag match is not the same thing as a vector similarity. Every
piece of evidence is therefore mapped to a *strength* in [0, 1] and a
*reliability* in [0, 1] before it takes part in ranking.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Tuple

from .....photo_understanding.evidence import CONTRADICTED, MATCHED, UNCERTAIN, UNKNOWN, ConditionEvidence

VECTOR_SOURCE = "text_embedding"
LEGACY_SOURCE = "legacy_composite_embedding"

#: How much a source can be trusted when it says a condition holds.
FACT_RELIABILITY = 1.0
STRUCTURED_RELIABILITY = 0.95
FACET_VECTOR_RELIABILITY = 0.8
FALLBACK_FACET_RELIABILITY = 0.6
LEGACY_VECTOR_RELIABILITY = 0.45
#: Strength of a structured hit that is only "uncertain" (score 0.5 by contract).
STRUCTURED_UNCERTAIN_STRENGTH = 0.4
#: Strength range a vector similarity maps onto.
VECTOR_UNCERTAIN_STRENGTH = 0.2
VECTOR_MATCH_STRENGTH = 0.5

_FACT_SOURCE_TYPES = frozenset({"face_assignment", "file_name", "face_detections", "analysis.people"})


@dataclass(frozen=True)
class CalibratedEvidence:
    strength: float
    reliability: float


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _is_fact(source_type: str) -> bool:
    return source_type in _FACT_SOURCE_TYPES or source_type.startswith("photo.")


class Calibration:
    """Maps one evidence record to (strength, reliability)."""

    def __init__(self, *, match_floor: float, uncertain_floor: float, unknown_prior: float) -> None:
        low, high = sorted((float(match_floor), float(uncertain_floor)))
        self.match_floor = high
        self.uncertain_floor = low
        self.unknown_prior = _clamp01(unknown_prior)

    def calibrate(self, evidence: ConditionEvidence) -> CalibratedEvidence:
        status = str(evidence.status or UNKNOWN)
        if status == UNKNOWN or not status:
            return CalibratedEvidence(self.unknown_prior, 0.0)
        if status == CONTRADICTED:
            return CalibratedEvidence(0.0, self._reliability(evidence))
        structured = [source for source in evidence.sources if source.type not in {VECTOR_SOURCE, LEGACY_SOURCE}]
        vectors = [source for source in evidence.sources if source.type == VECTOR_SOURCE]
        legacy = [source for source in evidence.sources if source.type == LEGACY_SOURCE]
        reliability = self._reliability(evidence)
        if status == UNCERTAIN and not vectors and not legacy:
            return CalibratedEvidence(STRUCTURED_UNCERTAIN_STRENGTH, reliability)
        if structured and status == MATCHED:
            return CalibratedEvidence(_clamp01(evidence.score), reliability)
        source = (vectors or legacy or [None])[0]
        raw = float(source.raw_score) if source is not None and source.raw_score is not None else float(evidence.score)
        strength = self._vector_strength(raw)
        if not structured and legacy and not vectors:
            strength *= LEGACY_VECTOR_RELIABILITY
        return CalibratedEvidence(_clamp01(strength), reliability)

    def _vector_strength(self, similarity: float) -> float:
        if similarity >= self.match_floor:
            span = max(1e-6, 1.0 - self.match_floor)
            return VECTOR_MATCH_STRENGTH + (1.0 - VECTOR_MATCH_STRENGTH) * min(1.0, (similarity - self.match_floor) / span)
        span = max(1e-6, self.match_floor - self.uncertain_floor)
        return VECTOR_UNCERTAIN_STRENGTH + (VECTOR_MATCH_STRENGTH - VECTOR_UNCERTAIN_STRENGTH) * max(
            0.0, min(1.0, (similarity - self.uncertain_floor) / span)
        )

    def _reliability(self, evidence: ConditionEvidence) -> float:
        if not evidence.sources:
            return 0.0 if str(evidence.status or UNKNOWN) != CONTRADICTED else STRUCTURED_RELIABILITY
        best = 0.0
        for source in evidence.sources:
            if _is_fact(source.type):
                value = FACT_RELIABILITY
            elif source.type == VECTOR_SOURCE:
                limited = bool((source.detail or {}).get("limitation"))
                value = FALLBACK_FACET_RELIABILITY if limited else FACET_VECTOR_RELIABILITY
            elif source.type == LEGACY_SOURCE:
                value = LEGACY_VECTOR_RELIABILITY
            else:
                value = STRUCTURED_RELIABILITY
            best = max(best, value)
        return best

    def leaf(self, evidence: Any) -> Tuple[Any, float, float]:
        """``(state, strength, reliability)`` of one condition for ranking."""
        state = str(getattr(evidence, "status", None) or UNKNOWN)
        calibrated = self.calibrate(evidence) if evidence is not None else CalibratedEvidence(self.unknown_prior, 0.0)
        if state == MATCHED:
            return "true", calibrated.strength, calibrated.reliability
        if state == CONTRADICTED:
            return "false", 0.0, calibrated.reliability
        return "unknown", calibrated.strength, calibrated.reliability


__all__ = [
    "CalibratedEvidence",
    "Calibration",
    "LEGACY_SOURCE",
    "VECTOR_SOURCE",
]
