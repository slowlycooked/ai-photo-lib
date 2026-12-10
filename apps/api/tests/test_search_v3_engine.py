"""End-to-end V3 engine: planner → grounding → execution → ranking → response."""
from __future__ import annotations

import json
from typing import List

import pytest

import test_search_v3_execution as base
from app.services.search.v3 import planner as pl
from app.services.search.v3.cache import EmbeddingCache
from app.services.search.v3.debug import build_debug
from app.services.search.v3.engine import STATUS_COMPLETE, STATUS_DEGRADED, V3SearchEngine
from app.services.search.v3.plan_validator import parse_query_plan
from app.services.search.v3.result_builder import build_response
from app.services.search.v3.ranking import Ranker
from app.services.search.v3.settings import RankingWeights, V3SearchSettings
import test_search_v3_execution  # noqa: F401 - brings the shared ``world`` fixture

world = base.world
CFG = base.CFG
NOW = base.NOW

PLANNER_SETTINGS = {
    "enabled": True,
    "endpoint_url": "http://127.0.0.1:18084/v1",
    "model_name": "planner-test",
    "timeout_seconds": 10,
    "temperature": 0.0,
    "top_p": 0.8,
    "max_tokens": 1536,
    "route_profile_id": 1,
    "route_profile_name": "8B",
    "route_source": "system",
}


class FakeTransport:
    def __init__(self, plan: dict) -> None:
        self.plan = plan
        self.calls: List[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return pl.PlannerTransportResult(
            text=json.dumps(self.plan, ensure_ascii=False), latency_ms=5, prompt_tokens=100,
            completion_tokens=40, finish_reason="stop",
        )


QUERY_PLAN = {
    "version": "3.0",
    "original_query": "q",
    "conditions": [
        base.TIME_2019,
        base.ME,
        base.FRIEND,
        base.SCENE,
        base.ACTIVITY,
    ],
    "expression": {"op": "AND", "children": [{"ref": "time"}, {"ref": "me"}, {"ref": "friend"}, {"ref": "scene"}, {"ref": "activity"}]},
}


def _engine(world, plan=None, self_person_id=15, settings=None, embedder=None, cache=None, resolver=None):
    transport = FakeTransport(plan or QUERY_PLAN)
    engine = V3SearchEngine(
        world["db"],
        project_id=1,
        settings=settings or V3SearchSettings(),
        planner=pl.V3QueryPlanner(transport=transport),
        planner_settings=PLANNER_SETTINGS,
        embed_cfg=CFG,
        now=NOW,
        self_person_resolver=resolver if resolver is not None else (lambda project_id: self_person_id),
        embed_fn=cache if cache is not None else (embedder or world["embedder"]),
        legacy_fallback=False,
        session_factory=world["factory"],
    )
    return engine, transport


def test_engine_end_to_end_returns_grouped_results_with_one_planner_call(world) -> None:
    engine, transport = _engine(world)
    outcome = engine.search("q")
    assert outcome.planner.invocation_count == 1 and len(transport.calls) == 1
    assert outcome.search_status == STATUS_COMPLETE
    assert outcome.matched_ids == [201]
    assert sorted(outcome.partial_ids) == [202, 204, 205, 207]
    assert outcome.counts_exact is True

    response = build_response(world["db"], outcome, page=1, page_size=10)
    assert response["search_version"] == "v3" and response["search_status"] == "complete"
    assert response["matched_count"] == 1 and response["partial_match_count"] == 4
    assert response["total"] == 5 and response["counts_exact"] is True and response["partial_count_exact"] is False
    # matched first; partial matches follow by how many necessary conditions they satisfy
    assert [item["photo_id"] for item in response["items"]] == [201, 205, 202, 204, 207]
    assert [item["photo_id"] for item in response["partial_results"]] == [205, 202, 204, 207]
    first = response["items"][0]
    # V2-compatible item shape
    for key in ("photo_id", "file_name", "thumbnail_url", "updated_at", "caption", "matched_tags", "score",
                "camera_make", "iso", "city", "face_count", "evidence_level", "matched_people"):
        assert key in first, key
    assert first["match_group"] == "matched" and first["evidence_level"] == "A"
    assert set(first["conditions"]) == {"matched", "unknown", "conflict"}
    assert first["conditions"]["matched"] == ["time", "me", "friend", "scene", "activity"]
    assert {label["text"] for label in first["matched_conditions"]} >= {"海边", "放风筝", "我", "苗苗"}
    assert {person["display_name"] for person in first["matched_people"]} == {"我", "苗苗"}
    partial = next(item for item in response["items"] if item["photo_id"] == 204)
    assert partial["match_group"] == "partial_match" and partial["evidence_level"] == "B"
    assert partial["conditions"]["unknown"] == ["time", "friend"]  # no capture time, only one of the two people

    interpretation = response["interpretation"]
    assert interpretation["logic"].startswith("(")
    by_id = {item["id"]: item for item in interpretation["conditions"]}
    assert by_id["time"]["requirement"] == "required" and by_id["time"]["text"] == "year:2019"
    assert by_id["scene"]["facet"] == "scene" and by_id["scene"]["text"] == "海边"
    assert by_id["me"]["grounding_status"] == "resolved" and interpretation["unbound"] == []


def test_pagination_is_stable_and_covers_every_candidate_once(world) -> None:
    engine, _ = _engine(world)
    outcome = engine.search("q")
    first = build_response(world["db"], outcome, page=1, page_size=2)
    second = build_response(world["db"], outcome, page=2, page_size=2)
    third = build_response(world["db"], outcome, page=3, page_size=2)
    ids = [item["photo_id"] for page in (first, second, third) for item in page["items"]]
    assert ids == [201, 205, 202, 204, 207] and len(ids) == len(set(ids))
    assert third["items"] and build_response(world["db"], outcome, page=4, page_size=2)["items"] == []


def test_plan_cache_skips_the_second_planner_call_but_grounding_is_redone(world) -> None:
    transport = FakeTransport(QUERY_PLAN)
    shared_planner = pl.V3QueryPlanner(transport=transport)
    common = dict(project_id=1, settings=V3SearchSettings(), planner=shared_planner, planner_settings=PLANNER_SETTINGS,
                  embed_cfg=CFG, now=NOW, embed_fn=world["embedder"], legacy_fallback=False)
    first = V3SearchEngine(world["db"], self_person_resolver=lambda project_id: 15, **common).search("q")
    second = V3SearchEngine(world["db"], self_person_resolver=lambda project_id: None, **common).search("q")
    assert len(transport.calls) == 1
    assert first.planner.cache_hit is False and second.planner.cache_hit is True
    assert first.matched_ids == [201] and second.matched_ids == []  # grounding is never cached with the plan


def test_embedding_cache_reuses_query_vectors_across_searches(world) -> None:
    cache = EmbeddingCache(world["embedder"], ttl_seconds=60)
    engine, _ = _engine(world, cache=cache)
    engine.search("q")
    calls_after_first = len(world["embedder"].calls)
    engine.search("q")
    assert len(world["embedder"].calls) == calls_after_first
    assert cache.stats()["hits"] > 0


def test_degraded_plan_is_executed_and_flagged(world) -> None:
    class Broken:
        def __call__(self, **kwargs):
            raise pl.PlannerTransportError("connection refused")

    engine = V3SearchEngine(
        world["db"], project_id=1, settings=V3SearchSettings(),
        planner=pl.V3QueryPlanner(transport=Broken()), planner_settings=PLANNER_SETTINGS, embed_cfg=CFG, now=NOW,
        self_person_resolver=lambda project_id: 15, embed_fn=world["embedder"], legacy_fallback=False,
    )
    outcome = engine.search("q")
    assert outcome.search_status == STATUS_DEGRADED
    assert any("query plan degraded" in item for item in outcome.warnings)
    assert outcome.plan.model_dump()["conditions"][0]["kind"] == "semantic"
    response = build_response(world["db"], outcome)
    assert response["search_status"] == "degraded" and response["warnings"]


def test_unbound_self_is_visible_in_the_interpretation(world) -> None:
    engine, _ = _engine(world, resolver=(lambda project_id: None))
    response = build_response(world["db"], engine.search("q"))
    unbound = response["interpretation"]["unbound"]
    assert unbound == [{"condition_id": "me", "entity_type": "person", "reference": "self", "code": "self_person_not_configured"}]
    assert response["matched_count"] == 0


def test_or_takes_the_best_branch_and_does_not_penalise_the_other(world) -> None:
    plan = {
        "version": "3.0",
        "original_query": "q",
        "conditions": [base.SCENE, base.ACTIVITY],
        "expression": {"op": "OR", "children": [{"ref": "scene"}, {"ref": "activity"}]},
    }
    engine, _ = _engine(world, plan=plan)
    outcome = engine.search("q")
    assert sorted(outcome.matched_ids) == [201, 202, 203, 204, 205]
    both = outcome.breakdowns[201].required_strength
    scene_only = outcome.breakdowns[202].required_strength
    activity_only = outcome.breakdowns[205].required_strength
    assert both >= scene_only - 1e-9 and both >= activity_only - 1e-9
    assert scene_only > 0.4 and activity_only > 0.4


def test_and_uses_the_weakest_necessary_semantic_condition(world) -> None:
    plan = {
        "version": "3.0",
        "original_query": "q",
        "conditions": [base.SCENE, base.ACTIVITY],
        "expression": {"op": "AND", "children": [{"ref": "scene"}, {"ref": "activity"}]},
    }
    engine, _ = _engine(world, plan=plan)
    outcome = engine.search("q")
    breakdown = outcome.breakdowns[201]
    # no time condition in this plan: 203 (another year) and 204 (no time) match too
    assert outcome.matched_ids == [204, 203, 201]
    assert breakdown.semantic_coverage == 1.0 and breakdown.weakest_required_semantic == breakdown.semantic_strength
    # a photo that only satisfies half of the semantics is partial and scores lower
    assert outcome.breakdowns[202].score < breakdown.score and outcome.breakdowns[202].semantic_coverage == 0.5
    assert sorted(outcome.partial_ids) == [202, 205]  # 205 misses the scene, 202 the activity


def test_sort_by_capture_time_is_deterministic_with_missing_dates_last(world) -> None:
    plan = {
        "version": "3.0",
        "original_query": "q",
        "conditions": [base.SCENE],
        "expression": {"ref": "scene"},
        "sort": {"field": "taken_at", "direction": "desc"},
    }
    engine, _ = _engine(world, plan=plan)
    outcome = engine.search("q")
    # the plan has no time condition, so the photo without a capture time matches as well and sorts last
    assert outcome.matched_ids == [203, 202, 201, 204]


def test_preferences_raise_the_score_without_deciding_eligibility(world) -> None:
    plan = {
        "version": "3.0",
        "original_query": "q",
        "conditions": [base.SCENE, base.ACTIVITY],
        "expression": {"ref": "scene"},
        "preferences": [{"ref": "activity"}],
    }
    engine, _ = _engine(world, plan=plan)
    outcome = engine.search("q")
    assert sorted(outcome.matched_ids) == [201, 202, 203, 204]
    assert outcome.breakdowns[201].preference_score > outcome.breakdowns[202].preference_score
    assert outcome.breakdowns[202].preference_score == 0.0
    assert outcome.partial_ids == []  # 205's scene is unknown with no positive evidence for the required condition


def test_weights_come_from_settings_and_sum_is_normalised(world) -> None:
    plan = parse_query_plan(QUERY_PLAN).plan
    engine, _ = _engine(world)
    outcome = engine.search("q")
    heavy = Ranker(V3SearchSettings(weights=RankingWeights(preference=1.0))).rank(plan, outcome.evaluations)
    assert all(0.0 <= item.score <= 1.0 for item in heavy.values())
    light = Ranker(V3SearchSettings(weights=RankingWeights())).rank(plan, outcome.evaluations)
    assert light[201].score > light[202].score >= light[205].score


def test_debug_trace_explains_the_search_and_limits_evidence(world) -> None:
    engine, _ = _engine(world)
    outcome = engine.search("q")
    trace = build_debug(outcome, trace_id="t1", include_evidence=True, sample_photo_ids=[201, 202])
    assert trace["search_version"] == "v3" and trace["planner"]["invocation_count"] == 1
    assert trace["execution_plan"]["strict_scope"] == ["time", "me", "friend"]
    assert trace["retrieval"]["merged_candidates"] == 6 and trace["retrieval"]["rescored_candidates"] == 6
    assert trace["evaluation"]["matched"] == 1 and trace["evaluation"]["partial_match"] == 4
    assert set(trace["latency_ms"]) >= {"planner", "grounding", "execution", "evaluation", "ranking", "total"}
    assert [row["photo_id"] for row in trace["evidence_sample"]] == [201, 202]
    assert trace["evidence_sample"][0]["evidence"]["scene"]["status"] == "matched"
    without = build_debug(outcome, trace_id="t2")
    assert "evidence_sample" not in without


# ── Time budget ─────────────────────────────────────────────────────────────


class ManualClock:
    """The engine's clock, moved forward by hand."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TimedTransport:
    """A planner answer that costs ``seconds`` of the search, or times out after them."""

    def __init__(self, clock: ManualClock, plan: dict, seconds: float, *, timed_out: bool = False) -> None:
        self._clock = clock
        self._plan = plan
        self._seconds = seconds
        self._timed_out = timed_out
        self.calls: List[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        self._clock.advance(self._seconds)
        if self._timed_out:
            raise pl.PlannerTimeoutError("planner request timed out")
        return pl.PlannerTransportResult(
            text=json.dumps(self._plan, ensure_ascii=False), latency_ms=int(self._seconds * 1000), prompt_tokens=100,
            completion_tokens=40, finish_reason="stop",
        )


def _timed_engine(world, clock: ManualClock, transport, settings=None):
    """Engine on ``clock``. Every embedding call costs half a second; the time
    each call was allowed is recorded."""
    allowed: List[float] = []

    def embedder(texts, **kwargs):
        allowed.append(float(kwargs.get("timeout_seconds") or -1))
        clock.advance(0.5)
        return world["embedder"](list(texts), **kwargs)

    engine = V3SearchEngine(
        world["db"], project_id=1, settings=settings or V3SearchSettings(),
        planner=pl.V3QueryPlanner(transport=transport), planner_settings=PLANNER_SETTINGS,
        # the embedding client would wait up to 60 s: the budget has to cap it
        embed_cfg=dict(CFG, timeout_seconds=60), now=NOW, self_person_resolver=lambda project_id: 15,
        embed_fn=embedder, legacy_fallback=False, clock=clock,
    )
    return engine, allowed


def test_a_timed_out_planner_still_leaves_time_for_the_degraded_retrieval(world) -> None:
    # The planner may wait longer than the whole budget of 15 s before it gives up.
    clock = ManualClock()
    transport = TimedTransport(clock, QUERY_PLAN, seconds=30, timed_out=True)
    engine, allowed = _timed_engine(world, clock, transport)
    outcome = engine.search("海边放风筝")  # the degraded plan searches the raw query text
    assert len(transport.calls) == 1 and outcome.degraded
    assert str(outcome.planner.reason).endswith("PLANNER_TIMEOUT")
    assert outcome.execution.candidate_ids and (outcome.matched_ids or outcome.partial_ids)  # photos are still found
    assert not any("unavailable" in item for item in outcome.warnings), outcome.warnings
    assert outcome.execution.stats.deadline_exceeded is False
    assert allowed and all(0 < value <= V3SearchSettings().execution_min_seconds for value in allowed)


@pytest.mark.parametrize(
    "planner_seconds, window",
    [(0.1, 14.9), (8.0, 7.0), (12.0, 5.0)],  # most of the budget left, less than the window left, nothing left
)
def test_execution_gets_the_rest_of_the_budget_but_never_less_than_the_guaranteed_window(world, planner_seconds, window) -> None:
    clock = ManualClock()
    transport = TimedTransport(clock, QUERY_PLAN, seconds=planner_seconds)
    engine, allowed = _timed_engine(world, clock, transport)
    outcome = engine.search("q")
    assert outcome.search_status == STATUS_COMPLETE and outcome.matched_ids == [201]
    assert allowed[0] == pytest.approx(window)


def test_the_planner_timeout_never_outlasts_the_search_budget(world) -> None:
    """R12: a 30 s route timeout is capped at budget - execution window (15 - 5)."""
    clock = ManualClock()
    transport = TimedTransport(clock, QUERY_PLAN, seconds=0.1)
    engine = V3SearchEngine(
        world["db"], project_id=1, settings=V3SearchSettings(), planner=pl.V3QueryPlanner(transport=transport),
        planner_settings=dict(PLANNER_SETTINGS, timeout_seconds=30), embed_cfg=CFG, now=NOW,
        self_person_resolver=lambda project_id: 15, embed_fn=world["embedder"], legacy_fallback=False, clock=clock,
    )
    engine.search("q")
    assert transport.calls and transport.calls[0]["timeout_seconds"] <= 10.0


def test_an_embedding_call_that_cannot_finish_in_time_is_never_started(world) -> None:
    clock = ManualClock()
    started: List[dict] = []

    def embedder(texts, **kwargs):
        started.append(dict(kwargs))
        return world["embedder"](list(texts))

    engine = V3SearchEngine(
        world["db"], project_id=1, settings=V3SearchSettings(), planner=pl.V3QueryPlanner(transport=FakeTransport(QUERY_PLAN)),
        planner_settings=PLANNER_SETTINGS, embed_cfg=CFG, now=NOW, self_person_resolver=lambda project_id: 15,
        embed_fn=embedder, legacy_fallback=False, clock=clock,
    )
    call = engine._budgeted_embed_fn(1010.0)
    for now in (1010.0, 1011.0):  # the deadline itself, and past it
        clock.now = now
        with pytest.raises(TimeoutError):
            call(["a"])
    assert started == []

    clock.now = 1008.0
    call(["a"], timeout_seconds=30)  # asks for more than is left: capped
    call(["b"], timeout_seconds=1)  # asks for less: kept
    call(["c"])  # asks for nothing: gets what is left
    assert [item["timeout_seconds"] for item in started] == [2.0, 1.0, 2.0]
