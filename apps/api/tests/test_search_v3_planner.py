"""V3 planner tests. The transport is always a fake: these prove the pipeline
(caching, repair, budget, routing, degradation), not model quality."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.services.search.v3 import planner as pl
from app.services.search.v3.benchmark import load_query_set
from app.services.search.v3.plan_validator import parse_query_plan
from app.services.search.v3.planner_prompt import (
    PRESETS,
    _EXAMPLE_1,
    _EXAMPLE_2,
    _EXAMPLE_3,
    _EXAMPLE_4,
    build_system_prompt,
    build_user_prompt,
)
from app.services.search.v3.planner_transport import (
    PlannerOutputTruncated,
    PlannerTimeoutError,
    PlannerTransportError,
    PlannerUnreachableError,
    call_planner_endpoint,
    normalize_chat_url,
)

NOW = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)
SETTINGS = {
    "enabled": True,
    "endpoint_url": "http://127.0.0.1:18084/v1",
    "api_key": "secret-key-must-not-leak",
    "model_name": "planner-model",
    "timeout_seconds": 20,
    "route_profile_id": 3,
    "route_profile_name": "8B",
    "route_source": "system_route",
}
BASELINE = pl.PlannerTarget(endpoint_url="http://127.0.0.1:18999/v1", model_name="baseline-model")


def plan_json(query: str, concept: str = "夜景") -> str:
    plan = {
        "version": "3.0",
        "original_query": query,
        "conditions": [{"id": "c1", "kind": "semantic", "facet": "scene", "concept": concept,
                        "retrieval_queries": ["城市夜景"]}],
        "expression": {"op": "AND", "children": [{"ref": "c1"}]},
        "preferences": [],
        "scope": "photo",
        "sort": {"field": "relevance", "direction": "desc"},
    }
    return json.dumps(plan, ensure_ascii=False)


class FakeTransport:
    """Returns queued results in order; records every call."""

    def __init__(self, *items) -> None:
        self.queue = list(items)
        self.calls: list = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if not self.queue:
            raise AssertionError("fake transport has no queued response")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return pl.PlannerTransportResult(
            text=item, latency_ms=4, prompt_tokens=120, completion_tokens=60, finish_reason="stop"
        )


def test_success_is_one_invocation_without_repair() -> None:
    transport = FakeTransport(plan_json("山顶的云海"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("山顶的云海", settings=SETTINGS, now=NOW)

    assert outcome.degraded is False
    assert outcome.plan.original_query == "山顶的云海"
    assert outcome.diagnostics.invocation_count == 1
    assert outcome.diagnostics.repair_count == 0
    assert outcome.diagnostics.status == "success"
    assert outcome.diagnostics.prompt_tokens == 120 and outcome.diagnostics.completion_tokens == 60
    assert outcome.diagnostics.route_profile_name == "8B"
    # json_object mode by default: the strict schema is opt-in (see planner.py).
    assert transport.calls[0]["json_schema"] is None


def test_strict_json_schema_is_opt_in_and_never_sent_on_repair() -> None:
    transport = FakeTransport("not json", plan_json("山顶的云海"))
    outcome = pl.V3QueryPlanner(transport=transport, send_json_schema=True).plan(
        "山顶的云海", settings=SETTINGS, now=NOW
    )

    assert outcome.degraded is False
    assert "GroupNode" in transport.calls[0]["json_schema"]["$defs"]
    assert transport.calls[1]["json_schema"] is None
    assert pl.DEFAULT_SEND_JSON_SCHEMA is False


def test_plan_cache_skips_transport_and_expires_across_dates() -> None:
    transport = FakeTransport(plan_json("夜景"), plan_json("夜景"))
    planner = pl.V3QueryPlanner(transport=transport)

    first = planner.plan("夜景", settings=SETTINGS, now=NOW, project_id=1)
    second = planner.plan("夜景", settings=SETTINGS, now=NOW, project_id=1)

    assert first.diagnostics.cache_hit is False
    assert second.diagnostics.cache_hit is True and second.diagnostics.invocation_count == 0
    assert len(transport.calls) == 1

    # Relative time must not survive the local date; the timezone decides the date.
    next_day = planner.plan("夜景", settings=SETTINGS, now=NOW + timedelta(days=1), project_id=1)
    assert next_day.diagnostics.cache_hit is False and len(transport.calls) == 2


def test_cache_is_scoped_by_project_model_and_endpoint() -> None:
    transport = FakeTransport(*[plan_json("夜景")] * 4)
    planner = pl.V3QueryPlanner(transport=transport)

    planner.plan("夜景", settings=SETTINGS, now=NOW, project_id=1)
    planner.plan("夜景", settings=SETTINGS, now=NOW, project_id=2)
    other_model = dict(SETTINGS, model_name="other-model")
    planner.plan("夜景", settings=other_model, now=NOW, project_id=1)
    planner.plan("夜景", settings=other_model, now=NOW, project_id=1)

    assert len(transport.calls) == 3  # project 2 and the other model miss; the repeat hits


def test_invalid_json_is_repaired_once() -> None:
    transport = FakeTransport("sorry, I cannot", plan_json("森林"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("森林", settings=SETTINGS, now=NOW)

    assert outcome.degraded is False
    assert outcome.diagnostics.invocation_count == 2 and outcome.diagnostics.repair_count == 1
    assert "Previous output" in transport.calls[1]["user_prompt"]
    assert transport.calls[1]["json_schema"] is None


def test_schema_violation_is_repaired_with_the_issue_list() -> None:
    broken = plan_json("湖边")
    broken = broken.replace('"c1"', '"c9"', 1)  # condition id renamed, the reference now dangles
    transport = FakeTransport(broken, plan_json("湖边"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("湖边", settings=SETTINGS, now=NOW)

    assert outcome.degraded is False
    assert "unknown_reference" in transport.calls[1]["user_prompt"]


def test_repair_failure_degrades_explicitly() -> None:
    transport = FakeTransport("{not json", "{still not json")
    outcome = pl.V3QueryPlanner(transport=transport).plan("小溪", settings=SETTINGS, now=NOW)

    assert outcome.degraded is True
    assert outcome.reason == "schema_validation_failed"
    assert outcome.diagnostics.invocation_count == 2 and outcome.diagnostics.repair_count == 1
    assert outcome.diagnostics.status == "degraded"
    assert outcome.diagnostics.issues[0]["code"] == "invalid_json"


def test_degraded_plan_is_the_raw_query_and_claims_nothing() -> None:
    transport = FakeTransport("{", "{")
    outcome = pl.V3QueryPlanner(transport=transport).plan("海边日落", settings=SETTINGS, now=NOW)

    conditions = outcome.plan.conditions
    assert len(conditions) == 1 and conditions[0].kind == "semantic"
    assert conditions[0].concept == "海边日落"
    assert outcome.plan.required_condition_ids() == ["c1"]
    assert outcome.diagnostics.normalizations == []


def test_truncated_output_is_never_repaired() -> None:
    transport = FakeTransport(PlannerOutputTruncated('{"version": "3.0", "conditions": [', 1536))
    outcome = pl.V3QueryPlanner(transport=transport).plan("篝火", settings=SETTINGS, now=NOW)

    assert outcome.degraded is True and outcome.reason == "output_truncated"
    assert outcome.diagnostics.truncated is True
    assert outcome.diagnostics.invocation_count == 1 and outcome.diagnostics.repair_count == 0
    assert len(transport.calls) == 1


def test_unreachable_primary_route_falls_back_to_baseline_once() -> None:
    transport = FakeTransport(PlannerUnreachableError("connection refused"), plan_json("梯田"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("梯田", settings=SETTINGS, now=NOW, baseline_target=BASELINE)

    assert outcome.degraded is False
    assert outcome.diagnostics.route_used == "baseline"
    assert outcome.diagnostics.model == "baseline-model"
    assert outcome.diagnostics.invocation_count == 2
    assert transport.calls[1]["endpoint_url"] == BASELINE.endpoint_url


def test_all_routes_unavailable_degrades_with_the_last_reason() -> None:
    transport = FakeTransport(PlannerUnreachableError("a"), PlannerUnreachableError("b"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("梯田", settings=SETTINGS, now=NOW, baseline_target=BASELINE)

    assert outcome.degraded is True and outcome.reason == "planner_unavailable"
    assert outcome.diagnostics.invocation_count == 2


def test_same_endpoint_baseline_is_not_retried() -> None:
    transport = FakeTransport(PlannerUnreachableError("down"))
    same = pl.PlannerTarget(endpoint_url=SETTINGS["endpoint_url"], model_name=SETTINGS["model_name"])
    outcome = pl.V3QueryPlanner(transport=transport).plan("梯田", settings=SETTINGS, now=NOW, baseline_target=same)

    assert outcome.degraded is True and outcome.reason == "planner_unavailable"
    assert len(transport.calls) == 1


def test_timeout_degrades_and_stops() -> None:
    transport = FakeTransport(PlannerTimeoutError("timed out"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("梯田", settings=SETTINGS, now=NOW, baseline_target=BASELINE)

    assert outcome.degraded is True and outcome.reason == "planner_timeout"
    assert len(transport.calls) == 1


def test_over_limit_plan_is_unsupported_without_repair() -> None:
    conditions = [{"id": f"c{i}", "kind": "semantic", "concept": f"概念{i}"} for i in range(1, 18)]
    raw = {"version": "3.0", "original_query": "x", "conditions": conditions,
           "expression": {"op": "AND", "children": [{"ref": item["id"]} for item in conditions]},
           "preferences": []}
    transport = FakeTransport(json.dumps(raw, ensure_ascii=False))
    outcome = pl.V3QueryPlanner(transport=transport).plan("很多条件", settings=SETTINGS, now=NOW, baseline_target=BASELINE)

    assert outcome.degraded is True and outcome.reason == "unsupported_query"
    assert outcome.diagnostics.repair_count == 0 and len(transport.calls) == 1
    assert "too_many_conditions" in outcome.diagnostics.error


def test_disabled_or_unconfigured_planner_degrades() -> None:
    transport = FakeTransport()
    outcome = pl.V3QueryPlanner(transport=transport).plan("夜景", settings=dict(SETTINGS, enabled=False), now=NOW)

    assert outcome.degraded is True and outcome.reason == "planner_disabled"
    assert transport.calls == []


def test_empty_query_is_unsupported() -> None:
    outcome = pl.V3QueryPlanner(transport=FakeTransport()).plan("   ", settings=SETTINGS, now=NOW)
    assert outcome.degraded is True and outcome.reason == "unsupported_query"


class _Clock:
    def __init__(self, *values: float) -> None:
        self.values = list(values)

    def __call__(self) -> float:
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]


def test_attempts_share_one_total_time_budget() -> None:
    transport = FakeTransport("not json")
    clock = _Clock(0.0, 0.0, 20.5)  # start, budget check, after the 20.5 s attempt
    planner = pl.V3QueryPlanner(transport=transport, monotonic=clock, cache=pl.PlanCache(monotonic=lambda: 0.0))

    # The first answer is unusable JSON, but only 0.5 s of budget would remain.
    outcome = planner.plan("夜景", settings=SETTINGS, now=NOW)

    assert transport.calls[0]["timeout_seconds"] == 20.0
    assert outcome.degraded is True and outcome.reason == "planner_timeout"
    assert outcome.diagnostics.repair_count == 0 and len(transport.calls) == 1


def test_baseline_attempt_gets_only_the_remaining_budget() -> None:
    transport = FakeTransport(PlannerUnreachableError("down"), plan_json("a"))
    clock = _Clock(0.0, 0.0, 2.0)
    planner = pl.V3QueryPlanner(transport=transport, monotonic=clock, cache=pl.PlanCache(monotonic=lambda: 0.0))

    outcome = planner.plan("夜景", settings=SETTINGS, now=NOW, baseline_target=BASELINE)

    assert outcome.degraded is False
    assert transport.calls[0]["timeout_seconds"] == 20.0
    assert transport.calls[1]["timeout_seconds"] == 18.0


def test_diagnostics_never_contain_the_api_key() -> None:
    transport = FakeTransport(PlannerUnreachableError("down"), plan_json("a"))
    outcome = pl.V3QueryPlanner(transport=transport).plan("夜景", settings=SETTINGS, now=NOW, baseline_target=BASELINE)

    dumped = json.dumps(outcome.diagnostics.to_dict(), ensure_ascii=False, default=str)
    assert "secret-key-must-not-leak" not in dumped
    assert "planner_timeout" == pl.FailureReason.PLANNER_TIMEOUT.value
    assert "api_key" not in dumped


@pytest.mark.parametrize("preset", PRESETS)
def test_benchmark_queries_never_appear_in_the_prompt(preset: str) -> None:
    transport = FakeTransport(plan_json("x"), plan_json("x"))
    planner = pl.V3QueryPlanner(transport=transport, preset=preset)
    system_prompt = build_system_prompt(preset)

    planner.plan("任意请求", settings=SETTINGS, now=NOW)
    planner.plan("另一个请求", settings=SETTINGS, now=NOW)
    sent_prompt = transport.calls[0]["system_prompt"] + transport.calls[0]["user_prompt"]

    for query in load_query_set().queries:
        assert query.query not in system_prompt, query.query_id
        assert query.query not in sent_prompt, query.query_id


def test_prompt_examples_are_valid_plans_and_the_date_is_dynamic() -> None:
    for example in (_EXAMPLE_1, _EXAMPLE_2, _EXAMPLE_3, _EXAMPLE_4):
        assert parse_query_plan(example).ok

    system_prompt = build_system_prompt("full")
    assert "2026-12-09" not in system_prompt  # the date stays out of the cacheable prefix
    assert "Today is 2026-12-09" in build_user_prompt("夜景", now=NOW, timezone="Asia/Shanghai")


# ── Transport ───────────────────────────────────────────────────────────────
def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), timeout=5.0)


def _ok_body(text: str, finish_reason: str = "stop") -> dict:
    return {
        "choices": [{"message": {"content": text}, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 22},
    }


def test_normalize_chat_url() -> None:
    assert normalize_chat_url("http://h:1/v1") == "http://h:1/v1/chat/completions"
    assert normalize_chat_url("http://h:1/v1/") == "http://h:1/v1/chat/completions"
    assert normalize_chat_url("http://h:1/v1/chat/completions") == "http://h:1/v1/chat/completions"
    assert normalize_chat_url("http://h:1/v1/completions") == "http://h:1/v1/chat/completions"
    assert normalize_chat_url("") == ""


def test_transport_reports_usage_and_truncation() -> None:
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_ok_body('{"ok": true}'))

    result = call_planner_endpoint(
        endpoint_url="http://p/v1", api_key="k", model_name="m", system_prompt="s", user_prompt="u",
        json_schema={"type": "object"}, http_client=_client(handler),
    )
    assert (result.text, result.prompt_tokens, result.completion_tokens) == ('{"ok": true}', 11, 22)
    assert result.response_mode == "json_schema"
    assert seen[0]["response_format"]["json_schema"]["name"] == "query_plan_v3"

    truncated = _client(lambda request: httpx.Response(200, json=_ok_body('{"version":', "length")))
    with pytest.raises(PlannerOutputTruncated):
        call_planner_endpoint(
            endpoint_url="http://p/v1", api_key="", model_name="m", system_prompt="s", user_prompt="u",
            http_client=truncated,
        )


def test_transport_steps_down_the_response_format_ladder_on_400() -> None:
    modes: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        mode = json.loads(request.content).get("response_format", {}).get("type", "plain")
        modes.append(mode)
        if mode == "json_schema":
            return httpx.Response(400, text="response_format json_schema is not supported")
        if mode == "json_object":
            return httpx.Response(400, text="unknown field response_format")
        return httpx.Response(200, json=_ok_body("{}"))

    result = call_planner_endpoint(
        endpoint_url="http://p/v1", api_key="", model_name="m", system_prompt="s", user_prompt="u",
        json_schema={"type": "object"}, http_client=_client(handler),
    )
    assert modes == ["json_schema", "json_object", "plain"]
    assert result.response_mode == "plain"


def test_transport_maps_timeout_unreachable_and_http_errors() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    common = dict(endpoint_url="http://p/v1", api_key="", model_name="m", system_prompt="s", user_prompt="u")
    with pytest.raises(PlannerTimeoutError):
        call_planner_endpoint(http_client=_client(timeout), **common)
    with pytest.raises(PlannerUnreachableError):
        call_planner_endpoint(http_client=_client(refused), **common)
    with pytest.raises(PlannerTransportError) as error:
        call_planner_endpoint(http_client=_client(lambda r: httpx.Response(500, text="boom")), **common)
    assert "HTTP 500" in str(error.value)
    with pytest.raises(PlannerTransportError):
        call_planner_endpoint(endpoint_url="", api_key="", model_name="m", system_prompt="s", user_prompt="u")


def test_extract_json_object_tolerates_fences_and_prose() -> None:
    fenced = "```json\n{\"a\": {\"b\": 1}}\n```"
    prose = 'Here is the plan: {"a": {"b": "}"}} hope it helps'
    assert pl.extract_json_object(fenced) == {"a": {"b": 1}}
    assert pl.extract_json_object(prose) == {"a": {"b": "}"}}
    assert pl.extract_json_object("no json here") is None
    assert pl.extract_json_object("[1, 2]") is None
