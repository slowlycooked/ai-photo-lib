from __future__ import annotations

"""Semantic index service — builds and maintains the derived search layers.

For one analyzed photo it (1) rebuilds its facet documents deterministically
from the stored evidence, (2) removes documents the evidence no longer
supports, and (3) embeds every changed document, reusing identical vectors by
content hash. Nothing here interprets a photo; the input is always the stored
analysis (L1).

Consistency rules (design section 8.2):

* Only ``ready`` embeddings are ever visible to search; a failed embedding
  leaves its row ``failed`` and never ``ready``.
* A document whose text changed invalidates every vector of that document,
  including those produced by another model version.
* A different embedding model / input version creates new rows instead of
  overwriting, so vector spaces never mix and rollback keeps the old rows.
* The caller owns the transaction (commit / rollback).
"""

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..constants.embedding import DB_EMBEDDING_DIMENSION
from ..models.ai import PhotoAIAnalysis, ProjectEmbeddingSettings
from ..models.photo import Photo
from ..models.semantic_index import PhotoSemanticDocument, PhotoSemanticEmbedding
from ..photo_understanding.constants import (
    ANALYSIS_STATUS_STALE,
    DOCUMENT_VERSION,
    EMBEDDED_FACETS,
    EMBEDDING_STATUS_FAILED,
    EMBEDDING_STATUS_READY,
    EMBEDDING_STATUS_STALE,
    SEMANTIC_EMBEDDING_VERSION,
)
from ..photo_understanding.documents import SemanticDocument, build_documents_for_analysis
from ..services.embedding_client import EmbeddingRequestError, embed_texts

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_BATCH_SIZE = 16
_MAX_BATCH_SIZE = 256


class SemanticEmbeddingConfigError(RuntimeError):
    """The project's embedding configuration cannot feed the semantic index."""


@dataclass(frozen=True)
class EmbeddingIdentity:
    """Which vector space a semantic embedding belongs to."""

    model: str
    version: str
    dimension: int
    document_prefix: Optional[str]
    query_prefix: Optional[str]


@dataclass
class IndexingResult:
    photo_id: Optional[int] = None
    skipped_stale: int = 0
    documents_created: int = 0
    documents_updated: int = 0
    documents_unchanged: int = 0
    documents_removed: int = 0
    embeddings_created: int = 0
    embeddings_updated: int = 0
    embeddings_reused: int = 0
    embeddings_unchanged: int = 0
    embeddings_failed: int = 0
    embedding_error: Optional[str] = None
    failed_facets: List[str] = field(default_factory=list)

    @property
    def documents_total(self) -> int:
        return self.documents_created + self.documents_updated + self.documents_unchanged

    def absorb(self, other: "IndexingResult") -> None:
        for name in (
            "skipped_stale",
            "documents_created",
            "documents_updated",
            "documents_unchanged",
            "documents_removed",
            "embeddings_created",
            "embeddings_updated",
            "embeddings_reused",
            "embeddings_unchanged",
            "embeddings_failed",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.failed_facets.extend(other.failed_facets)
        if other.embedding_error and not self.embedding_error:
            self.embedding_error = other.embedding_error


def build_embedding_identity(embed_cfg: Optional[Dict[str, Any]]) -> EmbeddingIdentity:
    """Derive the (model, version, dimension) identity from project settings."""
    config = embed_cfg or {}
    model = str(config.get("model_name") or "").strip()
    if not model:
        raise SemanticEmbeddingConfigError("Embedding model is not configured for the project.")
    dimension = int(config.get("embedding_dimension") or DB_EMBEDDING_DIMENSION)
    if dimension != DB_EMBEDDING_DIMENSION:
        raise SemanticEmbeddingConfigError(
            "Semantic embeddings require embedding_dimension="
            f"{DB_EMBEDDING_DIMENSION} for the current photo_semantic_embeddings schema; "
            f"project setting is {dimension}."
        )
    document_prefix = str(config.get("input_prefix_document") or "").strip() or None
    query_prefix = str(config.get("input_prefix_query") or "").strip() or None
    # The document prefix is part of how a vector is built: changing it changes
    # the vector space, so it takes part in the version identity.
    prefix_tag = (
        hashlib.sha256(document_prefix.encode("utf-8")).hexdigest()[:8] if document_prefix else "none"
    )
    version = f"{SEMANTIC_EMBEDDING_VERSION}:doc:{prefix_tag}:d{dimension}"
    return EmbeddingIdentity(
        model=model,
        version=version,
        dimension=dimension,
        document_prefix=document_prefix,
        query_prefix=query_prefix,
    )


def is_analysis_source_stale(analysis: Any, photo: Any) -> bool:
    """True when the analysis was made from a different file version.

    Both hashes must be known; an unknown source hash is *unknown*, not stale.
    """
    if analysis is None or photo is None:
        return False
    analyzed = getattr(analysis, "source_file_hash", None)
    current = getattr(photo, "file_hash", None)
    if not analyzed or not current:
        return False
    return str(analyzed) != str(current)


def resolve_semantic_embedding_batch_size(db: Session, project_id: int) -> int:
    row = (
        db.query(ProjectEmbeddingSettings)
        .filter(ProjectEmbeddingSettings.project_id == project_id)
        .first()
    )
    batch_size = int(getattr(row, "batch_size", 0) or 0)
    return max(1, min(batch_size, _MAX_BATCH_SIZE)) if batch_size > 0 else DEFAULT_EMBEDDING_BATCH_SIZE


class SemanticIndexService:
    """Builds documents + embeddings for analyzed photos (project-scoped)."""

    def __init__(self, db: Session, *, embed_fn: Optional[Any] = None) -> None:
        self._db = db
        self._embed_fn = embed_fn or embed_texts

    # ── public API ───────────────────────────────────────────────────────────

    def index_analysis(
        self,
        *,
        project_id: int,
        photo_id: int,
        analysis: Any,
        photo: Optional[Photo] = None,
        embed_cfg: Optional[Dict[str, Any]] = None,
    ) -> IndexingResult:
        """Rebuild the derived layers of one photo from its stored analysis."""
        result = IndexingResult(photo_id=photo_id)
        if analysis is None:
            result.documents_removed = self._delete_photo_documents(project_id, photo_id)
            return result
        if is_analysis_source_stale(analysis, photo):
            # The evidence describes an older file version: keep it, but make
            # sure none of its vectors can be returned by search.
            self.set_photo_embedding_status(project_id, photo_id, EMBEDDING_STATUS_STALE)
            result.skipped_stale = 1
            return result

        revision = int(getattr(analysis, "analysis_revision", 0) or 0)
        documents = build_documents_for_analysis(analysis)
        rows = self._upsert_documents(project_id, photo_id, revision, documents, result)
        self._db.flush()
        embeddable = [doc for doc in documents if doc.facet in EMBEDDED_FACETS]
        if not embeddable:
            return result

        identity = build_embedding_identity(embed_cfg)
        batch_size = int((embed_cfg or {}).get("batch_size") or 0) or resolve_semantic_embedding_batch_size(
            self._db, project_id
        )
        self._sync_embeddings(
            project_id=project_id,
            photo_id=photo_id,
            documents=embeddable,
            rows=rows,
            identity=identity,
            embed_cfg=embed_cfg,
            batch_size=max(1, min(batch_size, _MAX_BATCH_SIZE)),
            result=result,
        )
        return result

    def index_batch(
        self,
        *,
        project_id: int,
        pairs: Sequence[Tuple[Any, Optional[Photo]]],
        embed_cfg: Optional[Dict[str, Any]] = None,
    ) -> IndexingResult:
        total = IndexingResult()
        for analysis, photo in pairs:
            total.absorb(
                self.index_analysis(
                    project_id=project_id,
                    photo_id=int(getattr(analysis, "photo_id")),
                    analysis=analysis,
                    photo=photo,
                    embed_cfg=embed_cfg,
                )
            )
        return total

    def list_analysis_pairs(
        self,
        *,
        project_id: int,
        after_photo_id: int = 0,
        limit: int = 100,
    ) -> List[Tuple[PhotoAIAnalysis, Photo]]:
        """Analyses of active photos ordered by photo id (a resumable cursor)."""
        limit = max(1, min(int(limit), 2000))
        return (
            self._db.query(PhotoAIAnalysis, Photo)
            .join(
                Photo,
                (Photo.id == PhotoAIAnalysis.photo_id)
                & (Photo.project_id == PhotoAIAnalysis.project_id),
            )
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                Photo.deleted_at.is_(None),
                PhotoAIAnalysis.photo_id > int(after_photo_id),
            )
            .order_by(PhotoAIAnalysis.photo_id.asc())
            .limit(limit)
            .all()
        )

    def mark_stale_for_changed_sources(self, *, project_id: int, limit: int = 500) -> int:
        """Flag analyses whose source file changed and retire their vectors."""
        self._db.flush()
        rows = (
            self._db.query(PhotoAIAnalysis, Photo)
            .join(
                Photo,
                (Photo.id == PhotoAIAnalysis.photo_id)
                & (Photo.project_id == PhotoAIAnalysis.project_id),
            )
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.analysis_status != ANALYSIS_STATUS_STALE,
                PhotoAIAnalysis.source_file_hash.isnot(None),
                Photo.file_hash.isnot(None),
                PhotoAIAnalysis.source_file_hash != Photo.file_hash,
            )
            .limit(max(1, int(limit)))
            .all()
        )
        for analysis, photo in rows:
            analysis.analysis_status = ANALYSIS_STATUS_STALE
            self.set_photo_embedding_status(project_id, photo.id, EMBEDDING_STATUS_STALE)
        return len(rows)

    def prune_orphan_documents(self, *, project_id: int, limit: int = 1000) -> int:
        """Remove documents whose analysis no longer exists (e.g. cleared)."""
        photo_ids = [
            int(photo_id)
            for (photo_id,) in self._db.query(PhotoSemanticDocument.photo_id)
            .outerjoin(
                PhotoAIAnalysis,
                (PhotoAIAnalysis.project_id == PhotoSemanticDocument.project_id)
                & (PhotoAIAnalysis.photo_id == PhotoSemanticDocument.photo_id),
            )
            .filter(
                PhotoSemanticDocument.project_id == project_id,
                PhotoAIAnalysis.id.is_(None),
            )
            .distinct()
            .limit(max(1, int(limit)))
            .all()
        ]
        return sum(self._delete_photo_documents(project_id, photo_id) for photo_id in photo_ids)

    def delete_documents_for_photos(self, *, project_id: int, photo_ids: Sequence[int]) -> int:
        """Remove every derived document and vector of the given photos.

        Used when analyses are cleared explicitly; never called by analysis
        jobs (they replace evidence atomically instead).
        """
        ids = [int(value) for value in dict.fromkeys(photo_ids)]
        removed = 0
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            document_ids = [
                int(document_id)
                for (document_id,) in self._db.query(PhotoSemanticDocument.id).filter(
                    PhotoSemanticDocument.project_id == project_id,
                    PhotoSemanticDocument.photo_id.in_(chunk),
                )
            ]
            for inner_start in range(0, len(document_ids), 500):
                inner = document_ids[inner_start : inner_start + 500]
                self._db.query(PhotoSemanticEmbedding).filter(
                    PhotoSemanticEmbedding.document_id.in_(inner)
                ).delete(synchronize_session=False)
                removed += int(
                    self._db.query(PhotoSemanticDocument)
                    .filter(PhotoSemanticDocument.id.in_(inner))
                    .delete(synchronize_session=False)
                    or 0
                )
        return removed

    def set_photo_embedding_status(self, project_id: int, photo_id: int, status: str) -> int:
        """Move every semantic vector of a photo to *status* (if not already)."""
        return int(
            self._db.query(PhotoSemanticEmbedding)
            .filter(
                PhotoSemanticEmbedding.project_id == project_id,
                PhotoSemanticEmbedding.photo_id == photo_id,
                PhotoSemanticEmbedding.status != status,
            )
            .update({"status": status}, synchronize_session=False)
            or 0
        )

    def get_status(self, project_id: int) -> Dict[str, Any]:
        documents_by_facet: Dict[str, Dict[str, int]] = {}
        for facet, source_kind, count in (
            self._db.query(
                PhotoSemanticDocument.facet,
                PhotoSemanticDocument.source_kind,
                func.count(PhotoSemanticDocument.id),
            )
            .filter(PhotoSemanticDocument.project_id == project_id)
            .group_by(PhotoSemanticDocument.facet, PhotoSemanticDocument.source_kind)
            .all()
        ):
            documents_by_facet.setdefault(str(facet), {})[str(source_kind)] = int(count)

        embeddings_by_status = {
            str(status): int(count)
            for status, count in self._db.query(
                PhotoSemanticEmbedding.status, func.count(PhotoSemanticEmbedding.id)
            )
            .filter(PhotoSemanticEmbedding.project_id == project_id)
            .group_by(PhotoSemanticEmbedding.status)
            .all()
        }
        analyzed = (
            self._db.query(func.count(PhotoAIAnalysis.id))
            .filter(PhotoAIAnalysis.project_id == project_id)
            .scalar()
            or 0
        )
        analyzed_v3 = (
            self._db.query(func.count(PhotoAIAnalysis.id))
            .filter(
                PhotoAIAnalysis.project_id == project_id,
                PhotoAIAnalysis.schema_version != "legacy",
            )
            .scalar()
            or 0
        )
        indexed_photos = (
            self._db.query(func.count(func.distinct(PhotoSemanticDocument.photo_id)))
            .filter(PhotoSemanticDocument.project_id == project_id)
            .scalar()
            or 0
        )
        ready_facets = sorted(
            str(facet)
            for (facet,) in self._db.query(PhotoSemanticEmbedding.facet)
            .filter(
                PhotoSemanticEmbedding.project_id == project_id,
                PhotoSemanticEmbedding.status == EMBEDDING_STATUS_READY,
            )
            .distinct()
            .all()
        )
        return {
            "project_id": int(project_id),
            "analyzed_photos": int(analyzed),
            "analyzed_photos_v3": int(analyzed_v3),
            "indexed_photos": int(indexed_photos),
            "documents_by_facet": documents_by_facet,
            "embeddings_by_status": embeddings_by_status,
            "ready_facets": ready_facets,
            "document_version": DOCUMENT_VERSION,
            "embedding_version_prefix": SEMANTIC_EMBEDDING_VERSION,
        }

    # ── internals: documents ─────────────────────────────────────────────────

    def _upsert_documents(
        self,
        project_id: int,
        photo_id: int,
        revision: int,
        documents: Sequence[SemanticDocument],
        result: IndexingResult,
    ) -> Dict[Tuple[str, str], PhotoSemanticDocument]:
        existing = {
            (row.facet, row.document_key): row
            for row in self._db.query(PhotoSemanticDocument).filter(
                PhotoSemanticDocument.project_id == project_id,
                PhotoSemanticDocument.photo_id == photo_id,
            )
        }
        now = datetime.now(timezone.utc)
        rows: Dict[Tuple[str, str], PhotoSemanticDocument] = {}
        for doc in documents:
            key = (doc.facet, doc.document_key)
            digest = doc.content_hash
            row = existing.pop(key, None)
            if row is None:
                row = PhotoSemanticDocument(
                    project_id=project_id,
                    photo_id=photo_id,
                    facet=doc.facet,
                    document_key=doc.document_key,
                    content=doc.content,
                    source_kind=doc.source_kind,
                    evidence_refs=list(doc.evidence_refs),
                    source_revision=revision,
                    content_hash=digest,
                    document_version=DOCUMENT_VERSION,
                )
                self._db.add(row)
                result.documents_created += 1
            else:
                row.evidence_refs = list(doc.evidence_refs)
                row.source_revision = revision
                if (
                    row.content != doc.content
                    or row.content_hash != digest
                    or row.document_version != DOCUMENT_VERSION
                    or row.source_kind != doc.source_kind
                ):
                    row.content = doc.content
                    row.content_hash = digest
                    row.document_version = DOCUMENT_VERSION
                    row.source_kind = doc.source_kind
                    row.updated_at = now
                    result.documents_updated += 1
                else:
                    result.documents_unchanged += 1
            rows[key] = row

        # Documents the current evidence no longer produces are removed
        # together with their vectors.
        for row in existing.values():
            self._db.query(PhotoSemanticEmbedding).filter(
                PhotoSemanticEmbedding.document_id == row.id
            ).delete(synchronize_session=False)
            self._db.delete(row)
            result.documents_removed += 1
        return rows

    def _delete_photo_documents(self, project_id: int, photo_id: int) -> int:
        if (
            self._db.query(PhotoSemanticDocument.id)
            .filter(
                PhotoSemanticDocument.project_id == project_id,
                PhotoSemanticDocument.photo_id == photo_id,
            )
            .first()
            is None
        ):
            return 0
        document_ids = [
            int(document_id)
            for (document_id,) in self._db.query(PhotoSemanticDocument.id).filter(
                PhotoSemanticDocument.project_id == project_id,
                PhotoSemanticDocument.photo_id == photo_id,
            )
        ]
        self._db.query(PhotoSemanticEmbedding).filter(
            PhotoSemanticEmbedding.document_id.in_(document_ids)
        ).delete(synchronize_session=False)
        return int(
            self._db.query(PhotoSemanticDocument)
            .filter(
                PhotoSemanticDocument.project_id == project_id,
                PhotoSemanticDocument.photo_id == photo_id,
            )
            .delete(synchronize_session=False)
            or 0
        )

    # ── internals: embeddings ────────────────────────────────────────────────

    def _sync_embeddings(
        self,
        *,
        project_id: int,
        photo_id: int,
        documents: Sequence[SemanticDocument],
        rows: Dict[Tuple[str, str], PhotoSemanticDocument],
        identity: EmbeddingIdentity,
        embed_cfg: Optional[Dict[str, Any]],
        batch_size: int,
        result: IndexingResult,
    ) -> None:
        document_ids = [int(rows[(doc.facet, doc.document_key)].id) for doc in documents]
        by_document: Dict[int, List[PhotoSemanticEmbedding]] = {}
        for row in self._db.query(PhotoSemanticEmbedding).filter(
            PhotoSemanticEmbedding.project_id == project_id,
            PhotoSemanticEmbedding.document_id.in_(document_ids),
        ):
            by_document.setdefault(int(row.document_id), []).append(row)

        pending: List[Tuple[SemanticDocument, PhotoSemanticEmbedding, bool]] = []
        for doc in documents:
            document_id = int(rows[(doc.facet, doc.document_key)].id)
            digest = doc.content_hash
            current: Optional[PhotoSemanticEmbedding] = None
            for row in by_document.get(document_id, []):
                if row.embedding_model == identity.model and row.embedding_version == identity.version:
                    current = row
                    continue
                # Another vector space: never compared with the current one, but
                # it must not stay "ready" once the document text moved on.
                if row.content_hash != digest and row.status == EMBEDDING_STATUS_READY:
                    row.status = EMBEDDING_STATUS_STALE
                    row.updated_at = datetime.now(timezone.utc)
            is_new = current is None
            if current is None:
                current = PhotoSemanticEmbedding(
                    document_id=document_id,
                    project_id=project_id,
                    photo_id=photo_id,
                    facet=doc.facet,
                    embedding_model=identity.model,
                    embedding_version=identity.version,
                    embedding_dimension=identity.dimension,
                    content_hash=digest,
                )
                self._db.add(current)
            if (
                current.content_hash != digest
                or current.status != EMBEDDING_STATUS_READY
                or current.embedding is None
            ):
                pending.append((doc, current, is_new))
            else:
                result.embeddings_unchanged += 1

        if not pending:
            return

        vectors = self._vectors_for(
            project_id,
            [doc.content for doc, _row, _is_new in pending],
            identity=identity,
            embed_cfg=embed_cfg,
            batch_size=batch_size,
            result=result,
        )
        now = datetime.now(timezone.utc)
        for (doc, row, is_new), (vector, reused) in zip(pending, vectors):
            if vector is None:
                row.status = EMBEDDING_STATUS_FAILED
                row.error_message = result.embedding_error
                row.updated_at = now
                result.embeddings_failed += 1
                if doc.facet not in result.failed_facets:
                    result.failed_facets.append(doc.facet)
                continue
            row.embedding = list(vector)
            row.content_hash = doc.content_hash
            row.embedding_dimension = identity.dimension
            row.status = EMBEDDING_STATUS_READY
            row.error_message = None
            row.embedded_at = now
            row.updated_at = now
            if is_new:
                result.embeddings_created += 1
            else:
                result.embeddings_updated += 1
            if reused:
                result.embeddings_reused += 1

    def _vectors_for(
        self,
        project_id: int,
        texts: Sequence[str],
        *,
        identity: EmbeddingIdentity,
        embed_cfg: Optional[Dict[str, Any]],
        batch_size: int,
        result: IndexingResult,
    ) -> List[Tuple[Optional[List[float]], bool]]:
        """Vectors for *texts* in order; ``(None, False)`` marks a failure.

        Identical texts are embedded once, and a vector is copied from an
        existing ``ready`` row of the same project + vector space when the
        content hash matches.
        """
        config = embed_cfg or {}
        resolved: Dict[str, Tuple[List[float], bool]] = {}
        unique_texts = list(dict.fromkeys(texts))
        hashes = {text: hashlib.sha256(text.encode("utf-8")).hexdigest() for text in unique_texts}
        for text in unique_texts:
            vector = self._reuse_vector(
                project_id=project_id, content_hash=hashes[text], identity=identity
            )
            if vector is not None:
                resolved[text] = (vector, True)

        missing = [text for text in unique_texts if text not in resolved]
        if missing:
            if not self._embed_missing(
                missing,
                resolved=resolved,
                identity=identity,
                config=config,
                batch_size=batch_size,
                result=result,
            ):
                return [(None, False) for _ in texts]
        return [resolved[text] for text in texts]

    def _embed_missing(
        self,
        missing: List[str],
        *,
        resolved: Dict[str, Tuple[List[float], bool]],
        identity: EmbeddingIdentity,
        config: Dict[str, Any],
        batch_size: int,
        result: IndexingResult,
    ) -> bool:
        for start in range(0, len(missing), batch_size):
            chunk = missing[start : start + batch_size]
            texts = (
                [f"{identity.document_prefix}\n{text}" for text in chunk]
                if identity.document_prefix
                else list(chunk)
            )
            try:
                vectors = self._embed_fn(
                    texts,
                    endpoint_url=config.get("endpoint_url"),
                    api_key=config.get("api_key"),
                    model=identity.model,
                    timeout_seconds=config.get("timeout_seconds"),
                    expected_dim=identity.dimension,
                )
            except EmbeddingRequestError as exc:
                result.embedding_error = str(exc)[:2000]
                logger.warning(
                    "Semantic embedding failed; affected facets stay non-ready. error=%s", exc
                )
                return False
            if len(vectors) != len(chunk):
                result.embedding_error = (
                    f"Embedding result mismatch: expected {len(chunk)} vectors, got {len(vectors)}"
                )
                return False
            for text, vector in zip(chunk, vectors):
                if len(vector) != identity.dimension:
                    result.embedding_error = (
                        f"Embedding dimension mismatch: expected {identity.dimension}, got {len(vector)}"
                    )
                    return False
                resolved[text] = (list(vector), False)
        return True

    def _reuse_vector(
        self,
        *,
        project_id: int,
        content_hash: str,
        identity: EmbeddingIdentity,
    ) -> Optional[List[float]]:
        row = (
            self._db.query(PhotoSemanticEmbedding)
            .filter(
                PhotoSemanticEmbedding.project_id == project_id,
                PhotoSemanticEmbedding.content_hash == content_hash,
                PhotoSemanticEmbedding.embedding_model == identity.model,
                PhotoSemanticEmbedding.embedding_version == identity.version,
                PhotoSemanticEmbedding.status == EMBEDDING_STATUS_READY,
                PhotoSemanticEmbedding.embedding.isnot(None),
            )
            .first()
        )
        if row is None or row.embedding is None or len(row.embedding) != identity.dimension:
            return None
        return list(row.embedding)


__all__ = [
    "DEFAULT_EMBEDDING_BATCH_SIZE",
    "DOCUMENT_VERSION",
    "EmbeddingIdentity",
    "IndexingResult",
    "SemanticEmbeddingConfigError",
    "SemanticIndexService",
    "build_embedding_identity",
    "is_analysis_source_stale",
    "resolve_semantic_embedding_batch_size",
]
