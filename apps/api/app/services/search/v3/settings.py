"""V3 search settings: budgets, thresholds, ranking weights, reranker.

Structure only — no vocabulary. Every value has a safe default and a legal
range; a value outside its range is clamped and reported, never rejected and
never applied unbounded. The settings live in
``project_search_settings.search_quality_settings['search_v3']`` and are
versioned by the ``search_engine_version`` key next to them.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

SEARCH_ENGINE_VERSION_KEY = "search_engine_version"
SEARCH_V3_SETTINGS_KEY = "search_v3"
SEARCH_ENGINE_VERSIONS: Tuple[str, ...] = ("v2", "v3")
DEFAULT_SEARCH_ENGINE_VERSION = "v2"

RERANKER_MODES: Tuple[str, ...] = ("none", "llm_text_verifier")


@dataclass(frozen=True)
class RankingWeights:
    """Generic ranking factors. No factor is tied to a domain or a facet."""

    required_strength: float = 0.70
    weakest_semantic: float = 0.15
    evidence_reliability: float = 0.05
    preference: float = 0.10


@dataclass(frozen=True)
class V3SearchSettings:
    candidate_budget: int = 2000
    retriever_top_k: int = 50
    scope_limit: int = 5000
    retrieval_concurrency: int = 4
    #: Budget for one whole search, counted from its start; the planner lives in it.
    execution_timeout_seconds: float = 15.0
    #: Execution always gets at least this long, even when the planner used up
    #: the whole budget or timed out. Without it a timed-out planner would
    #: leave no time at all for the degraded retrieval and no photo is found.
    execution_min_seconds: float = 5.0
    match_similarity: float = 0.62
    uncertain_similarity: float = 0.42
    partial_min_positive_leaves: int = 1
    partial_min_leaf_coverage: float = 0.0
    unknown_prior: float = 0.2
    reranker_mode: str = "none"
    #: Experimental: let a confident text judgement count as a matched relation.
    #: Off until it has been validated on a real annotated set.
    reranker_allow_relation_match: bool = False
    reranker_top_k: int = 10
    reranker_max_concurrency: int = 1
    result_cache_ttl_seconds: int = 600
    embedding_cache_ttl_seconds: int = 3600
    weights: RankingWeights = field(default_factory=RankingWeights)

    def to_dict(self) -> Dict[str, Any]:
        data = dataclasses.asdict(self)
        data["weights"] = dataclasses.asdict(self.weights)
        return data

    def fingerprint(self) -> str:
        """Stable identity of every setting that can change a result."""
        weights = ",".join(f"{name}={value}" for name, value in dataclasses.asdict(self.weights).items())
        keys = (
            "candidate_budget",
            "retriever_top_k",
            "scope_limit",
            "match_similarity",
            "uncertain_similarity",
            "partial_min_positive_leaves",
            "partial_min_leaf_coverage",
            "unknown_prior",
            "reranker_mode",
            "reranker_top_k",
            "reranker_allow_relation_match",
        )
        return ";".join(f"{key}={getattr(self, key)}" for key in keys) + f";weights={weights}"


#: field → (minimum, maximum). Integer fields are rounded before clamping.
_LIMITS: Dict[str, Tuple[float, float]] = {
    "candidate_budget": (100, 20000),
    "retriever_top_k": (5, 500),
    "scope_limit": (100, 50000),
    "retrieval_concurrency": (1, 16),
    "execution_timeout_seconds": (1.0, 120.0),
    "execution_min_seconds": (1.0, 30.0),
    "match_similarity": (-1.0, 1.0),
    "uncertain_similarity": (-1.0, 1.0),
    "partial_min_positive_leaves": (1, 64),
    "partial_min_leaf_coverage": (0.0, 1.0),
    "unknown_prior": (0.0, 1.0),
    "reranker_top_k": (0, 200),
    "reranker_max_concurrency": (1, 8),
    "result_cache_ttl_seconds": (0, 86400),
    "embedding_cache_ttl_seconds": (0, 86400),
}
_INT_FIELDS = frozenset(
    name
    for name in _LIMITS
    if name not in {"execution_timeout_seconds", "execution_min_seconds", "match_similarity", "uncertain_similarity", "partial_min_leaf_coverage", "unknown_prior"}
)
_WEIGHT_LIMITS: Dict[str, Tuple[float, float]] = {
    "required_strength": (0.0, 1.0),
    "weakest_semantic": (0.0, 1.0),
    "evidence_reliability": (0.0, 1.0),
    "preference": (0.0, 1.0),
}


def _clamp(name: str, raw: Any, notes: List[str]) -> Optional[float]:
    low, high = _LIMITS[name]
    try:
        value = float(raw)
    except (TypeError, ValueError):
        notes.append(f"{name}: not a number, default kept")
        return None
    if name in _INT_FIELDS:
        value = float(round(value))
    if value < low or value > high:
        value = min(high, max(low, value))
        notes.append(f"{name}: clamped to {value:g}")
    return value


def settings_from_mapping(mapping: Optional[Mapping[str, Any]]) -> Tuple[V3SearchSettings, List[str]]:
    """Build settings from stored JSON. Unknown keys are ignored and reported."""
    notes: List[str] = []
    raw: Dict[str, Any] = dict(mapping or {})
    values: Dict[str, Any] = {}
    for name in _LIMITS:
        if name in raw:
            clamped = _clamp(name, raw[name], notes)
            if clamped is not None:
                values[name] = int(clamped) if name in _INT_FIELDS else clamped
    unknown = sorted(set(raw) - set(_LIMITS) - {"weights", "reranker_mode", "reranker_allow_relation_match"})
    if unknown:
        notes.append("ignored unknown keys: " + ", ".join(unknown))
    weights_raw = raw.get("weights")
    weight_values: Dict[str, float] = {}
    if isinstance(weights_raw, Mapping):
        for name, limits in _WEIGHT_LIMITS.items():
            if name in weights_raw:
                try:
                    weight = float(weights_raw[name])
                except (TypeError, ValueError):
                    notes.append(f"weights.{name}: not a number, default kept")
                    continue
                weight_values[name] = min(limits[1], max(limits[0], weight))
    mode = str(raw.get("reranker_mode") or "none").strip().lower()
    if mode not in RERANKER_MODES:
        notes.append(f"reranker_mode: {mode!r} is not available, using 'none'")
        mode = "none"
    allow_match = bool(raw.get("reranker_allow_relation_match", False))
    settings = V3SearchSettings(
        weights=RankingWeights(**weight_values) if weight_values else RankingWeights(),
        **{**{name: getattr(V3SearchSettings(), name) for name in _LIMITS}, **values, "reranker_mode": mode},
    )
    settings = dataclasses.replace(settings, reranker_allow_relation_match=allow_match)
    if settings.uncertain_similarity >= settings.match_similarity:
        notes.append("uncertain_similarity must be below match_similarity, defaults kept")
        settings = dataclasses.replace(settings, uncertain_similarity=0.42, match_similarity=0.62)
    if settings.execution_min_seconds >= settings.execution_timeout_seconds:
        kept = round(settings.execution_timeout_seconds / 2, 1)
        notes.append(f"execution_min_seconds must be below execution_timeout_seconds, using {kept:g}")
        settings = dataclasses.replace(settings, execution_min_seconds=kept)
    return settings, notes


def resolve_search_engine_version(
    quality_settings: Optional[Mapping[str, Any]],
    override: Optional[str] = None,
) -> str:
    """Which engine answers a search: the request override, else the stored setting."""
    if override:
        return override if override in SEARCH_ENGINE_VERSIONS else DEFAULT_SEARCH_ENGINE_VERSION
    stored = str((quality_settings or {}).get(SEARCH_ENGINE_VERSION_KEY) or "").strip().lower()
    return stored if stored in SEARCH_ENGINE_VERSIONS else DEFAULT_SEARCH_ENGINE_VERSION


def validate_search_quality_settings(quality: Optional[Mapping[str, Any]]) -> None:
    """Reject values at write time that no clamping could make meaningful.

    Numeric V3 settings are clamped when they are read (and reported); only
    the engine version and the reranker mode have to be exact.
    """
    if not isinstance(quality, Mapping):
        return
    version = quality.get(SEARCH_ENGINE_VERSION_KEY)
    if version is not None and str(version).strip().lower() not in SEARCH_ENGINE_VERSIONS:
        raise ValueError(
            f"{SEARCH_ENGINE_VERSION_KEY} must be one of {list(SEARCH_ENGINE_VERSIONS)}, got {version!r}"
        )
    stored = quality.get(SEARCH_V3_SETTINGS_KEY)
    if stored is not None and not isinstance(stored, Mapping):
        raise ValueError(f"{SEARCH_V3_SETTINGS_KEY} must be an object")
    mode = (stored or {}).get("reranker_mode") if isinstance(stored, Mapping) else None
    if mode is not None and str(mode).strip().lower() not in RERANKER_MODES:
        raise ValueError(f"{SEARCH_V3_SETTINGS_KEY}.reranker_mode must be one of {list(RERANKER_MODES)}, got {mode!r}")
