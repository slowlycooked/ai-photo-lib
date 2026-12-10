"""QueryPlan V3 contract and validator tests (Search Engine V3, Milestone 2)."""
from __future__ import annotations

import json

from app.services.search.v3.contracts import (  # noqa: E402
    GroupNode,
    NotNode,
    QueryPlanV3,
    expression_depth,
    query_plan_v3_json_schema,
)
from app.services.search.v3.plan_validator import parse_query_plan  # noqa: E402


def _semantic(cid: str, concept: str, **extra) -> dict:
    return dict({"id": cid, "kind": "semantic", "facet": "scene", "concept": concept}, **extra)


def _raw_plan(conditions=None, expression=None, **extra) -> dict:
    conditions = conditions if conditions is not None else [_semantic("c1", "森林"), _semantic("c2", "小溪")]
    return dict(
        {
            "version": "3.0",
            "original_query": "森林里的小溪",
            "conditions": conditions,
            "expression": expression if expression is not None else {"op": "AND", "children": [{"ref": "c1"}, {"ref": "c2"}]},
            "preferences": [],
            "scope": "photo",
            "sort": {"field": "relevance", "direction": "desc"},
        },
        **extra
    )


def _codes(raw) -> list:
    return sorted(issue.code for issue in parse_query_plan(raw).issues)


_SPEC_EXAMPLE = {
    "version": "3.0",
    "original_query": "2019年我和苗苗在海边放风筝",
    "conditions": [
        {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in",
         "value": {"kind": "year", "year": 2019}, "source_text": "2019年"},
        {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "self", "source_text": "我"},
        {"id": "c3", "kind": "entity", "entity_type": "person", "reference": "苗苗", "source_text": "苗苗"},
        {"id": "c4", "kind": "semantic", "facet": "scene", "concept": "海边",
         "retrieval_queries": ["海滩与海岸线", "海边户外场景"], "source_text": "在海边"},
        {"id": "c5", "kind": "semantic", "facet": "activity", "concept": "放风筝",
         "retrieval_queries": ["人物正在放飞风筝"], "source_text": "放风筝"},
        {"id": "c6", "kind": "relation", "predicate": "participates_together",
         "arguments": {"participants": ["c2", "c3"], "activity": "c5", "context": "c4"},
         "source_text": "我和苗苗在海边放风筝"},
    ],
    "expression": {"op": "AND", "children": [
        {"ref": "c1"}, {"ref": "c2"}, {"ref": "c3"}, {"ref": "c4"}, {"ref": "c5"}, {"ref": "c6"}]},
    "preferences": [],
    "scope": "photo",
    "sort": {"field": "relevance", "direction": "desc"},
}


def test_spec_example_plan_parses_with_uppercase_ops_and_leaf_refs() -> None:
    result = parse_query_plan(_SPEC_EXAMPLE)

    assert result.ok, [issue.to_dict() for issue in result.issues]
    assert result.plan.required_condition_ids() == ["c1", "c2", "c3", "c4", "c5", "c6"]
    assert result.plan.conditions[0].value == {"kind": "year", "year": 2019}
    assert result.plan.conditions[5].arguments["participants"] == ["c2", "c3"]


def test_bare_id_and_id_list_expressions_are_conjunctions() -> None:
    single = parse_query_plan(_raw_plan(conditions=[_semantic("c1", "森林")], expression="c1"))
    listed = parse_query_plan(_raw_plan(expression=["c1", "c2"]))
    nested = parse_query_plan(_raw_plan(expression={"op": "all", "children": ["c1", "c2"]}))

    assert single.ok and listed.ok and nested.ok
    assert isinstance(listed.plan.expression, GroupNode)
    assert listed.plan.expression.op == "and"
    assert expression_depth(nested.plan.expression) == 1


def test_reference_errors_are_never_dropped_silently() -> None:
    unknown = _raw_plan(expression={"op": "AND", "children": [{"ref": "c1"}, {"ref": "zz"}]})
    assert "unknown_reference" in _codes(unknown)

    dangling = _raw_plan(expression={"op": "AND", "children": [{"ref": "c1"}]})
    codes = _codes(dangling)
    assert codes == ["unreferenced_condition"]

    duplicate = _raw_plan(conditions=[_semantic("c1", "森林"), _semantic("c1", "小溪")])
    assert "duplicate_condition_id" in _codes(duplicate)


def test_missing_expression_and_missing_fields_are_reported() -> None:
    raw = _raw_plan()
    del raw["expression"]
    assert _codes(raw) == ["invalid_expression"]

    broken = _raw_plan()
    broken["conditions"][1].pop("concept")
    assert "missing_field" in _codes(broken)


def test_depth_limit_is_reported_as_over_limit() -> None:
    deep: object = "c1"
    for _ in range(6):
        deep = {"op": "NOT", "child": deep}
    conditions = [_semantic("c1", "森林")]
    result = parse_query_plan(_raw_plan(conditions=conditions, expression=deep))

    assert result.over_limit is True
    assert _codes(_raw_plan(conditions=conditions, expression=deep)) == ["expression_too_deep"]


def test_not_takes_exactly_one_child() -> None:
    two = {"op": "AND", "children": [{"ref": "c1"}, {"op": "NOT", "children": [{"ref": "c2"}]}]}
    assert _codes(_raw_plan(expression=two)) == ["invalid_expression"]

    one = {"op": "AND", "children": [{"ref": "c1"}, {"op": "not", "child": {"ref": "c2"}}]}
    result = parse_query_plan(_raw_plan(expression=one))
    assert result.ok
    assert isinstance(result.plan.expression.children[1], NotNode)


def test_condition_limit_is_flagged_instead_of_truncating() -> None:
    conditions = [_semantic(f"c{i}", f"概念{i}") for i in range(1, 18)]
    expression = {"op": "AND", "children": [{"ref": item["id"]} for item in conditions]}
    result = parse_query_plan(_raw_plan(conditions=conditions, expression=expression))

    assert result.over_limit is True
    assert "too_many_conditions" in [issue.code for issue in result.issues]
    assert result.plan is not None and len(result.plan.conditions) == 17


def test_metadata_field_and_operator_whitelists() -> None:
    bad_field = {"id": "c1", "kind": "metadata", "field": "weather", "operator": "eq", "value": "晴天"}
    assert _codes(_raw_plan(conditions=[bad_field], expression="c1")) == ["invalid_metadata_field"]

    bad_operator = {"id": "c1", "kind": "metadata", "field": "camera_make", "operator": "gt", "value": "Apple"}
    assert _codes(_raw_plan(conditions=[bad_operator], expression="c1")) == ["invalid_operator"]


def test_temporal_descriptors_are_validated() -> None:
    def temporal(value, operator="in"):
        condition = {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": operator, "value": value}
        return _codes(_raw_plan(conditions=[condition], expression="c1"))

    assert temporal({"kind": "month", "month": 1, "years_back": 1}) == []
    assert temporal({"kind": "season", "season": "summer"}) == []
    assert temporal({"kind": "absolute", "start": "2018-01-01", "end": "2021-01-01"}) == []
    assert temporal({"kind": "month"}) == ["invalid_range"]
    assert temporal({"kind": "year"}) == ["invalid_range"]
    assert temporal({"kind": "absolute", "start": "2021-01-01", "end_exclusive": "2018-01-01"}) == ["invalid_range"]
    assert temporal({"kind": "season", "season": "summer"}, operator="after") == ["invalid_range"]
    assert temporal({"kind": "decade"}) == ["invalid_temporal_kind"]


def test_numeric_and_boolean_values_are_validated() -> None:
    def condition(value, operator="gt", field="people_count"):
        return {"id": "c1", "kind": "metadata", "field": field, "operator": operator, "value": value}

    assert _codes(_raw_plan(conditions=[condition("5")], expression="c1")) == ["invalid_value"]
    assert _codes(_raw_plan(conditions=[condition([10, 5], "range")], expression="c1")) == ["invalid_range"]
    assert _codes(_raw_plan(conditions=[condition(5, "gt")], expression="c1")) == []
    assert _codes(_raw_plan(conditions=[condition("yes", "eq", "has_gps")], expression="c1")) == ["invalid_value"]
    assert _codes(_raw_plan(conditions=[condition("hologram", "eq", "media_type")], expression="c1")) == ["invalid_value"]


def test_boolean_operator_variants_are_normalized() -> None:
    def condition(value, operator="eq", field="has_gps"):
        return {"id": "c1", "kind": "metadata", "field": field, "operator": operator, "value": value}

    # "没有GPS的照片" makes the model emit not_exists; the executor selects by
    # the value, so the validator must flip it or the meaning inverts.
    result = parse_query_plan(
        _raw_plan(conditions=[condition(True, "not_exists", "has_gps")], expression="c1")
    )
    assert result.issues == []
    stored = result.plan.conditions[0]
    assert stored.operator == "eq"
    assert stored.value is False


def test_entity_cannot_be_a_database_id() -> None:
    by_id = {"id": "c1", "kind": "entity", "entity_type": "person", "reference": "12345"}
    by_name = {"id": "c1", "kind": "entity", "entity_type": "person", "reference": "苗苗"}

    assert _codes(_raw_plan(conditions=[by_id], expression="c1")) == ["entity_id_not_allowed"]
    assert _codes(_raw_plan(conditions=[by_name], expression="c1")) == []


def test_relation_arguments_must_reference_other_conditions() -> None:
    relation = {
        "id": "c3",
        "kind": "relation",
        "predicate": "wears",
        "arguments": {"actor": "c1", "attribute": "nope"},
    }
    assert _codes(_raw_plan(conditions=[_semantic("c1", "a"), _semantic("c2", "b"), relation],
                            expression=["c1", "c2", "c3"])) == ["invalid_relation_argument"]

    self_reference = dict(relation, arguments={"actor": "c3"})
    assert _codes(_raw_plan(conditions=[_semantic("c1", "a"), self_reference], expression=["c1", "c3"])) == [
        "invalid_relation_argument"
    ]


def test_retrieval_hints_are_capped_and_the_rewrite_is_recorded() -> None:
    condition = _semantic("c1", "放风筝", retrieval_queries=["一", "二", "三", "四", "五"], facet="mood")
    result = parse_query_plan(_raw_plan(conditions=[condition], expression="c1"))

    assert result.ok
    assert result.plan.conditions[0].retrieval_queries == ["一", "二", "三"]
    assert result.plan.conditions[0].facet == "general"
    assert any("capped" in note for note in result.normalizations)
    assert any("unknown facet" in note for note in result.normalizations)


def test_total_embedding_query_budget_is_a_hard_limit() -> None:
    conditions = [_semantic(f"c{i}", f"概念{i}", retrieval_queries=["a", "b", "c"]) for i in range(1, 10)]
    expression = {"op": "OR", "children": [{"ref": item["id"]} for item in conditions]}
    result = parse_query_plan(_raw_plan(conditions=conditions, expression=expression))

    assert result.over_limit is True
    assert "too_many_embedding_queries" in [issue.code for issue in result.issues]


def test_preferences_are_optional_and_never_required() -> None:
    raw = _raw_plan(conditions=[_semantic("c1", "户外"), _semantic("c2", "吃饭"), _semantic("c3", "晚上")],
                    expression=["c1", "c2"], preferences=[{"ref": "c3"}])
    result = parse_query_plan(raw)
    assert result.ok
    assert result.plan.preference_ids() == ["c3"]
    assert result.plan.required_condition_ids() == ["c1", "c2"]

    unknown = dict(raw, preferences=[{"ref": "zz"}])
    assert "unknown_reference" in _codes(unknown)

    both = dict(raw, expression=["c1", "c2", "c3"])
    assert _codes(both) == ["preference_conflict"]


def test_version_sort_and_scope_are_checked() -> None:
    assert _codes(_raw_plan(version="2.0")) == ["invalid_version"]
    assert _codes(_raw_plan(sort={"field": "file_size", "direction": "desc"})) == ["invalid_sort_field"]
    assert _codes(_raw_plan(sort={"field": "taken_at", "direction": "sideways"})) == ["invalid_sort_direction"]
    assert "scope_unsupported" in _codes(_raw_plan(scope="event"))
    assert "empty_plan" in _codes(_raw_plan(conditions=[], expression={"op": "AND", "children": []}))


def test_plan_is_not_a_json_object() -> None:
    assert [issue.code for issue in parse_query_plan([1, 2]).issues] == ["not_an_object"]


def test_shape_variants_are_normalised_without_reinterpreting() -> None:
    nested = {
        "id": "c1", "kind": "metadata", "source_text": "iPhone",
        "metadata": {"field": "camera_make", "operator": "contains", "value": "iPhone"},
    }
    result = parse_query_plan(_raw_plan(conditions=[nested], expression="c1"))
    assert result.ok, [issue.to_dict() for issue in result.issues]
    assert result.plan.conditions[0].field == "camera_make"

    # A model that calls a camera an "entity" stated a metadata fact.
    entity = {"id": "c1", "kind": "entity", "entity_type": "camera_model", "reference": "iPhone"}
    result = parse_query_plan(_raw_plan(conditions=[entity], expression="c1"))
    assert result.ok
    condition = result.plan.conditions[0]
    assert (condition.kind, condition.field, condition.operator, condition.value) == (
        "metadata", "camera_model", "contains", "iPhone"
    )

    # Real entities are untouched.
    person = {"id": "c1", "kind": "entity", "entity_type": "person", "reference": "苗苗"}
    assert parse_query_plan(_raw_plan(conditions=[person], expression="c1")).plan.conditions[0].kind == "entity"


def test_last_month_descriptor_and_the_time_of_day_hint() -> None:
    def temporal(value: dict) -> list:
        condition = {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in", "value": value}
        return _codes(_raw_plan(conditions=[condition], expression="c1"))

    assert temporal({"kind": "month", "months_back": 1}) == []
    assert temporal({"kind": "month", "month": 3, "months_back": 1}) == ["invalid_range"]

    tod = {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "time_of_day"}}
    issue = parse_query_plan(_raw_plan(conditions=[tod], expression="c1")).issues[0]
    assert issue.code == "invalid_temporal_kind"
    assert "semantic condition" in issue.message


def test_json_schema_is_exportable_and_recursive() -> None:
    schema = query_plan_v3_json_schema()
    text = json.dumps(schema)

    assert schema["title"] == "QueryPlanV3"
    assert {"GroupNode", "NotNode", "RefNode", "MetadataCondition", "RelationCondition"} <= set(schema["$defs"])
    group = schema["$defs"]["GroupNode"]
    # children reference the expression union, which references GroupNode again.
    assert "$ref" in json.dumps(group["properties"]["children"])
    assert "#/$defs/GroupNode" in json.dumps(group)
