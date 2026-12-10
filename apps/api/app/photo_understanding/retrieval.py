"""Facet retrieval and per-condition evidence against the semantic index.

``SemanticEvidenceService`` is the photo-side entry point Search Engine V3
calls into:

* :meth:`SemanticEvidenceService.recall` — per-condition recall. Every
  semantic condition is retrieved on its own query vectors against its own
  facet documents (most specific first, general facet as fallback). Conditions
  are never merged into one vector query and their top-k results are never
  intersected; the caller gets the union of candidates plus one hit list per
  condition.
* :meth:`SemanticEvidenceService.evaluate` — exact per-condition evidence for
  a candidate set (structured evidence + exact vector similarity), including
  role-based relation evidence.

Only ``ready`` vectors of the project's current embedding identity whose
analysis is not stale are ever read.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import Float, Integer, and_, bindparam, cast, func, literal, select, text, union_all
from sqlalchemy.orm import Session
from sqlalchemy.types import UserDefinedType

from ..models.ai import PhotoAIAnalysis
from ..models.semantic_index import PhotoSemanticEmbedding
from ..services.embedding_client import embed_texts
from ..services.semantic_index_service import EmbeddingIdentity, build_embedding_identity
from .constants import ANALYSIS_STATUS_READY, EMBEDDING_STATUS_READY
from .evidence import (
    _MAX_QUERIES_PER_CONDITION,
    _MAX_TOTAL_QUERY_TEXTS,
    DEFAULT_LEGACY_COMPOSITE_FIELD,
    LEGACY_COMPOSITE_FIELDS,
    AnalysisView,
    ConditionEvidence,
    EvidenceThresholds,
    PlanClauses,
    combine_evidence,
    document_facets_for,
    evaluate_relation,
    evaluate_structured,
    evaluate_text,
    evaluate_vector,
    unknown_evidence,
)
from .grounding import PersonObject, resolve_person_objects

logger = logging.getLogger(__name__)

#: ``(field, query_vector, limit, allowed_photo_ids) -> {photo_id: similarity}``
#: over the legacy composite ``photo_embeddings`` vectors. ``allowed_photo_ids``
#: (``None`` = whole project) keeps the evidence fallback on the candidate set.
#: Injected so the fallback can be disabled per call and replaced in tests.
LegacyVectorLookup = Callable[[str, List[float], int, Optional[Sequence[int]]], Dict[int, float]]

#: Over-fetch factor: the facet predicate is applied together with the ANN
#: ordering, so more neighbours than requested are fetched and then trimmed.
ANN_OVERFETCH_FACTOR = 4
ANN_OVERFETCH_CAP = 1000


class VectorSpaceMismatchError(RuntimeError):
    """A query vector does not belong to the index's vector space."""


@dataclass
class RetrievalHit:
    """One retrieval result for exactly one condition (Retriever contract)."""

    photo_id: int
    condition_id: str
    source: str
    raw_score: Optional[float] = None
    rank: Optional[int] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "photo_id": int(self.photo_id),
            "condition_id": self.condition_id,
            "source": self.source,
            "raw_score": None if self.raw_score is None else round(float(self.raw_score), 6),
            "rank": self.rank,
            "evidence": dict(self.evidence),
        }


@dataclass
class RecallResult:
    hits: List[RetrievalHit] = field(default_factory=list)
    candidate_ids: List[int] = field(default_factory=list)
    embedded_texts: int = 0
    stats: Dict[str, Any] = field(default_factory=dict)

    def hits_for(self, condition_id: str) -> List[RetrievalHit]:
        return [hit for hit in self.hits if hit.condition_id == condition_id]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hits": [hit.to_dict() for hit in self.hits],
            "candidate_ids": list(self.candidate_ids),
            "embedded_texts": self.embedded_texts,
            "stats": dict(self.stats),
        }


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    # pgvector returns numpy arrays; never test their truthiness directly.
    if left is None or right is None:
        return 0.0
    left_values = [float(value) for value in left]
    right_values = [float(value) for value in right]
    if not left_values or len(left_values) != len(right_values):
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left_values, right_values):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return 0.0
    return dot / math.sqrt(left_norm * right_norm)


def _vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(value):.8f}" for value in vector) + "]"


class _PgVector(UserDefinedType):
    """pgvector's ``vector`` type: only used for the query-side cast."""

    def get_col_spec(self, **kwargs) -> str:
        return "VECTOR"


PG_VECTOR = _PgVector()


def _ranked_ann_query(query, *, vector: Sequence[float], distance, fetch: int):
    """pgvector cosine ranking (PostgreSQL only).

    The ``similarity`` alias lives inside the SQL text: a ``TextClause`` has no
    ``label()`` in SQLAlchemy 2 (it raised ``NotImplementedError`` on the first
    real PostgreSQL call). Same shape as ``search/vector_recall.py``.
    """
    return query.params(query_vector=_vector_literal(vector)).order_by(distance).limit(fetch)


def _ready_filter(query, identity: EmbeddingIdentity):
    return query.filter(
        PhotoSemanticEmbedding.status == EMBEDDING_STATUS_READY,
        PhotoSemanticEmbedding.embedding.isnot(None),
        PhotoSemanticEmbedding.embedding_model == identity.model,
        PhotoSemanticEmbedding.embedding_version == identity.version,
        PhotoSemanticEmbedding.embedding_dimension == identity.dimension,
    )


def _join_ready_analysis(query, *, project_id: int, photo_id_column):
    """Keep only rows whose analysis is ``ready`` (stale analyses are retired)."""
    return query.join(
        PhotoAIAnalysis,
        and_(
            PhotoAIAnalysis.project_id == int(project_id),
            PhotoAIAnalysis.photo_id == photo_id_column,
            PhotoAIAnalysis.analysis_status == ANALYSIS_STATUS_READY,
        ),
    )


def _relaxed_hnsw_scan(db: Session) -> None:
    """Let a filtered HNSW scan continue past its first candidates (pgvector >= 0.8).

    The per-facet indexes are shared by every project of the database, so part
    of the candidates fetched for one project are discarded by its filters. With
    the default (``hnsw.iterative_scan = off``) the scan stops after
    ``hnsw.ef_search`` candidates and the statement can return fewer rows than
    asked for. ``relaxed_order`` keeps scanning until the LIMIT is met (bounded
    by ``hnsw.max_scan_tuples``); the caller sorts the rows itself. The setting
    is transaction-scoped and a no-op placeholder on pgvector < 0.8.
    """
    db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))


def search_semantic_facets(
    db: Session,
    *,
    project_id: int,
    facets: Sequence[str],
    identity: EmbeddingIdentity,
    query_vector: Sequence[float],
    limit: int,
    allowed_photo_ids: Optional[Sequence[int]] = None,
) -> List[Tuple[int, str, float]]:
    """Nearest ``ready`` vectors of *facets* → ``[(photo_id, facet, similarity)]``.

    PostgreSQL uses the pgvector cosine distance operator (ANN-capable through
    the per-facet partial HNSW indexes); other dialects compute the exact
    cosine similarity in Python so the behaviour is testable without a server.
    Photos whose analysis is stale are excluded.
    """
    vector = [float(value) for value in query_vector]
    if len(vector) != identity.dimension:
        raise VectorSpaceMismatchError(
            f"query vector has {len(vector)} dimensions, index expects {identity.dimension}"
        )
    if not facets or limit <= 0:
        return []
    fetch = max(int(limit), min(int(limit) * ANN_OVERFETCH_FACTOR, ANN_OVERFETCH_CAP))

    def _scope(query, *, join_analysis: bool = True):
        query = query.filter(PhotoSemanticEmbedding.project_id == int(project_id))
        if join_analysis:
            query = _join_ready_analysis(
                query, project_id=project_id, photo_id_column=PhotoSemanticEmbedding.photo_id
            )
        query = _ready_filter(query, identity).filter(PhotoSemanticEmbedding.facet.in_(list(facets)))
        if allowed_photo_ids is not None:
            query = query.filter(PhotoSemanticEmbedding.photo_id.in_([int(value) for value in allowed_photo_ids]))
        return query

    if db.get_bind().dialect.name == "postgresql":
        # ``text()`` cannot carry a column label, so the similarity is built as
        # an expression: ``1 - (embedding <=> CAST(:query_vector AS vector))``.
        distance = PhotoSemanticEmbedding.embedding.op("<=>", return_type=Float)(
            cast(bindparam("query_vector"), PG_VECTOR)
        )
        similarity = (literal(1.0, Float) - distance).label("similarity")
        # Rank inside a bounded subquery and apply the analysis filter to those
        # candidates afterwards. A subquery with LIMIT is planned on its own, so
        # the ranking comes from the per-facet HNSW index. With the analysis
        # join inside the ranking statement the planner underestimated that
        # join (56 rows estimated for 18k real ones on the production database)
        # and fell back to an exact scan of every vector of the facet: 0.6-2.5 s
        # at 18k vectors, growing linearly.
        _relaxed_hnsw_scan(db)
        ranked = _ranked_ann_query(
            _scope(
                db.query(PhotoSemanticEmbedding.photo_id, PhotoSemanticEmbedding.facet, similarity),
                join_analysis=False,
            ),
            vector=vector,
            distance=distance,
            fetch=fetch,
        ).subquery("ranked_facets")
        rows = (
            _join_ready_analysis(
                db.query(ranked.c.photo_id, ranked.c.facet, ranked.c.similarity),
                project_id=project_id,
                photo_id_column=ranked.c.photo_id,
            )
            .all()
        )
        return sorted(
            ((int(photo_id), str(facet), float(score)) for photo_id, facet, score in rows),
            key=lambda item: -item[2],
        )[: int(limit)]

    rows = _scope(
        db.query(
            PhotoSemanticEmbedding.photo_id,
            PhotoSemanticEmbedding.facet,
            PhotoSemanticEmbedding.embedding,
        )
    ).all()
    scored = sorted(
        (
            (int(photo_id), str(facet), cosine_similarity(vector, embedding if embedding is not None else []))
            for photo_id, facet, embedding in rows
        ),
        key=lambda item: -item[2],
    )
    return scored[: int(limit)]


def search_semantic_facets_batch(
    db: Session,
    *,
    project_id: int,
    queries: Sequence[Tuple[str, Sequence[float]]],
    identity: EmbeddingIdentity,
    limit: int,
    allowed_photo_ids: Optional[Sequence[int]] = None,
) -> List[Tuple[int, str, int, float]]:
    """Several ``(facet, query_vector)`` rankings → ``[(photo_id, facet, query_index, similarity)]``.

    Each pair is ranked on its own exactly like :func:`search_semantic_facets`
    (one facet, one distance, its own ``ORDER BY … LIMIT``, so the per-facet
    HNSW index still serves it). On PostgreSQL the rankings travel as one
    ``UNION ALL`` statement with one analysis join, instead of one round trip
    per pair; the index work itself is unchanged. Rows come back grouped by
    ``query_index`` in input order, best first, at most *limit* per pair.
    """
    if not queries or limit <= 0:
        return []
    vectors = []
    for _facet, query_vector in queries:
        vector = [float(value) for value in query_vector]
        if len(vector) != identity.dimension:
            raise VectorSpaceMismatchError(
                f"query vector has {len(vector)} dimensions, index expects {identity.dimension}"
            )
        vectors.append(vector)

    if db.get_bind().dialect.name != "postgresql":
        return [
            (photo_id, facet, index, similarity)
            for index, ((query_facet, _v), vector) in enumerate(zip(queries, vectors))
            for photo_id, facet, similarity in search_semantic_facets(
                db,
                project_id=project_id,
                facets=(query_facet,),
                identity=identity,
                query_vector=vector,
                limit=limit,
                allowed_photo_ids=allowed_photo_ids,
            )
        ]

    fetch = max(int(limit), min(int(limit) * ANN_OVERFETCH_FACTOR, ANN_OVERFETCH_CAP))
    branches = []
    for index, ((facet, _v), vector) in enumerate(zip(queries, vectors)):
        distance = PhotoSemanticEmbedding.embedding.op("<=>", return_type=Float)(
            cast(bindparam(f"query_vector_{index}", value=_vector_literal(vector)), PG_VECTOR)
        )
        query = db.query(
            PhotoSemanticEmbedding.photo_id,
            PhotoSemanticEmbedding.facet,
            literal(index, Integer).label("query_index"),
            (literal(1.0, Float) - distance).label("similarity"),
        ).filter(PhotoSemanticEmbedding.project_id == int(project_id))
        query = _ready_filter(query, identity).filter(PhotoSemanticEmbedding.facet.in_([facet]))
        if allowed_photo_ids is not None:
            query = query.filter(PhotoSemanticEmbedding.photo_id.in_([int(value) for value in allowed_photo_ids]))
        ranked = query.order_by(distance).limit(fetch).subquery(f"ranked_{index}")
        branches.append(select(ranked.c.photo_id, ranked.c.facet, ranked.c.query_index, ranked.c.similarity))
    # Same reason as search_semantic_facets: bounded rankings first, analysis join after.
    _relaxed_hnsw_scan(db)
    combined = union_all(*branches).subquery("ranked_facets")
    rows = _join_ready_analysis(
        db.query(combined.c.photo_id, combined.c.facet, combined.c.query_index, combined.c.similarity),
        project_id=project_id,
        photo_id_column=combined.c.photo_id,
    ).all()
    grouped: Dict[int, List[Tuple[int, str, float]]] = {}
    for photo_id, facet, index, similarity in rows:
        grouped.setdefault(int(index), []).append((int(photo_id), str(facet), float(similarity)))
    result: List[Tuple[int, str, int, float]] = []
    for index in sorted(grouped):
        for photo_id, facet, similarity in sorted(grouped[index], key=lambda item: -item[2])[: int(limit)]:
            result.append((photo_id, facet, index, similarity))
    return result


def legacy_composite_scores(
    db: Session,
    *,
    project_id: int,
    field: str,
    identity: EmbeddingIdentity,
    query_vector: Sequence[float],
    limit: int,
    allowed_photo_ids: Optional[Sequence[int]] = None,
) -> Dict[int, float]:
    """Similarity over the legacy composite ``photo_embeddings`` vectors.

    This is the Stage A fallback evidence source: usable, but noisy, because
    the composite vectors also contain file path, time and GPS text. Callers
    must label such evidence as a legacy fallback.
    """
    from ..models.ai import PhotoEmbedding
    from ..services.embedding_service import EMBEDDING_INPUT_VERSION

    column = getattr(PhotoEmbedding, field, None)
    if column is None:
        return {}
    vector = [float(value) for value in query_vector]
    if len(vector) != identity.dimension:
        raise VectorSpaceMismatchError(
            f"query vector has {len(vector)} dimensions, index expects {identity.dimension}"
        )

    def _scope(query):
        query = query.filter(
            PhotoEmbedding.project_id == int(project_id),
            column.isnot(None),
            PhotoEmbedding.embedding_status == "ready",
            PhotoEmbedding.embedding_model == identity.model,
            PhotoEmbedding.embedding_dimension == identity.dimension,
            PhotoEmbedding.embedding_input_version == EMBEDDING_INPUT_VERSION,
        )
        if allowed_photo_ids is not None:
            query = query.filter(PhotoEmbedding.photo_id.in_([int(value) for value in allowed_photo_ids]))
        return query

    if db.get_bind().dialect.name == "postgresql":
        similarity = text(f"1 - (photo_embeddings.{field} <=> CAST(:query_vector AS vector)) AS similarity")
        distance = text(f"photo_embeddings.{field} <=> CAST(:query_vector AS vector)")
        rows = (
            _ranked_ann_query(
                _scope(db.query(PhotoEmbedding.photo_id, similarity)),
                vector=vector,
                distance=distance,
                fetch=max(int(limit), min(int(limit) * ANN_OVERFETCH_FACTOR, ANN_OVERFETCH_CAP)),
            )
            .all()
        )
        return {int(photo_id): float(score) for photo_id, score in rows}

    rows = _scope(db.query(PhotoEmbedding.photo_id, column)).all()
    scored = sorted(
        ((int(photo_id), cosine_similarity(vector, value if value is not None else [])) for photo_id, value in rows),
        key=lambda item: -item[1],
    )
    return dict(scored[: int(limit)])


class SemanticEvidenceService:
    """Per-condition recall + evidence for one project and vector space."""

    def __init__(
        self,
        db: Session,
        *,
        project_id: int,
        embed_cfg: Dict[str, Any],
        thresholds: Optional[EvidenceThresholds] = None,
        embed_fn: Optional[Any] = None,
        legacy_lookup: Optional[LegacyVectorLookup] = None,
    ) -> None:
        self._db = db
        self.project_id = int(project_id)
        self.identity: EmbeddingIdentity = build_embedding_identity(embed_cfg)
        self._embed_cfg = dict(embed_cfg or {})
        self.thresholds = thresholds or EvidenceThresholds()
        self._embed_fn = embed_fn or embed_texts
        self._legacy_lookup = legacy_lookup
        self._query_vectors: Dict[str, List[float]] = {}
        self._truncated_query_texts = 0

    # ── query vectors ────────────────────────────────────────────────────────

    def embed_query_texts(self, texts: Iterable[str]) -> Dict[str, List[float]]:
        """Embed query texts once (deduped, bounded, query-prefixed)."""
        unique = [item for item in dict.fromkeys(str(text).strip() for text in texts) if item]
        self._truncated_query_texts = max(0, len(unique) - _MAX_TOTAL_QUERY_TEXTS)
        unique = unique[:_MAX_TOTAL_QUERY_TEXTS]
        missing = [item for item in unique if item not in self._query_vectors]
        if missing:
            batch_size = int(self._embed_cfg.get("batch_size") or 0) or 16
            prefix = self.identity.query_prefix
            for start in range(0, len(missing), max(1, batch_size)):
                chunk = missing[start : start + max(1, batch_size)]
                vectors = self._embed_fn(
                    [f"{prefix}\n{item}" for item in chunk] if prefix else list(chunk),
                    endpoint_url=self._embed_cfg.get("endpoint_url"),
                    api_key=self._embed_cfg.get("api_key"),
                    model=self.identity.model,
                    timeout_seconds=self._embed_cfg.get("timeout_seconds"),
                    expected_dim=self.identity.dimension,
                )
                if len(vectors) != len(chunk):
                    raise RuntimeError(
                        f"Embedding result mismatch: expected {len(chunk)} vectors, got {len(vectors)}"
                    )
                for item, vector in zip(chunk, vectors):
                    self._query_vectors[item] = [float(value) for value in vector]
        return {item: self._query_vectors[item] for item in unique if item in self._query_vectors}

    def query_vectors_for(self, clause: Any) -> List[Tuple[str, List[float]]]:
        vectors = self.embed_query_texts(clause.query_texts)
        return [(item, vectors[item]) for item in clause.query_texts if item in vectors]

    # ── recall ───────────────────────────────────────────────────────────────

    def recall(
        self,
        clauses: PlanClauses,
        *,
        limit_per_condition: int = 50,
        allowed_photo_ids: Optional[Sequence[int]] = None,
    ) -> RecallResult:
        """Independent per-condition retrieval. Never merges or intersects."""
        limit_per_condition = max(1, min(int(limit_per_condition), 500))
        for clause in clauses.semantic:
            self.embed_query_texts(clause.query_texts)

        hits: List[RetrievalHit] = []
        legacy_hits = 0
        best_rank: Dict[int, int] = {}
        for clause in clauses.semantic:
            clause_vectors = self.query_vectors_for(clause)
            if not clause_vectors:
                continue
            route = document_facets_for(clause.facet)
            # facet → photo → (best similarity, query text)
            per_facet: Dict[str, Dict[int, Tuple[float, str]]] = {}
            clause_hits: List[RetrievalHit] = []
            # One (facet, query text) ranking per pair, sent as one statement.
            pairs = [(facet, query_text, vector) for facet in route for query_text, vector in clause_vectors]
            for photo_id, hit_facet, index, similarity in search_semantic_facets_batch(
                self._db,
                project_id=self.project_id,
                queries=[(facet, vector) for facet, _text, vector in pairs],
                identity=self.identity,
                limit=limit_per_condition,
                allowed_photo_ids=allowed_photo_ids,
            ):
                query_text = pairs[index][1]
                current = per_facet.setdefault(hit_facet, {}).get(photo_id)
                if current is None or similarity > current[0]:
                    per_facet[hit_facet][photo_id] = (similarity, query_text)
            chosen: List[Tuple[int, str, float, str]] = []
            for photo_id in sorted({pid for facet_hits in per_facet.values() for pid in facet_hits}):
                # The primary facet has priority per photo; other facets only
                # supplement photos the primary facet did not reach.
                facet = next((name for name in route if photo_id in per_facet.get(name, {})), route[0])
                similarity, query_text = per_facet[facet][photo_id]
                # ANN returns nearest neighbours regardless of absolute
                # similarity; below the uncertain floor a hit is only noise.
                if similarity + 1e-9 < self.thresholds.uncertain_similarity:
                    continue
                chosen.append((photo_id, facet, similarity, query_text))
            if chosen:
                ordered = sorted(chosen, key=lambda item: -item[2])[:limit_per_condition]
                for rank, (photo_id, facet, similarity, query_text) in enumerate(ordered, start=1):
                    clause_hits.append(
                        RetrievalHit(
                            photo_id=photo_id,
                            condition_id=clause.condition_id,
                            source=f"semantic_index:{facet}",
                            raw_score=similarity,
                            rank=rank,
                            evidence={
                                "query_text": query_text,
                                "document_facet": facet,
                                "fallback_facet": facet != route[0],
                                "embedding_model": self.identity.model,
                                "embedding_version": self.identity.version,
                            },
                        )
                    )
            elif self._legacy_lookup is not None:
                # No semantic vector for this condition (facet not indexed yet):
                # fall back to the legacy composite vector, clearly labelled.
                field = LEGACY_COMPOSITE_FIELDS.get(clause.facet, DEFAULT_LEGACY_COMPOSITE_FIELD)
                scores = self._legacy_lookup(field, clause_vectors[0][1], limit_per_condition, allowed_photo_ids)
                ordered = sorted(scores.items(), key=lambda item: -item[1])[:limit_per_condition]
                for rank, (photo_id, similarity) in enumerate(ordered, start=1):
                    legacy_hits += 1
                    clause_hits.append(
                        RetrievalHit(
                            photo_id=int(photo_id),
                            condition_id=clause.condition_id,
                            source="legacy_composite_embedding",
                            raw_score=float(similarity),
                            rank=rank,
                            evidence={
                                "field": field,
                                "limitation": "legacy composite vector mixes caption/tags with path, time and GPS text",
                            },
                        )
                    )

            hits.extend(clause_hits)
            for hit in clause_hits:
                if hit.rank is not None:
                    best_rank[hit.photo_id] = min(best_rank.get(hit.photo_id, 10**9), hit.rank)

        candidate_ids = [photo_id for photo_id, _ in sorted(best_rank.items(), key=lambda item: item[1])]
        result = RecallResult(
            hits=hits,
            candidate_ids=candidate_ids,
            embedded_texts=len(self._query_vectors),
            stats={
                "retriever_top_k": limit_per_condition,
                "semantic_conditions": len(clauses.semantic),
                "hits": len(hits),
                "legacy_fallback_hits": legacy_hits,
                "deduplicated_count": len(candidate_ids),
                "query_texts_truncated": self._truncated_query_texts,
                "embedding_model": self.identity.model,
                "embedding_version": self.identity.version,
            },
        )
        return result

    # ── evaluate ─────────────────────────────────────────────────────────────

    def _load_embeddings_by_photo(
        self,
        photo_ids: Sequence[int],
        facets: Sequence[str],
    ) -> Dict[int, Dict[str, List[List[float]]]]:
        if not photo_ids or not facets:
            return {}
        query = (
            self._db.query(
                PhotoSemanticEmbedding.photo_id,
                PhotoSemanticEmbedding.facet,
                PhotoSemanticEmbedding.embedding,
            )
            .filter(
                PhotoSemanticEmbedding.project_id == self.project_id,
                PhotoSemanticEmbedding.photo_id.in_([int(value) for value in photo_ids]),
            )
        )
        rows = _ready_filter(query, self.identity).filter(PhotoSemanticEmbedding.facet.in_(list(facets))).all()
        result: Dict[int, Dict[str, List[List[float]]]] = {}
        for photo_id, facet, embedding in rows:
            if embedding is None:
                continue
            result.setdefault(int(photo_id), {}).setdefault(str(facet), []).append([float(value) for value in embedding])
        return result

    def _sql_similarities(
        self,
        photo_ids: Sequence[int],
        facets: Sequence[str],
        clause_vectors: Sequence[Tuple[str, Sequence[float]]],
    ) -> Dict[int, Dict[str, float]]:
        """Best cosine similarity per (photo, facet), computed by pgvector.

        One statement per condition; the vectors never leave the database.
        """
        if not photo_ids or not facets or not clause_vectors:
            return {}
        params: Dict[str, Any] = {}
        terms = []
        for index, (_text, vector) in enumerate(clause_vectors):
            if len(vector) != self.identity.dimension:
                raise VectorSpaceMismatchError(
                    f"query vector has {len(vector)} dimensions, index expects {self.identity.dimension}"
                )
            name = f"query_vector_{index}"
            params[name] = _vector_literal(vector)
            terms.append(
                literal(1.0, Float)
                - PhotoSemanticEmbedding.embedding.op("<=>", return_type=Float)(cast(bindparam(name), PG_VECTOR))
            )
        best = terms[0] if len(terms) == 1 else func.greatest(*terms)
        query = self._db.query(
            PhotoSemanticEmbedding.photo_id,
            PhotoSemanticEmbedding.facet,
            func.max(best).label("similarity"),
        ).filter(
            PhotoSemanticEmbedding.project_id == self.project_id,
            PhotoSemanticEmbedding.photo_id.in_([int(value) for value in photo_ids]),
        )
        rows = (
            _ready_filter(query, self.identity)
            .filter(PhotoSemanticEmbedding.facet.in_(list(facets)))
            .group_by(PhotoSemanticEmbedding.photo_id, PhotoSemanticEmbedding.facet)
            .params(**params)
            .all()
        )
        result: Dict[int, Dict[str, float]] = {}
        for photo_id, facet, similarity in rows:
            if similarity is not None:
                result.setdefault(int(photo_id), {})[str(facet)] = float(similarity)
        return result

    def _legacy_similarity_map(
        self, field: str, vector: Sequence[float], photo_ids: Sequence[int]
    ) -> Dict[int, float]:
        """Legacy similarity for exactly *photo_ids* (never the whole project)."""
        if self._legacy_lookup is None or not photo_ids:
            return {}
        ids = [int(value) for value in photo_ids]
        return self._legacy_lookup(field, list(vector), len(ids), ids)

    def evaluate(
        self,
        photo_ids: Iterable[int],
        clauses: PlanClauses,
        *,
        entity_person_ids: Optional[Dict[str, Sequence[int]]] = None,
        analyses: Optional[Dict[int, Any]] = None,
    ) -> Dict[int, Dict[str, ConditionEvidence]]:
        """Exact per-condition evidence for a candidate set.

        ``entity_person_ids`` maps an entity condition id to the person ids the
        query-side grounding resolved (``self`` → the owner, a name → a
        person). Without it, relation conditions stay ``unknown``.
        """
        ids = [int(value) for value in dict.fromkeys(photo_ids)]
        result: Dict[int, Dict[str, ConditionEvidence]] = {photo_id: {} for photo_id in ids}
        if not ids:
            return result

        if analyses is None:
            analyses = {
                int(row.photo_id): row
                for row in self._db.query(PhotoAIAnalysis).filter(
                    PhotoAIAnalysis.project_id == self.project_id,
                    PhotoAIAnalysis.photo_id.in_(ids),
                    PhotoAIAnalysis.analysis_status == ANALYSIS_STATUS_READY,
                )
            }
        views = {photo_id: AnalysisView.from_analysis(row) for photo_id, row in analyses.items()}

        for clause in clauses.semantic:
            self.embed_query_texts(clause.query_texts)

        needed_facets: Set[str] = set()
        for clause in clauses.semantic:
            needed_facets.update(document_facets_for(clause.facet))
        in_database = self._db.get_bind().dialect.name == "postgresql"
        # PostgreSQL scores the candidates in SQL; other dialects (tests) load
        # the vectors and score them in Python.
        embeddings_by_photo = (
            {} if in_database else self._load_embeddings_by_photo(ids, sorted(needed_facets))
        )

        for clause in clauses.semantic:
            clause_vectors = self.query_vectors_for(clause)
            legacy_scores: Optional[Dict[int, float]] = None
            route = document_facets_for(clause.facet)
            if in_database:
                clause_similarities = self._sql_similarities(ids, sorted(needed_facets), clause_vectors)
            else:
                clause_similarities = {
                    photo_id: {
                        facet: max(
                            cosine_similarity(query_vector, document_vector)
                            for _text, query_vector in clause_vectors
                            for document_vector in vectors
                        )
                        for facet, vectors in by_facet.items()
                    }
                    for photo_id, by_facet in embeddings_by_photo.items()
                    if clause_vectors
                }
            for photo_id in ids:
                view = views.get(photo_id)
                similarities: Dict[str, float] = {}
                if view is not None and not view.is_stale:
                    similarities = dict(clause_similarities.get(photo_id, {}))
                structured = evaluate_structured(clause, view if view is not None and not view.is_stale else None, self.thresholds)
                vector = evaluate_vector(clause, similarities, self.thresholds)
                legacy_fallback = False
                if structured is None and vector is None and view is not None and clause_vectors:
                    field = LEGACY_COMPOSITE_FIELDS.get(clause.facet, DEFAULT_LEGACY_COMPOSITE_FIELD)
                    if legacy_scores is None:
                        legacy_scores = self._legacy_similarity_map(field, clause_vectors[0][1], ids)
                    similarity = legacy_scores.get(photo_id)
                    if similarity is not None:
                        vector = evaluate_vector(clause, {route[0]: float(similarity)}, self.thresholds)
                        legacy_fallback = vector is not None
                result[photo_id][clause.condition_id] = combine_evidence(
                    photo_id=photo_id,
                    clause=clause,
                    structured=structured,
                    vector=vector,
                    model_version=self.identity.model,
                    legacy_fallback=legacy_fallback,
                )

        for photo_id in ids:
            view = views.get(photo_id)
            for clause in clauses.text:
                result[photo_id][clause.condition_id] = evaluate_text(clause, view, photo_id)

        for clause in clauses.relation:
            for photo_id in ids:
                analysis = analyses.get(photo_id)
                person_objects: Dict[str, List[PersonObject]] = {}
                if analysis is not None and entity_person_ids:
                    for entity_id in clause.participants():
                        objects: List[PersonObject] = []
                        for person_id in entity_person_ids.get(entity_id, []):
                            objects.extend(
                                resolve_person_objects(
                                    self._db,
                                    project_id=self.project_id,
                                    photo_id=photo_id,
                                    analysis=analysis,
                                    person_ids=[int(person_id)],
                                ).get(int(person_id), [])
                            )
                        person_objects[entity_id] = objects
                result[photo_id][clause.condition_id] = evaluate_relation(
                    clause,
                    photo_id=photo_id,
                    view=view,
                    clauses=clauses,
                    person_objects=person_objects,
                )
        return result

    def evidence_dicts(
        self,
        evidence: Dict[int, Dict[str, ConditionEvidence]],
    ) -> Dict[int, Dict[str, Dict[str, Any]]]:
        return {
            photo_id: {condition_id: item.to_dict() for condition_id, item in conditions.items()}
            for photo_id, conditions in evidence.items()
        }


__all__ = [
    "ANN_OVERFETCH_CAP",
    "ANN_OVERFETCH_FACTOR",
    "RecallResult",
    "RetrievalHit",
    "SemanticEvidenceService",
    "VectorSpaceMismatchError",
    "cosine_similarity",
    "legacy_composite_scores",
    "search_semantic_facets",
    "unknown_evidence",
]
