"""Retriever contracts shared by the execution engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .....photo_understanding.retrieval import RecallResult, RetrievalHit, SemanticEvidenceService

__all__ = ["RecallResult", "RetrievalStats", "RetrievalHit", "SemanticEvidenceService"]


@dataclass
class RetrievalStats:
    """What retrieval did, for the trace (plan section 7.4 and 13)."""

    candidate_budget: int
    retriever_top_k: int
    scope_applied: bool = False
    scope_size: Optional[int] = None
    scope_overflow: bool = False
    scope_approximate: bool = False
    strict_scope_condition_ids: List[str] = field(default_factory=list)
    not_pushed: Dict[str, str] = field(default_factory=dict)
    metadata_candidates: int = 0
    people_candidates: int = 0
    lexical_candidates: int = 0
    semantic_candidates_by_condition: Dict[str, int] = field(default_factory=dict)
    semantic_hits: int = 0
    legacy_fallback_hits: int = 0
    embedded_texts: int = 0
    query_texts_truncated: int = 0
    retrieved_count: int = 0
    merged_candidates: int = 0
    rescored_candidates: int = 0
    budget_exhausted: bool = False
    retrieval_truncated: bool = False
    exact_evaluation: bool = False
    relaxed_candidates: int = 0
    relaxed_scopes: Dict[str, int] = field(default_factory=dict)
    deadline_exceeded: bool = False
    embedding_model: Optional[str] = None
    embedding_version: Optional[str] = None
    #: R11: a fact-only answer read one page at a time. ``exact_total`` is the
    #: SQL count of the whole answer; the candidates are that page only.
    exact_total: Optional[int] = None
    page_offset: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)
