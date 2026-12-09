"""PhotoUnderstanding V3 data contract.

One photo is described as structured, open-vocabulary visual evidence. The
contract is versioned independently of the legacy tag schema and is validated
strictly: an output that does not satisfy it is *not* a V3 analysis.

Design rules (Photo Understanding & Semantic Index V3, Phase 1):

* Concepts are free natural language — there is no closed tag dictionary.
* Objects have local ids so different people/things stay distinguishable.
* Activities, attributes and relations reference objects; every reference is
  validated.
* ``observed`` / ``inferred`` / ``uncertain`` / ``not_detected`` /
  ``not_analyzed`` are kept apart. An unknown people count is ``null``, never 0.
* The model must not guess identity, capture time or GPS. Such keys are
  rejected, and only validated fields can ever reach storage.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PHOTO_UNDERSTANDING_SCHEMA_VERSION = "3.0"
#: Marker stored for analyses produced by the legacy tag prompt/parser.
LEGACY_SCHEMA_VERSION = "legacy"
CONTRACT_SCHEMA_VERSION = "3.0.0"

#: Local ids are unique inside one payload only.
LOCAL_ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,15}$"

# ── Resource limits ──────────────────────────────────────────────────────────
# Bounds keep the model focused on evidence instead of volume, and keep one
# payload small enough for a local vision model to finish inside its budget.
MAX_CAPTION_LENGTH = 2000
MAX_CONCEPT_LENGTH = 64
MAX_DESCRIPTION_LENGTH = 600
MAX_SCENES = 12
MAX_OBJECTS = 24
MAX_ACTIVITIES = 16
MAX_RELATIONS = 32
MAX_ATTRIBUTES_PER_OBJECT = 12
MAX_VISUAL_ATTRIBUTES = 12
MAX_ATMOSPHERE = 8
MAX_OCR_ITEMS = 64
MAX_LOCATION_CLUES = 12
MAX_PEOPLE_COUNT = 10000

EvidenceStatus = Literal["observed", "inferred", "uncertain", "not_detected", "not_analyzed"]
CountStatus = Literal["observed", "inferred", "uncertain", "not_analyzed"]
ObjectKind = Literal["person", "animal", "vehicle", "building", "other"]

#: Statuses that describe something the model believes is present in the image.
POSITIVE_STATUSES: Tuple[str, ...] = ("observed", "inferred", "uncertain")
#: Statuses strong enough to be embedded as facet evidence.
EMBEDDABLE_STATUSES: Tuple[str, ...] = ("observed", "inferred")

#: Keys a vision model must never fill in: identity is owned by face
#: recognition, time/GPS by EXIF and geocoding.
_IDENTITY_KEYS = frozenset(
    {"name", "person_name", "full_name", "real_name", "identity", "display_name", "who"}
)
_NON_VISUAL_FACT_KEYS = frozenset(
    {
        "taken_at",
        "capture_time",
        "datetime",
        "date",
        "timestamp",
        "gps",
        "gps_latitude",
        "gps_longitude",
        "latitude",
        "longitude",
        "altitude",
        "exif",
        "file_name",
        "filename",
        "file_path",
        "folder_path",
        "path",
    }
)
_SCOPED_LISTS = (
    "scenes",
    "objects",
    "activities",
    "relations",
    "visual_attributes",
    "atmosphere",
    "location_clues",
)
_LIST_FIELDS = _SCOPED_LISTS
_DICT_FIELDS = ("composition", "people", "ocr", "quality")

#: Fallback used only when the model omits ``objects[].kind``. It decides
#: whether an object *is* a human, not what the object means.
_PERSON_CONCEPTS = frozenset(
    {
        "人",
        "人物",
        "人们",
        "成人",
        "男人",
        "女人",
        "男性",
        "女性",
        "老人",
        "儿童",
        "孩子",
        "小孩",
        "婴儿",
        "男孩",
        "女孩",
        "person",
        "people",
        "man",
        "woman",
        "adult",
        "child",
        "boy",
        "girl",
        "baby",
        "toddler",
    }
)


class ContractViolation(ValueError):
    """A payload claims something the contract forbids (identity, facts)."""

    def __init__(self, message: str, *, code: str, path: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.path = path


def _coerce_confidence(value: Any) -> Optional[float]:
    """Accept 0.93, "0.93", "93%" or 93 (read as a percentage)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        percent = text.endswith("%")
        try:
            number = float(text[:-1] if percent else text)
        except ValueError as exc:
            raise ValueError(f"confidence must be a number, got {value!r}") from exc
        if percent:
            number /= 100.0
    else:
        raise ValueError(f"confidence must be a number, got {value!r}")
    if 1.0 < number <= 100.0:
        number /= 100.0
    return number


def _coerce_visible_count(value: Any) -> Optional[int]:
    """Accept an integer; explicit "unknown" spellings become ``None``."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("people.visible_count must be an integer or null")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and float(value).is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("", "unknown", "null", "none", "n/a", "not_analyzed", "unclear", "无法判断", "未知"):
            return None
        if text.isdigit():
            return int(text)
    raise ValueError(f"people.visible_count must be an integer or null, got {value!r}")


def _normalize_local_id(value: Any, prefix: str) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return f"{prefix}{value}"
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return f"{prefix}{text}"
        return text
    return value


def _normalize_local_ids(data: Dict[str, Any]) -> None:
    """Let ``"id": 1`` mean ``o1`` / ``a1`` for small models; keep refs in sync."""
    objects = data.get("objects")
    if isinstance(objects, list):
        for item in objects:
            if isinstance(item, dict) and "id" in item:
                item["id"] = _normalize_local_id(item["id"], "o")
    activities = data.get("activities")
    if isinstance(activities, list):
        for item in activities:
            if not isinstance(item, dict):
                continue
            if "id" in item:
                item["id"] = _normalize_local_id(item["id"], "a")
            for role in ("participants", "objects"):
                values = item.get(role)
                if isinstance(values, list):
                    item[role] = [_normalize_local_id(value, "o") for value in values]
                elif isinstance(values, (str, int)):
                    item[role] = [_normalize_local_id(values, "o")]
    relations = data.get("relations")
    if isinstance(relations, list):
        for item in relations:
            if isinstance(item, dict):
                for role in ("subject", "object"):
                    if role in item:
                        item[role] = _normalize_local_id(item[role], "o")


def reject_non_visual_claims(data: Dict[str, Any]) -> None:
    """Reject identity guesses and non-visual facts inside evidence items.

    Unknown keys are otherwise ignored by the contract; these are refused
    explicitly so a model that breaks the rule is visible instead of silent.
    """
    if not isinstance(data, dict):
        return
    violations: List[str] = []
    codes: List[str] = []
    for list_name in _SCOPED_LISTS:
        items = data.get(list_name)
        if not isinstance(items, list):
            continue
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            for key in sorted(_IDENTITY_KEYS.intersection(item)):
                violations.append(f"{list_name}[{index}].{key}")
                codes.append("identity_guess")
            for key in sorted(_NON_VISUAL_FACT_KEYS.intersection(item)):
                violations.append(f"{list_name}[{index}].{key}")
                codes.append("non_visual_fact")
    if violations:
        code = codes[0] if len(set(codes)) == 1 else "non_visual_claim"
        kind = "identity" if code == "identity_guess" else "non-visual fact"
        raise ContractViolation(
            f"PhotoUnderstanding must not claim {kind} fields: {', '.join(violations)}",
            code=code,
            path=violations[0],
        )


class _ContractModel(BaseModel):
    """Unknown keys are dropped; known keys are validated."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class _Evidence(_ContractModel):
    """Base for every piece of evidence: optional confidence + explicit status."""

    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    status: EvidenceStatus = "observed"

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence_field(cls, value: Any) -> Optional[float]:
        return _coerce_confidence(value)


class Region(_ContractModel):
    """Normalized bounding box of an object inside the analyzed image."""

    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _inside_image(self) -> "Region":
        if self.x + self.width > 1.001 or self.y + self.height > 1.001:
            raise ValueError("region exceeds the image bounds (x + width / y + height must be <= 1)")
        return self


class SceneEvidence(_Evidence):
    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)


class ObjectAttribute(_Evidence):
    """A visible attribute of exactly one object."""

    name: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    value: str = Field(min_length=1, max_length=128)


class ObjectEvidence(_Evidence):
    id: str = Field(pattern=LOCAL_ID_PATTERN)
    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    kind: Optional[ObjectKind] = None
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)
    attributes: List[ObjectAttribute] = Field(default_factory=list, max_length=MAX_ATTRIBUTES_PER_OBJECT)
    region: Optional[Region] = None


class ActivityEvidence(_Evidence):
    #: Optional: a model may list a checked-but-absent activity without an id.
    id: Optional[str] = Field(default=None, pattern=LOCAL_ID_PATTERN)
    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)
    participants: List[str] = Field(default_factory=list, max_length=MAX_OBJECTS)
    objects: List[str] = Field(default_factory=list, max_length=MAX_OBJECTS)


class RelationEvidence(_Evidence):
    subject: str = Field(min_length=1, max_length=32)
    predicate: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    object: str = Field(min_length=1, max_length=32)
    evidence: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)


class VisualAttributeEvidence(_Evidence):
    """Scene-level visual attribute: weather, light, season cues, colour mood."""

    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)


class AtmosphereEvidence(_Evidence):
    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)


class LocationClueEvidence(_Evidence):
    """A visible landmark/sign clue — never a confirmed geographic address."""

    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    evidence: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)


class CompositionInfo(_ContractModel):
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)
    shot_type: Optional[str] = Field(default=None, min_length=1, max_length=MAX_CONCEPT_LENGTH)


class PeopleInfo(_ContractModel):
    """Visible people count with an explicit status. Unknown is ``null``."""

    visible_count: Optional[int] = Field(default=None, ge=0, le=MAX_PEOPLE_COUNT)
    count_status: CountStatus = "not_analyzed"

    @field_validator("visible_count", mode="before")
    @classmethod
    def _coerce_count_field(cls, value: Any) -> Optional[int]:
        return _coerce_visible_count(value)

    @model_validator(mode="after")
    def _status_consistent(self) -> "PeopleInfo":
        if self.count_status == "observed" and self.visible_count is None:
            raise ValueError("people.visible_count is required when people.count_status is 'observed'")
        if self.visible_count is not None and self.count_status == "not_analyzed":
            # A count without a stated status is reported, not verified.
            self.count_status = "uncertain"
        return self


class OCRItem(_ContractModel):
    text: str = Field(min_length=1, max_length=500)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    status: EvidenceStatus = "observed"

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence_field(cls, value: Any) -> Optional[float]:
        return _coerce_confidence(value)


class OCRInfo(_ContractModel):
    status: Literal["observed", "not_detected", "uncertain", "not_analyzed"] = "not_analyzed"
    items: List[OCRItem] = Field(default_factory=list, max_length=MAX_OCR_ITEMS)

    @field_validator("items", mode="before")
    @classmethod
    def _drop_blank_items(cls, value: Any) -> Any:
        # An empty OCR line carries no evidence; drop it instead of failing the
        # whole analysis over a blank string.
        if not isinstance(value, list):
            return value
        kept = []
        for item in value:
            if isinstance(item, dict) and not str(item.get("text") or "").strip():
                continue
            kept.append(item)
        return kept

    @model_validator(mode="after")
    def _items_imply_observed(self) -> "OCRInfo":
        if self.items and self.status in ("not_detected", "not_analyzed"):
            self.status = "observed"
        return self


class QualityInfo(_ContractModel):
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LENGTH)
    tags: List[str] = Field(default_factory=list, max_length=12)
    limitations: List[str] = Field(default_factory=list, max_length=12)


class PhotoUnderstandingV3(_ContractModel):
    """Validated visual evidence for one photo."""

    schema_version: str = PHOTO_UNDERSTANDING_SCHEMA_VERSION
    caption: str = Field(min_length=1, max_length=MAX_CAPTION_LENGTH)
    scenes: List[SceneEvidence] = Field(default_factory=list, max_length=MAX_SCENES)
    objects: List[ObjectEvidence] = Field(default_factory=list, max_length=MAX_OBJECTS)
    activities: List[ActivityEvidence] = Field(default_factory=list, max_length=MAX_ACTIVITIES)
    relations: List[RelationEvidence] = Field(default_factory=list, max_length=MAX_RELATIONS)
    visual_attributes: List[VisualAttributeEvidence] = Field(
        default_factory=list, max_length=MAX_VISUAL_ATTRIBUTES
    )
    atmosphere: List[AtmosphereEvidence] = Field(default_factory=list, max_length=MAX_ATMOSPHERE)
    composition: CompositionInfo = Field(default_factory=CompositionInfo)
    people: PeopleInfo = Field(default_factory=PeopleInfo)
    ocr: OCRInfo = Field(default_factory=OCRInfo)
    location_clues: List[LocationClueEvidence] = Field(
        default_factory=list, max_length=MAX_LOCATION_CLUES
    )
    quality: QualityInfo = Field(default_factory=QualityInfo)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        version = str(data.get("schema_version") or PHOTO_UNDERSTANDING_SCHEMA_VERSION)
        version = version.strip().lower()
        aliases = {"3": "3.0", "v3": "3.0", "v3.0": "3.0", "3.0.0": "3.0"}
        data["schema_version"] = aliases.get(version, version)
        for field_name in _LIST_FIELDS:
            if data.get(field_name) is None:
                data[field_name] = []
        for field_name in _DICT_FIELDS:
            if data.get(field_name) is None:
                data[field_name] = {}
        _normalize_local_ids(data)
        return data

    @model_validator(mode="after")
    def _validate_references(self) -> "PhotoUnderstandingV3":
        if self.schema_version != PHOTO_UNDERSTANDING_SCHEMA_VERSION:
            raise ValueError(
                "schema_version must be "
                f"'{PHOTO_UNDERSTANDING_SCHEMA_VERSION}', got '{self.schema_version}'"
            )
        object_ids = [item.id for item in self.objects]
        duplicates = sorted({item for item in object_ids if object_ids.count(item) > 1})
        if duplicates:
            raise ValueError(f"duplicate object id(s): {', '.join(duplicates)}")
        known = set(object_ids)
        activity_ids = [item.id for item in self.activities if item.id is not None]
        activity_duplicates = sorted(
            {item for item in activity_ids if activity_ids.count(item) > 1}
        )
        if activity_duplicates:
            raise ValueError(f"duplicate activity id(s): {', '.join(activity_duplicates)}")
        for activity in self.activities:
            for role in ("participants", "objects"):
                unknown = sorted(set(getattr(activity, role)) - known)
                if unknown:
                    raise ValueError(
                        f"activity '{activity.id}' {role} reference unknown object id(s): "
                        f"{', '.join(unknown)}"
                    )
        for relation in self.relations:
            for role in ("subject", "object"):
                value = getattr(relation, role)
                if value not in known:
                    raise ValueError(
                        f"relation '{relation.subject} {relation.predicate} {relation.object}' "
                        f"{role} references unknown object id '{value}'"
                    )
        return self

    # ── Derived views ────────────────────────────────────────────────────────

    def completeness(self) -> Dict[str, Dict[str, Any]]:
        """Per-dimension coverage computed by the program, never by the model."""
        result: Dict[str, Dict[str, Any]] = {}
        for field_name in _SCOPED_LISTS:
            result[field_name] = _dimension_status(getattr(self, field_name))
        people_status = self.people.count_status
        result["people"] = {
            "count": self.people.visible_count,
            "status": people_status,
        }
        result["ocr"] = {"count": len(self.ocr.items), "status": self.ocr.status}
        return result

    def to_storage_payload(self) -> Dict[str, Any]:
        """JSON-safe payload containing contract fields only."""
        return self.model_dump(mode="json")


def _dimension_status(items: List[Any]) -> Dict[str, Any]:
    statuses = [str(getattr(item, "status", "") or "") for item in items]
    if any(status in ("observed", "inferred") for status in statuses):
        status = "observed"
    elif any(status == "uncertain" for status in statuses):
        status = "uncertain"
    elif statuses and all(status == "not_detected" for status in statuses):
        status = "not_detected"
    else:
        # An empty list without an explicit statement is unknown, not "absent".
        status = "not_analyzed"
    return {"count": len(items), "status": status}


def normalize_concept(text: str) -> str:
    """Normalization used for exact/containment concept matching (no synonyms)."""
    normalized = []
    for char in str(text or "").strip().lower():
        code = ord(char)
        if char.isspace():
            continue
        # Full-width ASCII → half-width, drop punctuation.
        if 0xFF01 <= code <= 0xFF5E:
            char = chr(code - 0xFEE0)
        if char.isalnum():
            normalized.append(char)
    return "".join(normalized)


def is_person_object(item: Any) -> bool:
    """True when an object denotes a human (explicit ``kind`` or plain wording)."""
    kind = str(getattr(item, "kind", None) or (item.get("kind") if isinstance(item, dict) else "") or "")
    if kind:
        return kind == "person"
    concept = getattr(item, "concept", None) if not isinstance(item, dict) else item.get("concept")
    return normalize_concept(str(concept or "")) in _PERSON_CONCEPTS


def person_objects(payload: Any) -> List[Any]:
    """Person-class objects of a payload (model instance or stored dict)."""
    if isinstance(payload, PhotoUnderstandingV3):
        return [item for item in payload.objects if is_person_object(item)]
    if isinstance(payload, dict):
        return [item for item in payload.get("objects") or [] if is_person_object(item)]
    return []


def contract_json_schema() -> Dict[str, Any]:
    """JSON Schema of the contract; injected into prompts by the program."""
    schema = PhotoUnderstandingV3.model_json_schema()
    schema["title"] = "PhotoUnderstandingV3"
    return schema
