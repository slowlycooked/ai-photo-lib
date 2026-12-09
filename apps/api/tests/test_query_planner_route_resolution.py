from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy.exc import SQLAlchemyError
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")
os.environ.setdefault("QUERY_PLANNER_BASE_URL", "http://127.0.0.1:18084/v1")
os.environ.setdefault("QUERY_PLANNER_ALIAS", "qwen3-4b-query-planner")

from app.services.project_query_planner_settings_service import (  # noqa: E402
    ROUTE_SOURCE_ENV,
    ROUTE_SOURCE_PROJECT_CUSTOM,
    ROUTE_SOURCE_PROJECT_PROFILE,
    ROUTE_SOURCE_SYSTEM_ROUTE,
    get_system_planner_route_profile,
    resolve_query_planner_settings,
    resolve_route_timeout,
)

BASELINE_ENDPOINT = "http://127.0.0.1:18084/v1"
BASELINE_MODEL = "qwen3-4b-query-planner"

ROUTE = SimpleNamespace(
    id=7,
    name="本地 Qwen3.8-27B",
    capability="query_planner",
    provider="llama-server",
    endpoint_url="http://127.0.0.1:18085/v1",
    api_key=None,
    model_name="Qwen3.8-27B-Query-Planner",
    timeout_seconds=30,
    model_params_json={"planner_prompt_preset": "compact"},
)

_GET_ROW = "app.services.project_query_planner_settings_service.get_project_query_planner_settings"
_GET_ROUTE = "app.services.project_query_planner_settings_service.get_system_planner_route_profile"
_DEFAULTS = "app.services.project_query_planner_settings_service._default_query_planner_"


@pytest.fixture(autouse=True)
def _fixed_env_defaults():
    """Pin the .env planner so the tests do not depend on import order."""
    with patch(_DEFAULTS + "endpoint_url", return_value=BASELINE_ENDPOINT), patch(
        _DEFAULTS + "model_name", return_value=BASELINE_MODEL
    ):
        yield



def _row(**overrides) -> SimpleNamespace:
    """A project row as ``get_or_create`` writes it: a copy of the .env planner."""
    values = dict(
        ai_service_profile_id=None,
        enabled=True,
        provider="llama-server",
        endpoint_url=BASELINE_ENDPOINT,
        api_key=None,
        model_name=BASELINE_MODEL,
        temperature=0.0,
        top_p=0.8,
        max_tokens=512,
        timeout_seconds=20,
        json_parse_strategy="strict_json_then_extract",
        planner_version="llm_query_planner_v2",
        prompt_template="",
        system_prompt="",
        fallback_mode="rule_fallback",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_untouched_project_row_follows_system_route() -> None:
    with patch(_GET_ROW, return_value=_row()), patch(_GET_ROUTE, return_value=ROUTE):
        resolved = resolve_query_planner_settings(MagicMock(), 4, search_quality_settings=None)

    assert resolved["endpoint_url"] == "http://127.0.0.1:18085/v1"
    assert resolved["model_name"] == "Qwen3.8-27B-Query-Planner"
    assert resolved["timeout_seconds"] == 30
    assert resolved["prompt_preset"] == "compact"
    assert resolved["route_profile_id"] == 7
    assert resolved["route_profile_name"] == "本地 Qwen3.8-27B"
    assert resolved["route_source"] == ROUTE_SOURCE_SYSTEM_ROUTE
    # Sampling parameters stay the project's.
    assert resolved["max_tokens"] == 512
    assert resolved["top_p"] == 0.8


def test_project_row_with_custom_model_keeps_project_config() -> None:
    with patch(_GET_ROW, return_value=_row(model_name="my-own-planner")), patch(
        _GET_ROUTE, return_value=ROUTE
    ) as route_lookup:
        resolved = resolve_query_planner_settings(MagicMock(), 4, search_quality_settings=None)

    route_lookup.assert_not_called()
    assert resolved["model_name"] == "my-own-planner"
    assert resolved["endpoint_url"] == BASELINE_ENDPOINT
    assert resolved["prompt_preset"] == "full"
    assert resolved["route_source"] == ROUTE_SOURCE_PROJECT_CUSTOM
    assert resolved["route_profile_id"] is None


def test_project_row_with_custom_prompt_keeps_project_config() -> None:
    with patch(_GET_ROW, return_value=_row(system_prompt="项目自己的提示词")), patch(
        _GET_ROUTE, return_value=ROUTE
    ) as route_lookup:
        resolved = resolve_query_planner_settings(MagicMock(), 4, search_quality_settings=None)

    route_lookup.assert_not_called()
    assert resolved["system_prompt"] == "项目自己的提示词"
    assert resolved["model_name"] == BASELINE_MODEL


def test_project_tuned_timeout_wins_over_route_timeout() -> None:
    with patch(_GET_ROW, return_value=_row(timeout_seconds=45)), patch(_GET_ROUTE, return_value=ROUTE):
        resolved = resolve_query_planner_settings(MagicMock(), 4, search_quality_settings=None)

    assert resolved["timeout_seconds"] == 45


def test_bound_profile_wins_over_system_route() -> None:
    bound = SimpleNamespace(
        id=9,
        name="项目指定的 Planner",
        capability="query_planner",
        provider="llama-server",
        endpoint_url="http://127.0.0.1:18086/v1",
        api_key="",
        model_name="project-planner",
        timeout_seconds=25,
        model_params_json=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = bound

    with patch(_GET_ROW, return_value=_row(ai_service_profile_id=9)), patch(
        _GET_ROUTE, return_value=ROUTE
    ) as route_lookup:
        resolved = resolve_query_planner_settings(db, 4, search_quality_settings=None)

    route_lookup.assert_not_called()
    assert resolved["model_name"] == "project-planner"
    assert resolved["endpoint_url"] == "http://127.0.0.1:18086/v1"
    assert resolved["timeout_seconds"] == 25
    assert resolved["route_source"] == ROUTE_SOURCE_PROJECT_PROFILE
    assert resolved["route_profile_id"] == 9


def test_disabled_bound_profile_falls_back_to_project_config() -> None:
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None

    with patch(_GET_ROW, return_value=_row(ai_service_profile_id=9)), patch(
        _GET_ROUTE, return_value=ROUTE
    ):
        resolved = resolve_query_planner_settings(db, 4, search_quality_settings=None)

    assert resolved["model_name"] == BASELINE_MODEL
    assert resolved["route_source"] == ROUTE_SOURCE_PROJECT_CUSTOM


def test_project_without_row_follows_system_route() -> None:
    with patch(_GET_ROW, return_value=None), patch(_GET_ROUTE, return_value=ROUTE):
        resolved = resolve_query_planner_settings(MagicMock(), 3, search_quality_settings={})

    assert resolved["model_name"] == "Qwen3.8-27B-Query-Planner"
    assert resolved["timeout_seconds"] == 30
    assert resolved["prompt_preset"] == "compact"
    assert resolved["route_source"] == ROUTE_SOURCE_SYSTEM_ROUTE


def test_legacy_explicit_endpoint_and_model_beat_system_route() -> None:
    with patch(_GET_ROW, return_value=None), patch(_GET_ROUTE, return_value=ROUTE):
        resolved = resolve_query_planner_settings(
            MagicMock(),
            3,
            search_quality_settings={
                "query_planner_endpoint_url": "http://127.0.0.1:18090/v1",
                "query_planner_model_name": "legacy-planner",
            },
        )

    assert resolved["endpoint_url"] == "http://127.0.0.1:18090/v1"
    assert resolved["model_name"] == "legacy-planner"
    # The route's prompt preset was chosen for the route's model.
    assert resolved["prompt_preset"] == "full"
    assert resolved["timeout_seconds"] == 30


def test_no_system_route_keeps_env_defaults() -> None:
    with patch(_GET_ROW, return_value=_row()), patch(_GET_ROUTE, return_value=None):
        resolved = resolve_query_planner_settings(MagicMock(), 4, search_quality_settings=None)

    assert resolved["endpoint_url"] == BASELINE_ENDPOINT
    assert resolved["model_name"] == BASELINE_MODEL
    assert resolved["timeout_seconds"] == 20
    assert resolved["prompt_preset"] == "full"
    assert resolved["route_source"] == ROUTE_SOURCE_ENV
    assert resolved["route_profile_id"] is None


def test_system_route_lookup_ignores_non_orm_doubles() -> None:
    # A bare MagicMock database answers every query with a truthy mock.
    assert get_system_planner_route_profile(MagicMock()) is None


def test_system_route_lookup_rolls_back_failed_transaction() -> None:
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("missing table")

    assert get_system_planner_route_profile(db) is None
    db.rollback.assert_called_once()


def test_resolve_route_timeout() -> None:
    assert resolve_route_timeout(20, 30) == 30  # untouched default yields to the route
    assert resolve_route_timeout(45, 30) == 45  # a tuned project timeout is kept
    assert resolve_route_timeout(20, 0) == 20  # route without a usable timeout
