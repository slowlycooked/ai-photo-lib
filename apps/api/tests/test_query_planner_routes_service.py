from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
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

from app.services import query_planner_routes_service as svc  # noqa: E402
from app.services.search.settings_resolver import SearchSettingsResolver  # noqa: E402

BASE_ENDPOINT = "http://127.0.0.1:18084/v1"
BASE_MODEL = "Qwen3-8B-Query-Planner"
ROUTE_ENDPOINT = "http://127.0.0.1:18085/v1"
ROUTE_MODEL = "Qwen3.8-27B-Query-Planner"


def _profile(**overrides) -> SimpleNamespace:
    values = dict(
        id=3,
        name="本地 Qwen3-8B",
        capability="query_planner",
        provider="llama-server",
        endpoint_url=BASE_ENDPOINT,
        api_key=None,
        model_name=BASE_MODEL,
        model_params_json=None,
        timeout_seconds=20,
        enabled=True,
        visible_to_projects=True,
        is_default=True,
        created_at=datetime(2026, 12, 1),
        updated_at=datetime(2026, 12, 1),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


ROUTE_27B = dict(
    id=4,
    name="本地 Qwen3.8-27B",
    endpoint_url=ROUTE_ENDPOINT,
    model_name=ROUTE_MODEL,
    model_params_json={"planner_prompt_preset": "compact"},
    timeout_seconds=30,
    is_default=False,
)


def _db_returning_first(value) -> MagicMock:
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = value
    return db


def _db_returning_profiles(profiles) -> MagicMock:
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = profiles
    return db


# ── probe ─────────────────────────────────────────────────────────────────────


def test_models_url_for_base_and_chat_completions_endpoints() -> None:
    assert svc.models_url_for(BASE_ENDPOINT) == BASE_ENDPOINT + "/models"
    assert (
        svc.models_url_for("http://127.0.0.1:18082/v1/chat/completions")
        == "http://127.0.0.1:18082/v1/models"
    )


def _patched_probe_client(get_side_effect=None, response=None):
    context = patch.object(svc.httpx, "Client")
    client_cls = context.start()
    client = client_cls.return_value.__enter__.return_value
    if get_side_effect is not None:
        client.get.side_effect = get_side_effect
    else:
        client.get.return_value = response
    return context, client


def test_probe_reports_a_route_that_lists_its_model() -> None:
    response = MagicMock(status_code=200)
    response.json.return_value = {"data": [{"id": BASE_MODEL}, {"id": "other"}]}
    context, client = _patched_probe_client(response=response)
    try:
        result = svc.probe_planner_route(BASE_ENDPOINT, BASE_MODEL, api_key="secret")
    finally:
        context.stop()

    assert result["reachable"] is True
    assert result["model_listed"] is True
    assert result["probe_detail"] == ""
    assert isinstance(result["probe_latency_ms"], int)
    client.get.assert_called_once_with(
        BASE_ENDPOINT + "/models", headers={"Authorization": "Bearer secret"}
    )


def test_probe_reports_a_refused_connection_as_unreachable() -> None:
    context, _ = _patched_probe_client(
        get_side_effect=httpx.ConnectError("Connection refused")
    )
    try:
        result = svc.probe_planner_route(ROUTE_ENDPOINT, ROUTE_MODEL)
    finally:
        context.stop()

    assert result["reachable"] is False
    assert result["model_listed"] is None
    assert result["probe_latency_ms"] is None
    assert "无法连接" in result["probe_detail"]


def test_probe_reports_a_server_that_does_not_list_the_model() -> None:
    response = MagicMock(status_code=200)
    response.json.return_value = {"data": [{"id": "someone-else"}]}
    context, _ = _patched_probe_client(response=response)
    try:
        result = svc.probe_planner_route(ROUTE_ENDPOINT, ROUTE_MODEL)
    finally:
        context.stop()

    assert result["reachable"] is True
    assert result["model_listed"] is False
    assert ROUTE_MODEL in result["probe_detail"]


def test_probe_reports_non_200_answers_as_reachable_but_unconfirmed() -> None:
    response = MagicMock(status_code=404)
    context, _ = _patched_probe_client(response=response)
    try:
        result = svc.probe_planner_route(ROUTE_ENDPOINT, ROUTE_MODEL)
    finally:
        context.stop()

    assert result["reachable"] is True
    assert result["model_listed"] is None
    assert "HTTP 404" in result["probe_detail"]


def test_probe_of_an_unconfigured_endpoint_is_unreachable() -> None:
    result = svc.probe_planner_route("", ROUTE_MODEL)

    assert result["reachable"] is False
    assert result["probe_detail"] == "未配置 endpoint"


# ── listing ───────────────────────────────────────────────────────────────────


def test_list_marks_the_active_route_and_probes_enabled_routes() -> None:
    profiles = [_profile(is_default=False), _profile(**{**ROUTE_27B, "is_default": True})]
    probe_result = {"reachable": True, "model_listed": True, "probe_latency_ms": 8, "probe_detail": ""}

    with patch.object(svc, "probe_planner_route", return_value=probe_result) as probe:
        payload = svc.list_planner_routes(_db_returning_profiles(profiles), probe=True)

    assert payload["active_profile_id"] == 4
    assert [route["is_active"] for route in payload["routes"]] == [False, True]
    assert payload["routes"][0]["profile"].model_name == BASE_MODEL
    assert payload["routes"][1]["prompt_preset"] == "compact"
    assert payload["routes"][1]["probe_latency_ms"] == 8
    assert probe.call_count == 2


def test_list_skips_the_probe_for_disabled_and_when_not_requested() -> None:
    profiles = [_profile(), _profile(**{**ROUTE_27B, "enabled": False})]

    with patch.object(svc, "probe_planner_route", return_value={}) as probe:
        payload = svc.list_planner_routes(_db_returning_profiles(profiles), probe=True)

    probe.assert_called_once()
    disabled = next(route for route in payload["routes"] if not route["profile"].enabled)
    assert disabled["is_active"] is False
    assert disabled["probe_detail"] == "已停用，不探测"

    with patch.object(svc, "probe_planner_route", return_value={}) as probe:
        svc.list_planner_routes(_db_returning_profiles(profiles), probe=False)
    probe.assert_not_called()


# ── switching ─────────────────────────────────────────────────────────────────


def test_switch_rejects_unknown_non_planner_and_disabled_profiles() -> None:
    cases = [
        (None, 404),
        (_profile(capability="vision"), 422),
        (_profile(enabled=False), 409),
    ]
    for row, status_code in cases:
        with patch.object(svc.AIServiceProfileService, "update_profile") as update:
            with pytest.raises(svc.PlannerRouteError) as exc_info:
                svc.switch_planner_route(_db_returning_first(row), 99)
        update.assert_not_called()
        assert exc_info.value.status_code == status_code


def test_switch_makes_the_route_the_system_default() -> None:
    row = _profile(**ROUTE_27B)
    listed = {"active_profile_id": 4, "routes": []}

    with patch.object(svc.AIServiceProfileService, "update_profile") as update, patch.object(
        svc, "list_planner_routes", return_value=listed
    ):
        payload = svc.switch_planner_route(_db_returning_first(row), 4)

    profile_id, body = update.call_args.args
    assert profile_id == 4
    assert body.is_default is True
    assert payload == listed


# ── comparison ────────────────────────────────────────────────────────────────


def _base_settings() -> replace:
    return replace(
        SearchSettingsResolver.defaults(),
        query_planner_endpoint_url=BASE_ENDPOINT,
        query_planner_model_name=BASE_MODEL,
        query_planner_route_profile_id=3,
        query_planner_route_profile_name="本地 Qwen3-8B",
        query_planner_route_source="system_route",
    )


def _debug_payload(model: str) -> dict:
    return {
        "intent": "semantic_photo_search",
        "semantic_query_text": "夜景",
        "resolved_constraints": {"metadata": {}},
        "term_groups": {"must": ["夜景"]},
        "query_constraints": {"requires_visual_evidence": True},
        "candidate_counts": {"keyword_candidates": 5},
        "query_planner": {
            "model": model,
            "latency_ms": 1200,
            "used_fallback": False,
            "planner_route": "llm",
            "prompt_preset": "compact",
        },
    }


class _FakeOrchestrator:
    captured: list = []
    fail_for_model: str | None = None

    def __init__(self, db, deps) -> None:
        self._deps = deps

    def search(self, query, **kwargs):
        settings = self._deps.settings_resolver_cls.resolve(None, 4)
        type(self).captured.append((settings, kwargs))
        if self.fail_for_model == settings.query_planner_model_name:
            raise RuntimeError("planner exploded")
        ids = [1, 2, 3] if settings.query_planner_model_name == BASE_MODEL else [2, 3, 4]
        items = [
            {
                "photo_id": photo_id,
                "thumbnail_url": f"/api/projects/4/photos/{photo_id}/thumbnail",
                "taken_at": None,
                "score": 1.5,
                "matched_tags": ["夜景"],
                "evidence_level": "A",
                "caption": "must not leak into the comparison",
            }
            for photo_id in ids
        ]
        return len(ids), items, _debug_payload(settings.query_planner_model_name)


def _compare(profiles, project_row=SimpleNamespace(id=4)):
    db = _db_returning_first(project_row)
    _FakeOrchestrator.captured = []
    with patch.object(svc, "_query_planner_profiles", return_value=profiles), patch.object(
        svc.SearchSettingsResolver, "resolve", return_value=_base_settings()
    ), patch.object(svc, "SearchOrchestrator", _FakeOrchestrator):
        payload = svc.compare_planner_routes(db, project_id=4, query="夜景", page_size=12)
    return db, payload


def test_compare_runs_every_route_through_the_pipeline_with_pinned_settings() -> None:
    profiles = [_profile(), _profile(**ROUTE_27B)]

    db, payload = _compare(profiles)

    assert len(_FakeOrchestrator.captured) == 2
    base_settings, base_kwargs = _FakeOrchestrator.captured[0]
    route_settings, route_kwargs = _FakeOrchestrator.captured[1]
    assert base_settings.query_planner_model_name == BASE_MODEL
    assert base_settings.query_planner_endpoint_url == BASE_ENDPOINT
    assert base_settings.query_planner_prompt_preset == "full"
    assert route_settings.query_planner_model_name == ROUTE_MODEL
    assert route_settings.query_planner_endpoint_url == ROUTE_ENDPOINT
    assert route_settings.query_planner_prompt_preset == "compact"
    # The project never changed its timeout, so the route's own applies.
    assert base_settings.query_planner_timeout_seconds == 20
    assert route_settings.query_planner_timeout_seconds == 30
    assert route_settings.query_planner_route_profile_id == 4
    # Comparison runs bypass the search result cache in both directions.
    assert base_settings.search_result_cache_ttl_seconds == 0
    assert route_settings.search_result_cache_ttl_seconds == 0
    for kwargs in (base_kwargs, route_kwargs):
        assert kwargs["project_id"] == 4
        assert kwargs["page_size"] == 12
        assert kwargs["mode"] == "hybrid"
        assert kwargs["debug"] is True

    assert payload["project_id"] == 4
    assert payload["planner_enabled"] is True
    assert payload["project_route_profile_id"] == 3
    first, second = payload["results"]
    assert (first["is_active"], second["is_active"]) == (True, False)
    assert first["ok"] is True and second["ok"] is True
    assert first["photo_ids"] == [1, 2, 3]
    assert second["photo_ids"] == [2, 3, 4]
    assert first["planner"]["model"] == BASE_MODEL
    assert second["planner"]["used_fallback"] is False
    assert second["plan"]["term_groups"] == {"must": ["夜景"]}
    assert second["plan"]["query_constraints"] == {"requires_visual_evidence": True}
    assert "caption" not in second["items"][0]
    assert second["items"][0]["thumbnail_url"].endswith("/photos/2/thumbnail")
    assert payload["common_to_all"] == 2
    assert payload["same_order"] is False
    assert payload["overlap"] == [
        {"profile_id": 3, "shared": 2, "unique": 1},
        {"profile_id": 4, "shared": 2, "unique": 1},
    ]
    db.rollback.assert_not_called()


def test_compare_keeps_going_when_one_route_fails() -> None:
    profiles = [_profile(), _profile(**ROUTE_27B)]
    _FakeOrchestrator.fail_for_model = ROUTE_MODEL

    try:
        db, payload = _compare(profiles)
    finally:
        _FakeOrchestrator.fail_for_model = None

    first, second = payload["results"]
    assert first["ok"] is True
    assert second["ok"] is False
    assert second["error"] == "planner exploded"
    assert second["photo_ids"] == []
    # The failing route does not count towards agreement.
    assert payload["overlap"] == [{"profile_id": 3, "shared": 3, "unique": 0}]
    assert payload["same_order"] is None
    db.rollback.assert_called_once()


def test_compare_of_a_single_route_reports_no_agreement_information() -> None:
    _, payload = _compare([_profile()])

    assert payload["common_to_all"] == 0
    assert payload["same_order"] is None
    assert payload["overlap"] == [{"profile_id": 3, "shared": 3, "unique": 0}]


def test_compare_rejects_an_unknown_project() -> None:
    with pytest.raises(svc.PlannerRouteError) as exc_info:
        svc.compare_planner_routes(
            _db_returning_first(None), project_id=404, query="夜景", page_size=12
        )

    assert exc_info.value.status_code == 404
