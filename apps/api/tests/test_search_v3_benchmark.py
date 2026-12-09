"""Benchmark framework tests: metrics, plan comparison, datasets and runner.

Nothing here measures real model quality: the planner is replaced by recorded
plans, so these tests prove the measurement code, not the search.
"""
from __future__ import annotations

import math
from datetime import datetime

import pytest
from pydantic import ValidationError

import run_search_v3_benchmark as cli
from app.services.search.v3 import planner as pl
from app.services.search.v3.benchmark import (
    BenchmarkQuery,
    build_report,
    candidate_recall_at_k,
    compare_plan,
    condition_key,
    evaluate_expression,
    evaluate_planner,
    logically_equivalent,
    load_core_composite_case,
    load_query_set,
    mrr,
    ndcg_at_k,
    percentile,
    precision_at_k,
    rate,
    recall_at_k,
    render_markdown_report,
    required_condition_violation_rate,
    schema_valid_rate,
    summarize_by_group,
    summarize_planner_runs,
    zero_result_rate,
)
from app.services.search.v3.plan_validator import parse_query_plan

CORE = load_core_composite_case()


def _plan(conditions: list, expression="AND", preferences=None):
    if isinstance(expression, str):
        expression = {"op": expression, "children": [{"ref": item["id"]} for item in conditions]}
    raw = {
        "version": "3.0",
        "original_query": "q",
        "conditions": conditions,
        "expression": expression,
        "preferences": [{"ref": ref} for ref in (preferences or [])],
    }
    result = parse_query_plan(raw)
    assert result.ok, [issue.to_dict() for issue in result.issues]
    return result.plan


def _sem(cid: str, concept: str, facet: str = "general") -> dict:
    return {"id": cid, "kind": "semantic", "facet": facet, "concept": concept}


def _person(cid: str, reference: str) -> dict:
    return {"id": cid, "kind": "entity", "entity_type": "person", "reference": reference}


def _place(cid: str, reference: str) -> dict:
    return {"id": cid, "kind": "entity", "entity_type": "place", "reference": reference}


def _time(cid: str, year: int = 2019) -> dict:
    return {"id": cid, "kind": "metadata", "field": "capture_time", "operator": "in",
            "value": {"kind": "year", "year": year}}


def _relation(cid: str, predicate: str, arguments: dict) -> dict:
    return {"id": cid, "kind": "relation", "predicate": predicate, "arguments": arguments}


def _and(*children) -> dict:
    return {"op": "AND", "children": list(children)}


def _or(*children) -> dict:
    return {"op": "OR", "children": list(children)}


def _not(child) -> dict:
    return {"op": "NOT", "child": child}


# ── Metrics ─────────────────────────────────────────────────────────────────
def test_ranking_metrics_against_hand_computed_values() -> None:
    ranked = ["a", "b", "c", "d"]
    relevant = {"a", "c"}

    assert precision_at_k(ranked, relevant, 2) == 0.5
    assert precision_at_k(ranked, relevant, 4) == 0.5
    assert recall_at_k(ranked, relevant, 1) == 0.5
    assert recall_at_k(ranked, relevant, 4) == 1.0
    assert recall_at_k(ranked, set(), 4) is None
    # DCG = 3/log2(2) + 0 + 1/log2(4) = 3.5 ; IDCG = 3/log2(2) + 1/log2(3)
    assert ndcg_at_k(ranked, {"a": 3, "c": 1}, 4) == pytest.approx(3.5 / (3 + 1 / math.log2(3)))
    assert ndcg_at_k([], {"a": 3}, 4) is None
    assert mrr(["x", "a"], {"a"}) == 0.5
    assert mrr(["b", "c", "a"], {"a"}) == pytest.approx(1 / 3)
    assert mrr(["x", "y"], {"a"}) == 0.0
    assert mrr(["x"], set()) is None


def test_set_level_metrics_and_undefined_values() -> None:
    assert candidate_recall_at_k(["x", "a"], {"a", "c"}, 10) == 0.5
    assert required_condition_violation_rate(["a", "b", "c"], {"b": ["time"]}) == pytest.approx(1 / 3)
    assert required_condition_violation_rate([], {"a": ["time"]}) is None
    assert zero_result_rate([0, 3, 0]) == pytest.approx(2 / 3)
    assert zero_result_rate([]) is None
    assert schema_valid_rate([True, False, True]) == pytest.approx(2 / 3)
    assert rate(1, 0) is None


def test_percentile_uses_linear_interpolation() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile(list(range(1, 101)), 95) == pytest.approx(95.05)
    assert percentile([7], 95) == 7
    assert percentile([], 95) is None


# ── Truth-table logic ───────────────────────────────────────────────────────
A, B, C = "a", "b", "c"


def test_logically_equivalent_accepts_reordering_and_boolean_laws() -> None:
    assert logically_equivalent(_and(A, _or(B, C)), _and(_or(C, B), A))
    assert logically_equivalent(_not(_and(A, B)), _or(_not(A), _not(B)))
    assert logically_equivalent(_and(A, _or(B, C)), _or(_and(A, B), _and(A, C)))
    assert logically_equivalent(_not(_not(A)), A)


def test_logically_equivalent_rejects_different_meanings() -> None:
    assert not logically_equivalent(_and(A, _or(B, C)), _or(_and(A, B), C))
    assert not logically_equivalent(_and(A, B), _or(A, B))
    assert not logically_equivalent(_not(A), A)


def test_logic_compares_model_trees_with_raw_trees_and_samples_large_tables() -> None:
    plan = _plan([_sem("x", "x"), _sem("y", "y")], expression=_and("x", _not("y")))
    assert logically_equivalent(plan.expression, _and("x", _not("y")))

    thirteen = [f"v{i}" for i in range(13)]
    assert logically_equivalent(_and(*reversed(thirteen)), _and(*thirteen))
    assert not logically_equivalent(_and(*thirteen), _and(*thirteen[:-1]))

    with pytest.raises(ValueError):
        evaluate_expression({"op": "xor", "children": [A]}, {A: True})


# ── Plan comparison ─────────────────────────────────────────────────────────
def _core_plan() -> dict:
    return _plan(
        [
            _time("c1"),
            _person("c2", "self"),
            _person("c3", "苗苗"),
            _sem("c4", "海边", "scene"),
            _sem("c5", "放风筝", "activity"),
            _relation("c6", "participates_together", {"participants": ["c2", "c3"], "activity": "c5", "context": "c4"}),
        ]
    )


def test_core_composite_plan_matches_the_expectation() -> None:
    comparison = compare_plan(_core_plan(), CORE.expected_conditions, CORE.expected_logic)

    assert comparison.condition_recall == 1.0
    assert comparison.logic_equivalent is True
    assert comparison.missed == [] and comparison.extra_required == []


def test_condition_keys_are_normalised() -> None:
    plan = _core_plan()
    keys = [condition_key(condition) for condition in plan.conditions]

    assert keys == [
        "metadata:capture_time", "person:self", "person:苗苗", "scene:海边",
        "activity:放风筝", "relation:participates_together",
    ]


def test_facet_mistakes_do_not_count_as_missed_conditions() -> None:
    conditions = [
        _time("c1"), _person("c2", "我"), _person("c3", "苗苗"),
        _sem("c4", "海边", "general"), _sem("c5", "放风筝", "object"),
        _relation("c6", "participates_together", {"participants": ["c2", "c3"], "activity": "c5"}),
    ]
    comparison = compare_plan(_plan(conditions), CORE.expected_conditions, CORE.expected_logic)

    assert comparison.condition_recall == 1.0
    assert comparison.matched["person:self"] == ["c2"]


def test_kind_mistakes_are_missed_conditions() -> None:
    scene_as_place = _plan([
        _time("c1"), _person("c2", "self"), _person("c3", "苗苗"),
        _place("c4", "海边"), _sem("c5", "放风筝"),
        _relation("c6", "participates_together", {"participants": ["c2", "c3"], "activity": "c5", "context": "c4"}),
    ])
    person_as_concept = _plan([
        _time("c1"), _person("c2", "self"), _sem("c3", "苗苗"),
        _sem("c4", "海边"), _sem("c5", "放风筝"),
        _relation("c6", "participates_together", {"participants": ["c2", "c3"], "activity": "c5"}),
    ])

    assert compare_plan(scene_as_place, CORE.expected_conditions, CORE.expected_logic).missed == ["scene:海边"]
    assert compare_plan(person_as_concept, CORE.expected_conditions, CORE.expected_logic).missed == ["person:苗苗"]


def test_invented_required_condition_breaks_logic_and_is_reported() -> None:
    invented = _core_plan().model_copy(deep=True)
    extra = parse_query_plan({"version": "3.0", "original_query": "q", "conditions": [_sem("c7", "晴天")],
                              "expression": "c7", "preferences": []}).plan.conditions[0]
    invented.conditions.append(extra)
    invented.expression = _and(*[{"ref": item.id} for item in invented.conditions])
    comparison = compare_plan(invented, CORE.expected_conditions, CORE.expected_logic)

    assert comparison.condition_recall == 1.0
    assert comparison.logic_equivalent is False
    assert comparison.extra_required == ["c7"]


def test_optional_conditions_are_neither_missed_nor_invented() -> None:
    plan = _plan([_sem("c1", "甲"), _sem("c2", "乙"), _relation("c3", "together", {"a": "c1", "b": "c2"})])

    strict = compare_plan(plan, ["甲", "乙"], _and("甲", "乙"))
    fair = compare_plan(plan, ["甲", "乙"], _and("甲", "乙"), expected_optional=["relation"])

    assert strict.extra_required == ["c3"] and strict.logic_equivalent is False
    assert fair.extra_required == [] and fair.condition_recall == 1.0
    assert fair.logic_equivalent is True and fair.matched_optional == {"relation": ["c3"]}

    # An optional condition under NOT still changes the meaning.
    negated = _plan(
        [_sem("c1", "甲"), _relation("c2", "together", {"a": "c1"})], expression=_and("c1", _not("c2"))
    )
    assert compare_plan(negated, ["甲"], "AND", expected_optional=["relation"]).logic_equivalent is False


def test_camera_expectation_accepts_make_or_model() -> None:
    by_model = _plan([{"id": "c1", "kind": "metadata", "field": "camera_model", "operator": "contains", "value": "iPhone"}])
    by_make = _plan([{"id": "c1", "kind": "metadata", "field": "camera_make", "operator": "contains", "value": "Apple"}])

    assert compare_plan(by_model, ["camera"], "AND").condition_recall == 1.0
    assert compare_plan(by_make, ["camera"], "AND").condition_recall == 1.0


def test_or_and_not_are_compared_on_meaning() -> None:
    expected_or = (["person:苗苗", "person:小明"], _or("person:苗苗", "person:小明"))
    right = _plan([_person("c1", "苗苗"), _person("c2", "小明")], expression=_or("c1", "c2"))
    wrong = _plan([_person("c1", "苗苗"), _person("c2", "小明")])
    assert compare_plan(right, *expected_or).logic_equivalent is True
    assert compare_plan(wrong, *expected_or).logic_equivalent is False

    expected_not = (["雪山", "人"], _and("雪山", _not("人")))
    with_not = _plan([_sem("c1", "雪山"), _sem("c2", "人物")], expression=_and("c1", _not("c2")))
    without_not = _plan([_sem("c1", "雪山"), _sem("c2", "人物")])
    assert compare_plan(with_not, *expected_not).logic_equivalent is True
    assert compare_plan(without_not, *expected_not).logic_equivalent is False


def test_preferences_are_checked_separately_from_the_required_tree() -> None:
    expected = (["户外", "吃饭"], _and("户外", "吃饭"), ["晚上"])
    as_preference = _plan([_sem("c1", "户外"), _sem("c2", "吃饭"), _sem("c3", "晚上")],
                          expression=_and("c1", "c2"), preferences=["c3"])
    as_required = _plan([_sem("c1", "户外"), _sem("c2", "吃饭"), _sem("c3", "晚上")])

    assert compare_plan(as_preference, *expected).preference_matched is True
    assert compare_plan(as_required, *expected).preference_matched is False


def test_the_same_expected_key_can_be_satisfied_twice() -> None:
    plan = _plan([_time("c1", 2022), _time("c2", 2023)], expression=_or("c1", "c2"))
    comparison = compare_plan(plan, ["capture_time", "capture_time"], _or("capture_time", "capture_time"))

    assert comparison.condition_recall == 1.0 and comparison.logic_equivalent is True
    assert comparison.matched == {"capture_time": ["c1", "c2"]}


# ── Datasets ────────────────────────────────────────────────────────────────
def test_bundled_query_set_has_the_required_shape_and_holdout_share() -> None:
    query_set = load_query_set()

    assert len(query_set.queries) == 72
    assert (len(query_set.of_split("dev")), len(query_set.of_split("holdout"))) == (40, 32)
    assert query_set.reference_now() == datetime(2026, 12, 9, 14, 0)
    assert {"time", "person", "logic", "relation", "preference"} <= set(query_set.by_capability())
    assert len({query.query_id for query in query_set.queries}) == 72


def _query_set(queries: list) -> dict:
    return {"dataset_id": "t", "version": "1", "now": "2026-12-09T14:00:00", "queries": queries}


def _query(query_id: str, text: str, **extra) -> dict:
    return dict({"query_id": query_id, "query": text, "expected_conditions": ["capture_time"]}, **extra)


def test_query_set_rejects_duplicates_a_small_holdout_and_inconsistent_labels() -> None:
    assert load_query_set.__name__  # the loader itself is exercised above
    good = [_query("A", "甲", split="holdout"), _query("B", "乙"), _query("C", "丙")]
    BenchmarkQuerySet = type(load_query_set())
    assert BenchmarkQuerySet.model_validate(_query_set(good)).queries

    with pytest.raises(ValidationError):
        BenchmarkQuerySet.model_validate(_query_set([_query("A", "甲", split="holdout"), _query("A", "乙"), _query("C", "丙")]))
    with pytest.raises(ValidationError):
        BenchmarkQuerySet.model_validate(_query_set([_query("A", "甲"), _query("B", "甲"), _query("C", "丙", split="holdout")]))
    with pytest.raises(ValidationError):
        BenchmarkQuerySet.model_validate(_query_set([_query("A", "甲"), _query("B", "乙"), _query("C", "丙")]))
    with pytest.raises(ValidationError):
        BenchmarkQuerySet.model_validate(_query_set(
            [_query("A", "甲", split="holdout", relevance_labels={"P1": 3}, excluded_photo_ids=["P1"]),
             _query("B", "乙"), _query("C", "丙")]
        ))
    with pytest.raises(ValidationError):
        BenchmarkQuerySet.model_validate(_query_set(
            [_query("A", "甲", split="holdout", expected_logic={"op": "OR", "children": []}),
             _query("B", "乙"), _query("C", "丙")]
        ))


def test_groups_can_be_derived_from_relevance_labels_alone() -> None:
    query = BenchmarkQuery(
        query_id="X", query="x", expected_conditions=["capture_time"],
        relevance_labels={"P1": 3, "P2": 2, "P3": 1, "P4": 0},
    )
    assert query.resolved_groups() == {"matched": ["P1", "P2"], "partial_match": ["P3"], "excluded": ["P4"]}
    assert query.expected_expression() == {"op": "and", "children": [{"op": "ref", "ref": "capture_time"}]}


def test_core_composite_case_groups_and_explicit_relation_evidence() -> None:
    assert CORE.expected_groups == {"matched": ["P001"], "partial_match": ["P002", "P004", "P006"], "excluded": ["P003", "P005"]}
    photos = {photo.photo_id: photo for photo in CORE.photos}
    assert set(photos) == set(CORE.expected_groups["matched"] + CORE.expected_groups["partial_match"] + CORE.expected_groups["excluded"])

    assert {role: item["status"] for role, item in photos["P001"].evidence.items()} == {
        "time": "matched", "person:self": "matched", "person:苗苗": "matched",
        "scene": "matched", "activity": "matched", "relation": "matched",
    }
    assert photos["P002"].evidence["activity"]["status"] == "unknown"
    assert photos["P003"].evidence["time"]["status"] == "contradicted"
    assert photos["P004"].evidence["relation"]["status"] == "uncertain"
    assert photos["P005"].evidence["scene"]["status"] == "contradicted"
    assert photos["P006"].taken_at is None and photos["P006"].evidence["time"]["status"] == "unknown"


# ── Runner and report ───────────────────────────────────────────────────────
class FakePlanner:
    """Returns prepared outcomes per query text and records every call."""

    def __init__(self, outcomes: dict) -> None:
        self.outcomes = outcomes
        self.calls: list = []

    def plan(self, query, *, settings, now, timezone, project_id=None, baseline_target=None):
        self.calls.append((query, timezone))
        return self.outcomes[query]


def _outcome(query: str, conditions=None, expression="AND", *, degraded=False, latency_ms=10):
    if degraded:
        plan = pl.build_degraded_plan(query, pl.FailureReason.PLANNER_TIMEOUT)
        diagnostics = pl.PlannerDiagnostics(
            status="degraded", reason=pl.FailureReason.PLANNER_TIMEOUT,
            invocation_count=1, latency_ms=latency_ms,
        )
    else:
        plan = _plan(conditions, expression)
        diagnostics = pl.PlannerDiagnostics(invocation_count=1, latency_ms=latency_ms)
    return pl.PlannerOutcome(plan, degraded, diagnostics)


FOUR_TEXTS = {"2019年的照片", "苗苗或者小明的照片", "没有人的雪山", "户外吃饭，最好是晚上"}


def _selected_set(texts: set):
    """The bundled set narrowed to *texts* (it was validated on load)."""
    query_set = load_query_set()
    query_set.queries = [query for query in query_set.queries if query.query in texts]
    return query_set


def _fake_for(query_set) -> FakePlanner:
    by_text = {query.query: query for query in query_set.queries}
    outcomes = {}
    for text, query in by_text.items():
        if text == "2019年的照片":
            outcomes[text] = _outcome(text, [_time("c1")])
        elif text == "苗苗或者小明的照片":
            outcomes[text] = _outcome(text, [_person("c1", "苗苗"), _person("c2", "小明")], expression=_or("c1", "c2"))
        elif text == "没有人的雪山":
            outcomes[text] = _outcome(text, [_sem("c1", "雪山"), _sem("c2", "人物")])  # NOT is missing on purpose
        elif text == "户外吃饭，最好是晚上":
            outcomes[text] = _outcome(text, degraded=True, latency_ms=40)
    return FakePlanner(outcomes)


def test_runner_summarises_plans_degradation_and_latency() -> None:
    query_set = _selected_set(FOUR_TEXTS)
    planner = _fake_for(query_set)
    records = evaluate_planner(planner, query_set, settings={"enabled": True})
    summary = summarize_planner_runs(records)

    assert planner.calls[0][1] == "Asia/Shanghai"
    assert (summary["queries"], summary["valid_plans"], summary["degraded_plans"]) == (4, 3, 1)
    assert summary["schema_valid_rate"] == 0.75
    assert summary["condition_recall"] == pytest.approx(5 / 7)
    assert summary["logic_accuracy"] == pytest.approx(2 / 4)
    assert summary["degraded_reasons"] == {"planner_timeout": 1}
    assert summary["single_invocation_rate"] == 1.0 and summary["planner_calls_total"] == 4
    # sorted [10, 10, 10, 40] at the 95th percentile: 10 + (40 - 10) * 0.85
    assert (summary["latency_ms_p50"], summary["latency_ms_p95"]) == pytest.approx((10.0, 35.5))


def test_summary_is_broken_down_by_split_and_capability() -> None:
    query_set = _selected_set(FOUR_TEXTS)
    records = evaluate_planner(_fake_for(query_set), query_set, settings={"enabled": True})

    groups = summarize_by_group(records)

    assert groups["all"]["queries"] == 4
    assert groups["split:dev"]["queries"] == 4 and "split:holdout" not in groups
    assert groups["capability:time"]["queries"] == 1
    assert groups["capability:logic"]["queries"] == 2 and groups["capability:preference"]["queries"] == 1
    assert groups["capability:logic"]["logic_accuracy"] == pytest.approx(1 / 2)


def test_report_marks_unmeasured_engines_as_not_run() -> None:
    query_set = _selected_set({"2019年的照片"})
    records = evaluate_planner(_fake_for(query_set), query_set, settings={"enabled": True})

    report = build_report({"V2 Baseline": {}, "V3 Actual": summarize_planner_runs(records)}, meta={"mode": "planner"})
    text = render_markdown_report(report)

    assert "| Planner Condition Recall | NOT RUN | 1.0000 | Partial |" in text
    assert "| Planner Latency P95 (ms) | NOT RUN | 10.0000 | Partial |" in text
    assert "mode=planner" in text


def test_cli_refuses_to_run_without_a_real_endpoint(tmp_path, capsys) -> None:
    out = tmp_path / "report.json"

    assert cli.main(["--mode", "planner", "--out", str(out)]) == 2

    assert "NOT RUN" in capsys.readouterr().out
    assert not out.exists()
    assert cli.build_parser().parse_args(["--split", "holdout"]).endpoint_url == ""
    assert cli.SUPPORTED_MODES == ("planner", "full")
