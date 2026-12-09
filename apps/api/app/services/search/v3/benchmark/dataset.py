"""Benchmark dataset models and loaders.

Three datasets are foreseen (plan 三.3.1): a deterministic synthetic set, an
annotated real-photo set, and a holdout query set that never takes part in
prompt design or tuning. Only fixtures that exist are loaded; anything that
needs live data or a live model is reported as NOT RUN, never mocked.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..contracts import normalise_expression_raw

#: ``apps/api/tests/fixtures/search_benchmark`` in this repository layout.
FIXTURES_DIR = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "search_benchmark"

MIN_HOLDOUT_SHARE = 1.0 / 3.0

EVIDENCE_STATUSES = ("matched", "contradicted", "uncertain", "unknown")


class BenchmarkQuery(BaseModel):
    """One annotated query. Expectations are normalised condition keys.

    Expected condition keys:
      capture_time | camera_make | camera_model | media_type | has_gps | people_count
      person:<name> | person:self | place:<name>
      <concept> or <facet>:<concept>      (semantic condition)
      text:<words> | ocr:<words>
      relation                            (any relation condition)
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query_id: str
    query: str = Field(min_length=1)
    expected_conditions: List[str] = Field(min_length=1)
    expected_logic: Union[str, dict] = "AND"
    expected_preferences: List[str] = []
    #: Conditions that are legitimate whether or not the planner emits them
    #: (e.g. a relation for "一起", a second time condition for "2020年春天").
    #: They never count as missed or as invented conditions.
    optional_conditions: List[str] = []
    capability: str = ""
    split: Literal["dev", "holdout"] = "dev"
    relevant_photo_ids: List[str] = []
    partial_match_photo_ids: List[str] = []
    excluded_photo_ids: List[str] = []
    relevance_labels: Dict[str, int] = {}
    note: str = ""

    def expected_expression(self) -> Dict[str, Any]:
        """Raw expression tree over the expected condition keys."""
        logic = self.expected_logic
        if isinstance(logic, str):
            logic = {"op": logic, "children": self.expected_conditions}
        return normalise_expression_raw(logic)

    def resolved_groups(self) -> Dict[str, List[str]]:
        matched = list(self.relevant_photo_ids)
        partial = list(self.partial_match_photo_ids)
        excluded = list(self.excluded_photo_ids)
        if not (matched or partial or excluded):
            for photo_id, grade in self.relevance_labels.items():
                (matched if grade >= 2 else partial if grade == 1 else excluded).append(photo_id)
        return {"matched": matched, "partial_match": partial, "excluded": excluded}


class BenchmarkQuerySet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    version: str
    description: str = ""
    timezone: str = "Asia/Shanghai"
    #: Reference "now" for relative time expressions, ISO 8601.
    now: str
    queries: List[BenchmarkQuery] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> "BenchmarkQuerySet":
        ids = [query.query_id for query in self.queries]
        if len(ids) != len(set(ids)):
            raise ValueError("query_id values must be unique")
        texts = [query.query for query in self.queries]
        if len(texts) != len(set(texts)):
            raise ValueError("query text must be unique")
        holdout = sum(1 for query in self.queries if query.split == "holdout")
        if holdout / len(self.queries) < MIN_HOLDOUT_SHARE - 1e-9:
            raise ValueError(
                f"at least {MIN_HOLDOUT_SHARE:.0%} of the queries must be holdout "
                f"(found {holdout}/{len(self.queries)})"
            )
        for query in self.queries:
            _validate_expression_references(query)
            _validate_labels(query)
        return self

    def reference_now(self) -> datetime:
        return datetime.fromisoformat(self.now)

    def of_split(self, split: str) -> List[BenchmarkQuery]:
        return [query for query in self.queries if query.split == split]

    def by_capability(self) -> Dict[str, List[BenchmarkQuery]]:
        grouped: Dict[str, List[BenchmarkQuery]] = {}
        for query in self.queries:
            grouped.setdefault(query.capability or "uncategorised", []).append(query)
        return grouped


def _validate_expression_references(query: BenchmarkQuery) -> None:
    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            raise ValueError(f"{query.query_id}: expected_logic must contain objects or keys")
        op = str(node.get("op") or "").lower()
        if op == "ref":
            return
        children = [node["child"]] if node.get("child") is not None else list(node.get("children") or [])
        if not children:
            raise ValueError(f"{query.query_id}: expected_logic node {op!r} has no operands")
        for child in children:
            walk(child)

    try:
        tree = query.expected_expression()
    except ValueError as exc:
        raise ValueError(f"{query.query_id}: {exc}") from exc
    walk(tree)


def _validate_labels(query: BenchmarkQuery) -> None:
    if query.relevance_labels and (
        query.relevant_photo_ids or query.partial_match_photo_ids or query.excluded_photo_ids
    ):
        groups = query.resolved_groups()
        for photo_id, grade in query.relevance_labels.items():
            expected_list = "matched" if grade >= 2 else "partial_match" if grade == 1 else "excluded"
            where = [name for name, ids in groups.items() if photo_id in ids]
            if where != [expected_list]:
                raise ValueError(
                    f"{query.query_id}: photo {photo_id} has label {grade} but is in {where or 'no group'}"
                )
    for grade in query.relevance_labels.values():
        if grade not in (0, 1, 2, 3):
            raise ValueError(f"{query.query_id}: relevance label {grade} is not in 0..3")


# ── Synthetic photos (core composite case) ──────────────────────────────────
class SyntheticPhoto(BaseModel):
    """A synthetic photo with explicit, human-authored evidence per condition.

    ``evidence`` maps a condition role (``time``, ``person:<name>``, ``scene``,
    ``activity``, ``relation`` ...) to ``{"status": ..., "sources": [...]}``.
    Relation evidence only ever comes from this fixture; it is never inferred
    from the mere presence of the arguments.
    """

    model_config = ConfigDict(extra="forbid")

    photo_id: str
    taken_at: Optional[str] = None
    taken_at_source: str = "exif"
    camera_make: Optional[str] = None
    people: List[str] = []
    ai: Dict[str, Any] = {}
    evidence: Dict[str, Dict[str, Any]] = {}
    note: str = ""


class CoreCompositeCase(BaseModel):
    """The plan 四.4.1 case: one query, six photos, three expected groups."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    query: str
    now: str
    timezone: str = "Asia/Shanghai"
    self_person_id: str
    expected_conditions: List[str]
    expected_logic: Union[str, dict] = "AND"
    persons: List[Dict[str, str]]
    photos: List[SyntheticPhoto]
    expected_groups: Dict[str, List[str]]

    @model_validator(mode="after")
    def _check(self) -> "CoreCompositeCase":
        photo_ids = [photo.photo_id for photo in self.photos]
        if len(photo_ids) != len(set(photo_ids)):
            raise ValueError("photo_id values must be unique")
        grouped = [pid for ids in self.expected_groups.values() for pid in ids]
        if sorted(grouped) != sorted(photo_ids):
            raise ValueError("every photo must be in exactly one expected group")
        for photo in self.photos:
            for role, evidence in photo.evidence.items():
                if evidence.get("status") not in EVIDENCE_STATUSES:
                    raise ValueError(
                        f"{photo.photo_id}: evidence {role!r} status must be one of {EVIDENCE_STATUSES}"
                    )
        return self

    def reference_now(self) -> datetime:
        return datetime.fromisoformat(self.now)


def _read(path: Optional[Union[str, Path]]) -> Path:
    resolved = Path(path) if path is not None else None
    if resolved is None:
        raise ValueError("a fixture path is required")
    if not resolved.is_file():
        raise FileNotFoundError(str(resolved))
    return resolved


def _load_json(path: Union[str, Path]) -> Dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: fixture must contain a JSON object")
    return data


def load_query_set(path: Optional[Union[str, Path]] = None) -> BenchmarkQuerySet:
    return BenchmarkQuerySet.model_validate(_load_json(_read(path or FIXTURES_DIR / "queries.json")))


def load_core_composite_case(path: Optional[Union[str, Path]] = None) -> CoreCompositeCase:
    return CoreCompositeCase.model_validate(
        _load_json(_read(path or FIXTURES_DIR / "core_composite_case.json"))
    )
