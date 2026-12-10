"""Semantic Document Builder — deterministic search documents from evidence.

One photo becomes a small set of facet documents (``global``, ``scene``,
``activity``, ``object``, ``attribute``, ``relation``, ``ocr``). The builder is
pure: same evidence in, same documents out. It never interprets a photo and
never consults a domain dictionary, and it never mixes structured facts (file
path, camera, GPS, capture time) into a *visual* document — those stay
queryable through SQL / metadata retrieval.

Legacy analyses have no payload; their existing columns are projected into the
facets they actually contain. Attributes and relations are then simply absent,
which the evidence layer reports as unknown rather than inventing them.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import (
    ALL_DOCUMENT_FACETS,
    DOCUMENT_VERSION,
    SOURCE_KIND_LEGACY,
    SOURCE_KIND_V3,
    content_hash,
)
from .contract import (
    EMBEDDABLE_STATUSES,
    LEGACY_SCHEMA_VERSION,
    PhotoUnderstandingV3,
    is_person_object,
)

logger = logging.getLogger(__name__)

#: Legacy tag columns that map 1:1 onto a visual facet (Stage A migration).
LEGACY_FACET_COLUMNS: Dict[str, str] = {
    "scene": "scene_tags",
    "object": "object_tags",
    "activity": "activity_tags",
}


@dataclass(frozen=True)
class SemanticDocument:
    """One searchable document belonging to one photo and one facet."""

    facet: str
    document_key: str
    content: str
    evidence_refs: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    source_kind: str = SOURCE_KIND_V3

    @property
    def content_hash(self) -> str:
        return content_hash(self.content)


def _get(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _items(payload: Dict[str, Any], name: str) -> List[Any]:
    values = payload.get(name)
    return [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []


def _text(value: Any) -> str:
    return str(value or "").strip()


def _embeddable(item: Any) -> bool:
    return str(_get(item, "status", "observed") or "observed") in EMBEDDABLE_STATUSES


def _positive(items: Iterable[Any]) -> List[Any]:
    return [item for item in items if _embeddable(item)]


def _unique(parts: Sequence[str]) -> List[str]:
    result: List[str] = []
    for part in parts:
        if part and part not in result:
            result.append(part)
    return result


def _with_description(concept: str, description: str) -> str:
    return f"{concept}（{description}）" if description else concept


def object_labels(objects: Sequence[Any]) -> Dict[str, str]:
    """Neutral, identity-free labels for objects.

    People are numbered in order of appearance (人物1, 人物2 …). The vision
    model never supplies a real name, and this builder never adds one.
    """
    labels: Dict[str, str] = {}
    person_index = 0
    for item in objects:
        object_id = _text(_get(item, "id"))
        if not object_id:
            continue
        if is_person_object(item):
            person_index += 1
            labels[object_id] = f"人物{person_index}"
        else:
            labels[object_id] = _text(_get(item, "concept")) or "对象"
    return labels


def _attributes_text(attributes: Sequence[Any]) -> str:
    positive = _positive(attributes)
    if not positive:
        return ""
    pairs = [f"{_text(_get(attr, 'name'))}：{_text(_get(attr, 'value'))}" for attr in positive]
    return "；".join(pair for pair in pairs if pair and pair != "：")


def build_documents_from_payload(payload: Any) -> List[SemanticDocument]:
    """Facet documents from a validated PhotoUnderstanding V3 payload."""
    if isinstance(payload, PhotoUnderstandingV3):
        data = payload.to_storage_payload()
    elif isinstance(payload, dict):
        try:
            data = PhotoUnderstandingV3.model_validate(payload).to_storage_payload()
        except Exception as exc:  # noqa: BLE001 — a stored payload must never crash indexing
            logger.warning("Ignoring invalid stored semantic payload: %s", exc)
            return []
    else:
        return []

    scenes = _positive(_items(data, "scenes"))
    objects = _positive(_items(data, "objects"))
    activities = _positive(_items(data, "activities"))
    relations = _positive(_items(data, "relations"))
    visual_attributes = _positive(_items(data, "visual_attributes"))
    atmosphere = _positive(_items(data, "atmosphere"))
    labels = object_labels(_items(data, "objects"))

    docs: List[SemanticDocument] = []

    # global — the caption plus the visual mood; nothing structured.
    atmosphere_concepts = [_text(_get(item, "concept")) for item in atmosphere]
    global_parts = [_text(data.get("caption"))]
    if any(atmosphere_concepts):
        global_parts.append("氛围：" + "、".join(_unique([c for c in atmosphere_concepts if c])))
    docs.append(
        SemanticDocument(
            facet="global",
            document_key="caption",
            content="\n".join(part for part in global_parts if part),
            evidence_refs=(
                {"type": "caption"},
                *[{"type": "atmosphere", "index": index} for index in range(len(atmosphere))],
            ),
            source_kind=SOURCE_KIND_V3,
        )
    )

    # scene
    scene_parts = _unique(
        [
            _with_description(_text(_get(item, "concept")), _text(_get(item, "description")))
            for item in scenes
            if _text(_get(item, "concept"))
        ]
    )
    if scene_parts:
        docs.append(
            SemanticDocument(
                facet="scene",
                document_key="scenes",
                content="、".join(scene_parts),
                evidence_refs=tuple(
                    {"type": "scenes", "index": index, "concept": _text(_get(item, "concept"))}
                    for index, item in enumerate(scenes)
                ),
                source_kind=SOURCE_KIND_V3,
            )
        )

    # activity — who does what, with which things
    activity_parts: List[str] = []
    for item in activities:
        concept = _text(_get(item, "concept"))
        if not concept:
            continue
        text = _with_description(concept, _text(_get(item, "description")))
        participants = [
            labels.get(str(ref))
            for ref in (_get(item, "participants") or [])
            if labels.get(str(ref))
        ]
        involved = [
            labels.get(str(ref)) for ref in (_get(item, "objects") or []) if labels.get(str(ref))
        ]
        if participants:
            text += "，参与者：" + "、".join(_unique(participants))
        if involved:
            text += "，涉及：" + "、".join(_unique(involved))
        activity_parts.append(text)
    if activity_parts:
        docs.append(
            SemanticDocument(
                facet="activity",
                document_key="activities",
                content="；".join(_unique(activity_parts)),
                evidence_refs=tuple(
                    {
                        "type": "activities",
                        "index": index,
                        "ref_id": _get(item, "id"),
                        "concept": _text(_get(item, "concept")),
                    }
                    for index, item in enumerate(activities)
                ),
                source_kind=SOURCE_KIND_V3,
            )
        )

    # object — concepts with their own attributes
    object_parts: List[str] = []
    for item in objects:
        label = labels.get(str(_get(item, "id"))) or _text(_get(item, "concept"))
        if not label:
            continue
        attributes_text = _attributes_text(_get(item, "attributes") or [])
        object_parts.append(f"{label}（{attributes_text}）" if attributes_text else label)
    if object_parts:
        docs.append(
            SemanticDocument(
                facet="object",
                document_key="objects",
                content="、".join(_unique(object_parts)),
                evidence_refs=tuple(
                    {
                        "type": "objects",
                        "index": index,
                        "ref_id": _get(item, "id"),
                        "concept": _text(_get(item, "concept")),
                    }
                    for index, item in enumerate(objects)
                ),
                source_kind=SOURCE_KIND_V3,
            )
        )

    # attribute — bound to the object that carries it
    attribute_parts: List[str] = []
    attribute_refs: List[Dict[str, Any]] = []
    for item in objects:
        label = labels.get(str(_get(item, "id"))) or _text(_get(item, "concept"))
        for attribute in _positive(_get(item, "attributes") or []):
            name = _text(_get(attribute, "name"))
            value = _text(_get(attribute, "value"))
            if label and name and value:
                attribute_parts.append(f"{label}的{name}是{value}")
                attribute_refs.append(
                    {
                        "type": "objects.attributes",
                        "ref_id": _get(item, "id"),
                        "name": name,
                        "value": value,
                    }
                )
    for item in visual_attributes:
        concept = _text(_get(item, "concept"))
        if concept:
            attribute_parts.append(_with_description(concept, _text(_get(item, "description"))))
            attribute_refs.append({"type": "visual_attributes", "concept": concept})
    if attribute_parts:
        docs.append(
            SemanticDocument(
                facet="attribute",
                document_key="attributes",
                content="；".join(_unique(attribute_parts)),
                evidence_refs=tuple(attribute_refs),
                source_kind=SOURCE_KIND_V3,
            )
        )

    # relation — subject predicate object, using neutral labels
    relation_parts: List[str] = []
    for item in relations:
        subject = labels.get(str(_get(item, "subject"))) or str(_get(item, "subject"))
        target = labels.get(str(_get(item, "object"))) or str(_get(item, "object"))
        predicate = _text(_get(item, "predicate"))
        if predicate:
            relation_parts.append(f"{subject}{predicate}{target}")
    if relation_parts:
        docs.append(
            SemanticDocument(
                facet="relation",
                document_key="relations",
                content="；".join(_unique(relation_parts)),
                evidence_refs=tuple(
                    {
                        "type": "relations",
                        "index": index,
                        "subject": _get(item, "subject"),
                        "predicate": _get(item, "predicate"),
                        "object": _get(item, "object"),
                    }
                    for index, item in enumerate(relations)
                ),
                source_kind=SOURCE_KIND_V3,
            )
        )

    # emotion — atmosphere concepts, deduplicated from global
    if atmosphere:
        emotion_parts = [
            _with_description(_text(_get(item, "concept")), _text(_get(item, "description")))
            for item in atmosphere
            if _text(_get(item, "concept"))
        ]
        if emotion_parts:
            docs.append(
                SemanticDocument(
                    facet="emotion",
                    document_key="emotion",
                    content="；".join(_unique(emotion_parts)),
                    evidence_refs=tuple(
                        {"type": "atmosphere", "index": index} for index in range(len(atmosphere))
                    ),
                    source_kind=SOURCE_KIND_V3,
                )
            )

    # composition — shot type and framing description
    comp = data.get("composition") or {}
    comp_parts = _unique([_text(comp.get("shot_type")), _text(comp.get("description"))])
    comp_text = "；".join(p for p in comp_parts if p)
    if comp_text:
        docs.append(
            SemanticDocument(
                facet="composition",
                document_key="composition",
                content=comp_text,
                evidence_refs=({"type": "composition"},),
                source_kind=SOURCE_KIND_V3,
            )
        )

    # ocr — text only; vector retrieval keeps using photo_embeddings.ocr_embedding
    ocr = data.get("ocr") or {}
    ocr_texts = _unique(
        [_text(_get(item, "text")) for item in _items(ocr, "items") if _embeddable(item)]
    )
    if ocr_texts and str(ocr.get("status") or "observed") == "observed":
        docs.append(
            SemanticDocument(
                facet="ocr",
                document_key="ocr",
                content="\n".join(ocr_texts),
                evidence_refs=tuple({"type": "ocr", "index": index} for index in range(len(ocr_texts))),
                source_kind=SOURCE_KIND_V3,
            )
        )

    return docs


def _clean_tags(values: Optional[Iterable[Any]]) -> List[str]:
    if not values:
        return []
    return _unique([_text(value) for value in values])


def build_documents_from_legacy_analysis(
    *,
    caption: Optional[str],
    scene_tags: Optional[Sequence[Any]],
    object_tags: Optional[Sequence[Any]],
    activity_tags: Optional[Sequence[Any]],
    ocr_text: Optional[str],
) -> List[SemanticDocument]:
    """Stage A projection of an existing tag analysis into facet documents.

    Only evidence the legacy analysis really holds is used. Attributes and
    relations are not derived — they are unknown for legacy photos.
    """
    docs: List[SemanticDocument] = []
    caption_text = _text(caption)
    if caption_text:
        docs.append(
            SemanticDocument(
                facet="global",
                document_key="caption",
                content=caption_text,
                evidence_refs=({"type": "caption"},),
                source_kind=SOURCE_KIND_LEGACY,
            )
        )
    columns = (
        ("scene", scene_tags),
        ("activity", activity_tags),
        ("object", object_tags),
    )
    for facet, values in columns:
        tags = _clean_tags(values)
        if not tags:
            continue
        docs.append(
            SemanticDocument(
                facet=facet,
                document_key=f"legacy:{LEGACY_FACET_COLUMNS[facet]}",
                content="、".join(tags),
                evidence_refs=tuple(
                    {"type": LEGACY_FACET_COLUMNS[facet], "value": tag} for tag in tags
                ),
                source_kind=SOURCE_KIND_LEGACY,
            )
        )
    ocr_lines = [line.strip() for line in str(ocr_text or "").splitlines() if line.strip()]
    if ocr_lines:
        docs.append(
            SemanticDocument(
                facet="ocr",
                document_key="legacy:ocr_text",
                content="\n".join(ocr_lines),
                evidence_refs=({"type": "ocr_text"},),
                source_kind=SOURCE_KIND_LEGACY,
            )
        )
    return docs


def build_documents_for_analysis(analysis: Any) -> List[SemanticDocument]:
    """Dispatch on the analysis schema: V3 payload, or the legacy projection."""
    payload = getattr(analysis, "semantic_payload", None)
    schema_version = str(getattr(analysis, "schema_version", None) or LEGACY_SCHEMA_VERSION)
    if payload and schema_version != LEGACY_SCHEMA_VERSION:
        return build_documents_from_payload(payload)
    return build_documents_from_legacy_analysis(
        caption=getattr(analysis, "caption", None),
        scene_tags=getattr(analysis, "scene_tags", None),
        object_tags=getattr(analysis, "object_tags", None),
        activity_tags=getattr(analysis, "activity_tags", None),
        ocr_text=getattr(analysis, "ocr_text", None),
    )


def missing_facets(documents: Sequence[SemanticDocument]) -> List[str]:
    """Facets a photo has no document for, in a stable order.

    Absence is *unknown*, never absence of the thing: a legacy analysis never
    produces attribute/relation documents, and a V3 analysis only produces a
    facet when the model reported evidence for it.
    """
    present = {doc.facet for doc in documents}
    return [facet for facet in ALL_DOCUMENT_FACETS if facet not in present]
