"""Vocabulary shared by the photo understanding and semantic index modules.

Only structural vocabulary lives here (facets, statuses, source kinds). There
is deliberately no domain taxonomy: no list of scenes, activities or objects.
"""
from __future__ import annotations

import hashlib
from typing import Tuple

# ── Schema / source kinds ────────────────────────────────────────────────────
SOURCE_KIND_V3 = "photo_understanding_v3"
SOURCE_KIND_LEGACY = "legacy_analysis"
SOURCE_KINDS: Tuple[str, ...] = (SOURCE_KIND_V3, SOURCE_KIND_LEGACY)

# ── Semantic documents ───────────────────────────────────────────────────────
#: Bump when the document-building logic changes; existing rows are then
#: rebuilt and their embeddings invalidated through the content hash.
DOCUMENT_VERSION = "semantic_doc_v1"

#: Facets that get their own versioned embedding (Stage B index).
EMBEDDED_FACETS: Tuple[str, ...] = ("global", "scene", "activity", "object", "attribute", "relation", "emotion", "composition")
#: Evidence kept as searchable text only; OCR keeps using the existing
#: photo_embeddings.ocr_embedding retrieval path.
TEXT_ONLY_FACETS: Tuple[str, ...] = ("ocr",)
ALL_DOCUMENT_FACETS: Tuple[str, ...] = EMBEDDED_FACETS + TEXT_ONLY_FACETS

# ── Analysis lifecycle ───────────────────────────────────────────────────────
ANALYSIS_STATUS_READY = "ready"
ANALYSIS_STATUS_STALE = "stale"
ANALYSIS_STATUSES: Tuple[str, ...] = (ANALYSIS_STATUS_READY, ANALYSIS_STATUS_STALE)

# ── Semantic embeddings ──────────────────────────────────────────────────────
#: Bumped when the embedding input construction changes in a way that makes
#: existing vectors incomparable.
SEMANTIC_EMBEDDING_VERSION = "sem_emb_v1"

EMBEDDING_STATUS_PENDING = "pending"
EMBEDDING_STATUS_READY = "ready"
EMBEDDING_STATUS_FAILED = "failed"
EMBEDDING_STATUS_STALE = "stale"
EMBEDDING_STATUSES: Tuple[str, ...] = (
    EMBEDDING_STATUS_PENDING,
    EMBEDDING_STATUS_READY,
    EMBEDDING_STATUS_FAILED,
    EMBEDDING_STATUS_STALE,
)

# ── Object ↔ person grounding ────────────────────────────────────────────────
BINDING_METHOD_REGION = "region_contains_face"
BINDING_METHOD_SINGLE = "single_face_single_person_object"
BINDING_METHOD_USER = "user_confirmed"
BINDING_METHODS: Tuple[str, ...] = (
    BINDING_METHOD_REGION,
    BINDING_METHOD_SINGLE,
    BINDING_METHOD_USER,
)

BINDING_STATUS_VERIFIED = "verified"
BINDING_STATUS_PROBABLE = "probable"
BINDING_STATUS_STALE = "stale"
BINDING_STATUSES: Tuple[str, ...] = (
    BINDING_STATUS_VERIFIED,
    BINDING_STATUS_PROBABLE,
    BINDING_STATUS_STALE,
)

BINDING_CREATED_BY_AUTO = "auto"
BINDING_CREATED_BY_USER = "user"
BINDING_CREATORS: Tuple[str, ...] = (BINDING_CREATED_BY_AUTO, BINDING_CREATED_BY_USER)


def content_hash(text: str) -> str:
    """Stable hash of a document's text; drives dedupe and stale detection."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()
