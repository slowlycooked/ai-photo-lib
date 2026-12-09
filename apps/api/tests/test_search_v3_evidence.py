"""Evidence engine: three-valued logic, result groups and the core composite case."""
from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Dict, Optional

import pytest

from app.photo_understanding.evidence import (
    CONTRADICTED,
    MATCHED,
    UNCERTAIN,
    UNKNOWN,
    ConditionEvidence,
    EvidenceSource,
    unknown_evidence,
)
from app.services.search.v3.evidence import (
    GROUP_EXCLUDED,
    GROUP_MATCHED,
    GROUP_PARTIAL,
    PartialMatchPolicy,
    evaluate_expression,
    leaf_outcomes,
    summarize_evaluations,
    tri_state,
)
from app.services.search.v3.evidence.evaluator import evaluate_candidates, evaluate_photo
from app.services.search.v3.plan_validator import parse_query_plan

STATUSES = (MATCHED, CONTRADICTED, UNCERTAIN, UNKNOWN, None)
TRUTH = {MATCHED: "true", CONTRADICTED: "false", UNCERTAIN: "unknown", UNKNOWN: "unknown", None: "unknown"}


def reference(node, truth: Dict[str, str]) -> str:
    """Independent Kleene implementation used as the oracle."""
    if isinstance(node, str):
        return truth[node]
    op = str(node.get("op") or "ref").lower()
    if op == "ref":
        return truth[node["ref"]]
    if op == "not":
        inner = reference(node["child"], truth)
        return "unknown" if inner == "unknown" else ("false" if inner == "true" else "true")
    values = [reference(item, truth) for item in node["children"]]
    if op == "and":
        if "false" in values:
            return "false"
        return "unknown" if "unknown" in values else "true"
    if "true" in values:
        return "true"
    return "unknown" if "unknown" in values else "false"


TREES = (
    {"op": "AND", "children": [{"ref": "a"}, {"ref": "b"}, {"ref": "c"}]},
    {"op": "OR", "children": [{"ref": "a"}, {"ref": "b"}]},
    {"op": "AND", "children": [{"op": "OR", "children": [{"ref": "a"}, {"ref": "b"}]}, {"op": "NOT", "child": {"ref": "c"}}]},
    {"op": "NOT", "child": {"op": "AND", "children": [{"ref": "a"}, {"op": "OR", "children": [{"ref": "b"}, {"ref": "c"}]}]}},
    {"op": "OR", "children": [{"ref": "a"}, {"op": "AND", "children": [{"ref": "b"}, {"op": "NOT", "child": {"ref": "c"}}, {"ref": "d"}]}]},
)


@pytest.mark.parametrize("tree", TREES)
def test_three_valued_logic_matches_the_oracle_for_every_status_combination(tree) -> None:
    ids = sorted({ref for ref in _refs(tree)})
    checked = 0
    for combo in itertools.product(STATUSES, repeat=len(ids)):
        status_of = dict(zip(ids, combo)).get
        truth = {condition_id: TRUTH[status] for condition_id, status in zip(ids, combo)}
        expected = reference(tree, truth)
        assert evaluate_expression(tree, status_of).value == expected, (tree, combo)
        checked += 1
    assert checked == len(STATUSES) ** len(ids)


def _refs(node):
    if isinstance(node, dict):
        if node.get("ref") is not None:
            yield node["ref"]
        for child in node.get("children", []) or []:
            yield from _refs(child)
        if node.get("child"):
            yield from _refs(node["child"])


def test_documented_truth_table() -> None:
    and_node = {"op": "AND", "children": [{"ref": "a"}, {"ref": "b"}]}
    or_node = {"op": "OR", "children": [{"ref": "a"}, {"ref": "b"}]}
    not_node = {"op": "NOT", "child": {"ref": "a"}}
    lookup = lambda a, b: {"a": a, "b": b}.get  # noqa: E731
    assert evaluate_expression(and_node, lookup(MATCHED, UNKNOWN)).value == "unknown"
    assert evaluate_expression(and_node, lookup(CONTRADICTED, UNKNOWN)).value == "false"
    assert evaluate_expression(or_node, lookup(MATCHED, UNKNOWN)).value == "true"
    assert evaluate_expression(or_node, lookup(UNCERTAIN, UNKNOWN)).value == "unknown"
    assert evaluate_expression(or_node, lookup(CONTRADICTED, CONTRADICTED)).value == "false"
    assert evaluate_expression(not_node, lookup(MATCHED, None)).value == "false"
    assert evaluate_expression(not_node, lookup(CONTRADICTED, None)).value == "true"
    assert evaluate_expression(not_node, {"a": None}.get).value == "unknown"
    assert tri_state(UNCERTAIN).value == "unknown" and tri_state(None).value == "unknown"


def test_empty_groups_and_unknown_nodes() -> None:
    assert evaluate_expression({"op": "AND", "children": []}, {}.get).value == "true"
    assert evaluate_expression({"op": "OR", "children": []}, {}.get).value == "false"
    assert evaluate_expression({"op": "nonsense"}, {}.get).value == "unknown"


def test_leaf_outcomes_carry_the_polarity_the_query_asks_for() -> None:
    tree = {"op": "AND", "children": [{"ref": "a"}, {"op": "NOT", "child": {"ref": "b"}}, {"ref": "a"}]}
    leaves = leaf_outcomes(tree, {"a": MATCHED, "b": CONTRADICTED}.get)
    assert [(leaf.condition_id, leaf.polarity, leaf.state.value) for leaf in leaves] == [
        ("a", 1, "true"),
        ("b", -1, "true"),
    ]


def _plan(expression, conditions):
    return parse_query_plan(
        {
            "version": "3.0",
            "original_query": "x",
            "conditions": [{"id": condition_id, "kind": "semantic", "concept": condition_id} for condition_id in conditions],
            "expression": expression,
        }
    ).plan


def _evidence(photo_id, statuses):
    return {
        condition_id: ConditionEvidence(photo_id, condition_id, status, 1.0 if status == MATCHED else 0.0)
        for condition_id, status in statuses.items()
    }


def test_unknown_only_photos_are_never_returned_as_partial_matches() -> None:
    plan = _plan({"op": "AND", "children": [{"ref": "a"}, {"ref": "b"}]}, ["a", "b"])
    evaluation = evaluate_photo(1, plan, _evidence(1, {"a": UNKNOWN, "b": UNKNOWN}))
    assert evaluation.value.value == "unknown"
    assert evaluation.group == GROUP_EXCLUDED
    assert evaluation.reason == "no positive evidence for any required condition"
    # a condition that was never evaluated at all is unknown as well
    silent = evaluate_photo(2, plan, {})
    assert silent.group == GROUP_EXCLUDED and set(silent.unknown_leaves) == {"a", "b"}


def test_partial_match_needs_positive_evidence_and_honours_the_coverage_floor() -> None:
    plan = _plan({"op": "AND", "children": [{"ref": "a"}, {"ref": "b"}, {"ref": "c"}]}, ["a", "b", "c"])
    partial = evaluate_photo(1, plan, _evidence(1, {"a": MATCHED, "b": UNKNOWN, "c": UNKNOWN}))
    assert partial.group == GROUP_PARTIAL and partial.positive_leaves == ["a"] and partial.unknown_leaves == ["b", "c"]
    strict = PartialMatchPolicy(min_positive_leaves=2, min_leaf_coverage=0.5)
    low = evaluate_photo(1, plan, _evidence(1, {"a": MATCHED, "b": UNKNOWN, "c": UNKNOWN}), strict)
    assert low.group == GROUP_EXCLUDED and low.reason == "positive evidence below the partial-match coverage floor"
    enough = evaluate_photo(1, plan, _evidence(1, {"a": MATCHED, "b": MATCHED, "c": UNKNOWN}), strict)
    assert enough.group == GROUP_PARTIAL


def test_negation_flips_the_leaf_but_never_turns_missing_evidence_into_a_match() -> None:
    plan = _plan({"op": "AND", "children": [{"ref": "a"}, {"op": "NOT", "child": {"ref": "b"}}]}, ["a", "b"])
    absent = evaluate_photo(1, plan, _evidence(1, {"a": MATCHED, "b": CONTRADICTED}))
    assert absent.group == GROUP_MATCHED and absent.positive_leaves == ["a", "b"]
    not_detected = evaluate_photo(2, plan, _evidence(2, {"a": MATCHED, "b": UNKNOWN}))
    assert not_detected.group == GROUP_PARTIAL and not_detected.unknown_leaves == ["b"]


def test_a_contradicted_condition_under_or_does_not_exclude_the_photo() -> None:
    plan = _plan({"op": "OR", "children": [{"ref": "a"}, {"ref": "b"}]}, ["a", "b"])
    evaluation = evaluate_photo(1, plan, _evidence(1, {"a": CONTRADICTED, "b": MATCHED}))
    assert evaluation.group == GROUP_MATCHED
    one_side_unknown = evaluate_photo(2, plan, _evidence(2, {"a": CONTRADICTED, "b": UNKNOWN}))
    # the expression is UNKNOWN, but nothing speaks in favour of the photo
    assert one_side_unknown.value.value == "unknown"
    assert one_side_unknown.group == GROUP_EXCLUDED
    assert one_side_unknown.reason == "no positive evidence for any required condition"


def test_preferences_are_reported_but_never_decide_eligibility() -> None:
    raw = {
        "version": "3.0",
        "original_query": "x",
        "conditions": [{"id": "a", "kind": "semantic", "concept": "a"}, {"id": "p", "kind": "semantic", "concept": "p"}],
        "expression": {"ref": "a"},
        "preferences": [{"ref": "p"}],
    }
    plan = parse_query_plan(raw).plan
    matched = evaluate_photo(1, plan, _evidence(1, {"a": MATCHED, "p": MATCHED}))
    without = evaluate_photo(2, plan, _evidence(2, {"a": MATCHED, "p": UNKNOWN}))
    assert matched.group == without.group == GROUP_MATCHED
    assert matched.matched_preferences == ["p"] and matched.preference_total == 1
    assert without.matched_preferences == []


def test_model_nodes_and_dict_trees_evaluate_identically() -> None:
    raw = {
        "version": "3.0",
        "original_query": "x",
        "conditions": [{"id": "a", "kind": "semantic", "concept": "a"}, {"id": "b", "kind": "semantic", "concept": "b"}],
        "expression": {"op": "or", "children": ["a", {"op": "NOT", "child": "b"}]},
    }
    plan = parse_query_plan(raw).plan
    evidence = _evidence(1, {"a": CONTRADICTED, "b": UNKNOWN})
    assert evaluate_photo(1, plan, evidence).value.value == "unknown"
    assert evaluate_photo(1, plan, _evidence(1, {"a": CONTRADICTED, "b": CONTRADICTED})).value.value == "true"


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "search_benchmark" / "core_composite_case.json"


def _core_case_plan(case: dict):
    friend = case["persons"][1]["display_name"]
    return parse_query_plan(
        {
            "version": "3.0",
            "original_query": case["query"],
            "conditions": [
                {"id": "time", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "year", "year": 2019}},
                {"id": "me", "kind": "entity", "entity_type": "person", "reference": "self"},
                {"id": "friend", "kind": "entity", "entity_type": "person", "reference": friend},
                {"id": "scene", "kind": "semantic", "facet": "scene", "concept": "海边"},
                {"id": "activity", "kind": "semantic", "facet": "activity", "concept": "放风筝"},
                {
                    "id": "relation",
                    "kind": "relation",
                    "predicate": "participates_together",
                    "description": "both people take part in the activity",
                    "arguments": {"participants": ["me", "friend"], "activity": "activity"},
                },
            ],
            "expression": {
                "op": "AND",
                "children": [{"ref": "time"}, {"ref": "me"}, {"ref": "friend"}, {"ref": "scene"}, {"ref": "activity"}, {"ref": "relation"}],
            },
        }
    ).plan


def _fixture_evidence(case: dict) -> Dict[int, Dict[str, ConditionEvidence]]:
    keys = {"time": "time", "person:self": "me", "person:苗苗": "friend", "scene": "scene", "activity": "activity", "relation": "relation"}
    result: Dict[int, Dict[str, ConditionEvidence]] = {}
    for photo in case["photos"]:
        conditions: Dict[str, ConditionEvidence] = {}
        for key, item in photo["evidence"].items():
            conditions[keys[key]] = ConditionEvidence(
                int(photo["photo_id"][1:]),
                keys[key],
                item["status"],
                1.0 if item["status"] == MATCHED else 0.0,
                [EvidenceSource(type="annotation", value=note) for note in item.get("sources", [])],
            )
        result[int(photo["photo_id"][1:])] = conditions
    return result


def test_core_composite_case_groups_exactly_as_annotated() -> None:
    """Plan section 4.1: P001 matched; P002/P004/P006 partial; P003/P005 excluded."""
    case = json.loads(FIXTURE.read_text(encoding="utf-8"))
    plan = _core_case_plan(case)
    evaluations = evaluate_candidates(plan, _fixture_evidence(case))
    groups = {
        group: sorted(f"P{item.photo_id:03d}" for item in evaluations if item.group == group)
        for group in (GROUP_MATCHED, GROUP_PARTIAL, GROUP_EXCLUDED)
    }
    assert groups == {
        GROUP_MATCHED: case["expected_groups"]["matched"],
        GROUP_PARTIAL: case["expected_groups"]["partial_match"],
        GROUP_EXCLUDED: case["expected_groups"]["excluded"],
    }
    summary = summarize_evaluations(evaluations)
    assert (summary["matched"], summary["partial_match"], summary["excluded"]) == (1, 3, 2)


def test_core_composite_case_without_relation_evidence_cannot_produce_a_complete_match() -> None:
    """The plan forbids calling P001 a complete match when the relation is unverified."""
    case = json.loads(FIXTURE.read_text(encoding="utf-8"))
    plan = _core_case_plan(case)
    evidence = _fixture_evidence(case)
    evidence[1]["relation"] = unknown_evidence(1, "relation", "relation cannot be verified by the current model")
    groups = {item.photo_id: item.group for item in evaluate_candidates(plan, evidence)}
    assert groups[1] == GROUP_PARTIAL
    assert GROUP_MATCHED not in groups.values()
