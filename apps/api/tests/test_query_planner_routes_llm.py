from __future__ import annotations

import os
from dataclasses import replace
from unittest.mock import MagicMock, patch

import httpx
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.config import settings as global_settings  # noqa: E402
from app.services.query_understanding_service import understand_query  # noqa: E402
from app.services.search.query_planner import llm_query_planner as lp  # noqa: E402
from app.services.search.query_planner.llm_client import (  # noqa: E402
    QueryPlannerClientError,
    QueryPlannerUnreachable,
    call_chat_completion,
)
from app.services.search.query_planner.presets import (  # noqa: E402
    get_planner_prompt_preset,
    normalise_planner_prompt_preset,
)
from app.services.search.settings_resolver import SearchSettingsResolver  # noqa: E402

_CALL = "app.services.search.query_planner.llm_query_planner.call_chat_completion"

ROUTE_ENDPOINT = "http://127.0.0.1:18099/v1"
ROUTE_MODEL = "Qwen3.8-27B-Query-Planner"
BASELINE_ENDPOINT = "http://127.0.0.1:18084/v1"
BASELINE_MODEL = "Qwen3-8B-Query-Planner"
LLM_JSON = '{"intent":"photo_search","lexical":{"required":["夜景"]},"confidence":0.9}'


def _route_settings(**overrides):
    values = dict(
        query_planner_enabled=True,
        query_planner_endpoint_url=ROUTE_ENDPOINT,
        query_planner_model_name=ROUTE_MODEL,
        query_planner_planner_version="v2",
        query_planner_prompt_preset="compact",
        query_planner_route_profile_id=7,
        query_planner_route_profile_name="本地 Qwen3.8-27B",
        query_planner_route_source="system_route",
    )
    values.update(overrides)
    return replace(SearchSettingsResolver.defaults(), **values)


# ── prompt presets ────────────────────────────────────────────────────────────


def test_preset_names_are_normalised_and_known_ones_resolve() -> None:
    assert normalise_planner_prompt_preset("") == "full"
    assert normalise_planner_prompt_preset(" Compact ") == "compact"
    assert get_planner_prompt_preset("full") is None
    assert get_planner_prompt_preset("nope") is None
    compact = get_planner_prompt_preset("compact")
    assert compact is not None
    assert "{{query}}" in compact["prompt_template"]
    assert compact["prompt_template"].rstrip().endswith("query: {{query}}")


def test_route_preset_supplies_the_prompts_and_is_recorded_in_debug() -> None:
    with patch(_CALL, return_value=LLM_JSON) as planner_call:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(),
            understander=understand_query,
            include_raw_output=True,
        )

    kwargs = planner_call.call_args.kwargs
    compact = get_planner_prompt_preset("compact")
    assert kwargs["system_prompt"] == compact["system_prompt"]
    assert kwargs["user_prompt"].startswith("current_date:")
    assert kwargs["user_prompt"].endswith("query: 夜景\n")
    assert kwargs["endpoint_url"] == ROUTE_ENDPOINT
    assert kwargs["model_name"] == ROUTE_MODEL
    assert plan.planner_debug["prompt_preset"] == "compact"
    assert plan.planner_debug["route_profile"] == "本地 Qwen3.8-27B"
    assert plan.planner_debug["route_source"] == "system_route"
    assert plan.planner_debug["planner_route"] == "llm"


def test_project_prompts_override_the_route_preset() -> None:
    settings = _route_settings(
        query_planner_system_prompt="项目自己的系统提示词",
        query_planner_prompt_template="自定义 {{query}}",
    )

    with patch(_CALL, return_value=LLM_JSON) as planner_call:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=settings,
            understander=understand_query,
            include_raw_output=True,
        )

    kwargs = planner_call.call_args.kwargs
    assert kwargs["system_prompt"] == "项目自己的系统提示词"
    assert kwargs["user_prompt"] == "自定义 夜景"
    assert plan.planner_debug["prompt_preset"] == "compact"


def test_full_preset_keeps_the_default_prompts() -> None:
    with patch(_CALL, return_value=LLM_JSON) as planner_call:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(query_planner_prompt_preset="full"),
            understander=understand_query,
            include_raw_output=True,
        )

    kwargs = planner_call.call_args.kwargs
    assert kwargs["system_prompt"] == lp._DEFAULT_V2_SYSTEM_PROMPT
    assert kwargs["user_prompt"].startswith("请生成 QueryPlan V2。")
    assert plan.planner_debug["prompt_preset"] == "full"


def test_unknown_preset_falls_back_to_default_prompts() -> None:
    with patch(_CALL, return_value=LLM_JSON) as planner_call:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(query_planner_prompt_preset="nope"),
            understander=understand_query,
            include_raw_output=True,
        )

    assert planner_call.call_args.kwargs["system_prompt"] == lp._DEFAULT_V2_SYSTEM_PROMPT
    assert plan.planner_debug["prompt_preset"] == "full"


# ── unreachable route ─────────────────────────────────────────────────────────


def _baseline_patch():
    return (
        patch.object(global_settings, "query_planner_base_url", BASELINE_ENDPOINT),
        patch.object(global_settings, "query_planner_alias", BASELINE_MODEL),
    )


def test_unreachable_route_is_retried_on_the_baseline_planner() -> None:
    calls: list[dict] = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        if kwargs["endpoint_url"] == ROUTE_ENDPOINT:
            raise QueryPlannerUnreachable(
                "Query planner endpoint unreachable: Connection refused"
            )
        return LLM_JSON

    endpoint_patch, alias_patch = _baseline_patch()
    with patch(_CALL, side_effect=fake_call), endpoint_patch, alias_patch:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(),
            understander=understand_query,
            include_raw_output=True,
        )

    assert len(calls) == 2
    assert calls[1]["endpoint_url"] == BASELINE_ENDPOINT
    assert calls[1]["model_name"] == BASELINE_MODEL
    # The baseline planner gets the default prompts, not the route's preset.
    assert calls[1]["system_prompt"] == lp._DEFAULT_V2_SYSTEM_PROMPT

    debug = plan.planner_debug
    assert debug["planner_route"] == "llm"
    assert debug["used_fallback"] is False
    assert debug["model"] == BASELINE_MODEL
    assert debug["route_profile"] == "本地 Qwen3.8-27B"
    assert debug["route_source"] == "system_route"
    assert debug["route_fallback"] == {
        "reason": "route_unreachable",
        "from_model": ROUTE_MODEL,
        "to_model": BASELINE_MODEL,
        "error": "Query planner endpoint unreachable: Connection refused",
    }


def test_unreachable_baseline_route_falls_back_to_rules_without_retry() -> None:
    def fake_call(**kwargs):
        raise QueryPlannerUnreachable("Query planner endpoint unreachable")

    endpoint_patch, alias_patch = _baseline_patch()
    with patch(_CALL, side_effect=fake_call) as planner_call, endpoint_patch, alias_patch:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(
                query_planner_endpoint_url=BASELINE_ENDPOINT + "/chat/completions",
                query_planner_model_name=BASELINE_MODEL,
            ),
            understander=understand_query,
            include_raw_output=True,
        )

    assert planner_call.call_count == 1
    assert plan.planner_debug["used_fallback"] is True
    assert plan.planner_debug["planner_route"] == "fallback_after_error"
    assert plan.planner_debug["fallback_reason"] == "planner_error:QueryPlannerUnreachable"
    assert plan.planner_debug["route_fallback"]["to_model"] == ""


def test_route_timeout_is_not_retried_on_another_route() -> None:
    def fake_call(**kwargs):
        raise QueryPlannerClientError("Query planner request timed out after 20s")

    endpoint_patch, alias_patch = _baseline_patch()
    with patch(_CALL, side_effect=fake_call) as planner_call, endpoint_patch, alias_patch:
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(),
            understander=understand_query,
            include_raw_output=True,
        )

    assert planner_call.call_count == 1
    assert plan.planner_debug["fallback_reason"] == "planner_timeout_fallback"
    assert "route_fallback" not in plan.planner_debug


def test_failing_baseline_after_route_fallback_reports_the_rule_fallback() -> None:
    def fake_call(**kwargs):
        if kwargs["endpoint_url"] == ROUTE_ENDPOINT:
            raise QueryPlannerUnreachable("Query planner endpoint unreachable")
        raise ValueError("Planner output does not contain a JSON object")

    endpoint_patch, alias_patch = _baseline_patch()
    with patch(_CALL, side_effect=fake_call):
        plan = lp.resolve_query_plan_llm_first(
            "夜景",
            project_id=1,
            settings=_route_settings(),
            understander=understand_query,
            include_raw_output=True,
        )

    assert plan.planner_debug["used_fallback"] is True
    assert plan.planner_debug["fallback_reason"] == "planner_error:ValueError"
    assert plan.planner_debug["route_fallback"]["from_model"] == ROUTE_MODEL


def test_baseline_settings_are_none_when_no_baseline_is_configured() -> None:
    with patch.object(global_settings, "query_planner_base_url", ""), patch.object(
        global_settings, "query_planner_alias", ""
    ):
        assert lp._baseline_route_settings(_route_settings()) is None


# ── client error classification ───────────────────────────────────────────────


def _client_kwargs() -> dict:
    return {
        "endpoint_url": ROUTE_ENDPOINT,
        "api_key": "",
        "model_name": ROUTE_MODEL,
        "system_prompt": "system",
        "user_prompt": "user",
        "temperature": 0.0,
        "top_p": 0.8,
        "max_tokens": 512,
        "timeout_seconds": 5,
    }


def test_transport_failure_is_reported_as_unreachable() -> None:
    mock_client = MagicMock()
    mock_client.post.side_effect = httpx.ConnectError(
        "Connection refused",
        request=httpx.Request("POST", ROUTE_ENDPOINT + "/chat/completions"),
    )

    with patch(
        "app.services.search.query_planner.llm_client._get_http_client",
        return_value=mock_client,
    ):
        with pytest.raises(QueryPlannerUnreachable, match="unreachable"):
            call_chat_completion(**_client_kwargs())

    assert issubclass(QueryPlannerUnreachable, QueryPlannerClientError)


def test_timeout_is_a_client_error_but_not_unreachable() -> None:
    mock_client = MagicMock()
    mock_client.post.side_effect = httpx.ReadTimeout(
        "timed out",
        request=httpx.Request("POST", ROUTE_ENDPOINT + "/chat/completions"),
    )

    with patch(
        "app.services.search.query_planner.llm_client._get_http_client",
        return_value=mock_client,
    ):
        with pytest.raises(QueryPlannerClientError, match="timed out") as exc_info:
            call_chat_completion(**_client_kwargs())

    assert not isinstance(exc_info.value, QueryPlannerUnreachable)


# ── query plan cache bypass (planner route comparison) ───────────────────────


def test_plan_cache_reuses_a_plan_for_the_same_route_and_query() -> None:
    lp._QUERY_PLAN_CACHE.clear()
    try:
        with patch(_CALL, return_value=LLM_JSON) as planner_call:
            first = lp.resolve_query_plan_llm_first(
                "夜景 计划缓存",
                project_id=1,
                settings=_route_settings(),
                understander=understand_query,
            )
            second = lp.resolve_query_plan_llm_first(
                "夜景 计划缓存",
                project_id=1,
                settings=_route_settings(),
                understander=understand_query,
            )
    finally:
        lp._QUERY_PLAN_CACHE.clear()

    assert planner_call.call_count == 1
    assert second.planner_debug["latency_ms"] == first.planner_debug["latency_ms"]


def test_plan_cache_bypass_never_reads_or_writes_the_plan_cache() -> None:
    lp._QUERY_PLAN_CACHE.clear()
    try:
        with patch(_CALL, return_value=LLM_JSON) as planner_call:
            bypass = _route_settings(query_planner_plan_cache_bypass=True)
            lp.resolve_query_plan_llm_first(
                "夜景 计划缓存",
                project_id=1,
                settings=bypass,
                understander=understand_query,
            )
            lp.resolve_query_plan_llm_first(
                "夜景 计划缓存",
                project_id=1,
                settings=bypass,
                understander=understand_query,
            )
            assert planner_call.call_count == 2
            assert len(lp._QUERY_PLAN_CACHE) == 0

            # A normal search must not pick up anything from a bypassed run.
            lp.resolve_query_plan_llm_first(
                "夜景 计划缓存",
                project_id=1,
                settings=_route_settings(),
                understander=understand_query,
            )
            assert planner_call.call_count == 3
    finally:
        lp._QUERY_PLAN_CACHE.clear()


def test_compare_route_settings_bypass_both_caches() -> None:
    from types import SimpleNamespace

    from app.services.query_planner_routes_service import _route_settings

    profile = SimpleNamespace(
        id=7,
        name="本地 Qwen3.8-27B",
        provider="llama-server",
        endpoint_url=ROUTE_ENDPOINT,
        api_key="",
        model_name=ROUTE_MODEL,
        model_params_json={"planner_prompt_preset": "compact"},
        timeout_seconds=30,
    )
    settings = _route_settings(SearchSettingsResolver.defaults(), profile)

    assert settings.query_planner_plan_cache_bypass is True
    assert settings.search_result_cache_ttl_seconds == 0
    assert settings.query_planner_route_source == "compare"
