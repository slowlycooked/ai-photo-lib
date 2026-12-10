"""Regression tests for the V3 condition-tree planning path."""
from dataclasses import dataclass, field

import pytest
from pydantic import ValidationError

from app.services.search.query_planner.plan_v3 import (
    LogicNode,
    QueryPlanV3,
    SemanticCondition,
    TextCondition,
    to_plan_clauses,
)
from app.services.search.query_planner.tristate import evaluate_logic_node
from app.services.search.query_planner.upgrade_v3 import upgrade_plan_to_v3
from app.services.search.semantic_evidence_stage import run_semantic_condition_stage


def _plan(**overrides) -> QueryPlanV3:
    conditions = [
        SemanticCondition(id="cs1", kind="semantic", concept="海边", facet="scene",
                          retrieval_queries=["海边", "beach"]),
        SemanticCondition(id="cs2", kind="semantic", concept="日落", facet="scene",
                          retrieval_queries=["日落", "sunset"]),
        TextCondition(id="ct1", kind="text", text="冲浪板", target="any"),
    ]
    base = dict(
        conditions=conditions,
        required=LogicNode(and_=[
            LogicNode(ref="cs1"),
            LogicNode(ref="cs2"),
        ]),
        preferred=LogicNode(ref="ct1"),
    )
    base.update(overrides)
    return QueryPlanV3(**base)


class TestPlanV3Schema:
    def test_valid_plan_roundtrip(self):
        plan = _plan()
        assert set(plan.condition_ids) == {"cs1", "cs2", "ct1"}
        assert set(plan.required_ids()) == {"cs1", "cs2"}
        assert set(plan.preferred_ids()) == {"ct1"}

    def test_unknown_ref_rejected(self):
        with pytest.raises(ValidationError):
            _plan(required=LogicNode(ref="cnope"))

    def test_and_requires_two_children(self):
        with pytest.raises(ValidationError):
            LogicNode(and_=[LogicNode(ref="cs1")])

    def test_empty_node_rejected(self):
        with pytest.raises(ValidationError):
            LogicNode()  # no field set

    def test_to_plan_clauses_split(self):
        clauses = to_plan_clauses(_plan())
        sem_ids = {c.condition_id for c in clauses.semantic}
        text_ids = {c.condition_id for c in clauses.text}
        assert sem_ids == {"cs1", "cs2"}
        assert text_ids == {"ct1"}


class TestTristate:
    def test_and_all_matched(self):
        node = LogicNode(and_=[LogicNode(ref="a"), LogicNode(ref="b")])
        result = evaluate_logic_node(node, {"a": "matched", "b": "matched"})
        assert result.value == "matched"
        assert set(result.matched_refs) == {"a", "b"}

    def test_and_unknown_when_any_unknown(self):
        node = LogicNode(and_=[LogicNode(ref="a"), LogicNode(ref="b")])
        result = evaluate_logic_node(node, {"a": "matched", "b": "unknown"})
        assert result.value == "unknown"
        assert "b" in result.unknown_refs

    def test_and_contradicted_dominates_unknown(self):
        node = LogicNode(and_=[LogicNode(ref="a"), LogicNode(ref="b")])
        result = evaluate_logic_node(node, {"a": "contradicted", "b": "unknown"})
        assert result.value == "contradicted"

    def test_or_matched_when_any_matched(self):
        node = LogicNode(or_=[LogicNode(ref="a"), LogicNode(ref="b")])
        result = evaluate_logic_node(node, {"a": "unknown", "b": "matched"})
        assert result.value == "matched"

    def test_not_inverts_matched(self):
        node = LogicNode(not_=LogicNode(ref="a"))
        result = evaluate_logic_node(node, {"a": "matched"})
        assert result.value == "contradicted"
        result2 = evaluate_logic_node(node, {"a": "unknown"})
        assert result2.value == "unknown"


@dataclass
class FakeV2Plan:
    original_query: str = "海边日落的冲浪板"
    semantic_plan: dict = field(default_factory=lambda: {
        "concepts": ["海边", "日落"],
        "queries": [],
    })
    visual_plan: dict = field(default_factory=lambda: {
        "objects": ["冲浪板"],
    })
    lexical_plan: dict = field(default_factory=dict)
    unresolved_entities: dict = field(default_factory=dict)
    filter_clauses: list = field(default_factory=list)
    confidence: float = 0.85


class TestUpgradeV3:
    def test_upgrade_maps_concepts_and_visual(self):
        v3 = upgrade_plan_to_v3("海边日落的冲浪板", FakeV2Plan())
        ids = set(v3.condition_ids)
        assert len(ids & {"cs1", "cs2", "ce1", "ct1", "cv1"}) >= 2
        assert v3.required is not None

    def test_upgrade_idempotent_fields(self):
        v3 = upgrade_plan_to_v3("海边", FakeV2Plan(original_query="海边"))
        clauses = to_plan_clauses(v3)
        assert clauses.semantic or clauses.entity


class TestStageSkips:
    def test_no_project_skips(self):
        result = run_semantic_condition_stage(None, [], query_plan=FakeV2Plan(), project_id=None)
        assert result.skipped_reason == "no project_id"

    def test_no_candidates_skips(self):
        result = run_semantic_condition_stage(None, [], query_plan=FakeV2Plan(), project_id=1)
        assert result.skipped_reason == "no candidates"
