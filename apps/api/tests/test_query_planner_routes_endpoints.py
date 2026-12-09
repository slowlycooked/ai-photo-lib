from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")
os.environ.setdefault("AUTH_ENABLED", "0")

from app.api.deps import get_db, require_admin  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import query_planner_routes  # noqa: E402
from app.schemas.user import CurrentUser  # noqa: E402
from app.services.query_planner_routes_service import PlannerRouteError  # noqa: E402

_ROUTE = "app.routers.query_planner_routes."


def _routes_payload() -> dict:
    return {
        "active_profile_id": 4,
        "routes": [
            {
                "profile": {
                    "id": 4,
                    "name": "本地 Qwen3.8-27B",
                    "capability": "query_planner",
                    "provider": "llama-server",
                    "endpoint_url": "http://127.0.0.1:18085/v1",
                    "has_api_key": False,
                    "model_name": "Qwen3.8-27B-Query-Planner",
                    "model_params_json": {"planner_prompt_preset": "compact"},
                    "timeout_seconds": 30,
                    "enabled": True,
                    "visible_to_projects": True,
                    "is_default": True,
                    "created_at": "2026-12-09T00:00:00",
                    "updated_at": "2026-12-09T00:00:00",
                },
                "is_active": True,
                "prompt_preset": "compact",
                "reachable": True,
                "model_listed": True,
                "probe_latency_ms": 9,
                "probe_detail": "",
            }
        ],
    }


@pytest.fixture
def client() -> TestClient:
    db = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: CurrentUser(
        username="admin", role="admin"
    )
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_list_routes_returns_active_route_and_health(client: TestClient) -> None:
    with patch.object(query_planner_routes, "list_planner_routes", return_value=_routes_payload()):
        response = client.get("/settings/planner-routes")

    assert response.status_code == 200
    body = response.json()
    assert body["active_profile_id"] == 4
    route = body["routes"][0]
    assert route["profile"]["model_name"] == "Qwen3.8-27B-Query-Planner"
    assert route["is_active"] is True
    assert route["reachable"] is True
    assert route["probe_latency_ms"] == 9


def test_switch_route_maps_service_errors_to_http_status(client: TestClient) -> None:
    with patch.object(
        query_planner_routes,
        "switch_planner_route",
        side_effect=PlannerRouteError("AI 服务不存在", status_code=404),
    ) as switch:
        response = client.put("/settings/planner-routes/active", json={"profile_id": 99})

    switch.assert_called_once()
    assert response.status_code == 404
    assert response.json()["detail"] == "AI 服务不存在"


def test_switch_route_returns_the_new_route_list(client: TestClient) -> None:
    with patch.object(
        query_planner_routes, "switch_planner_route", return_value=_routes_payload()
    ) as switch:
        response = client.put("/settings/planner-routes/active", json={"profile_id": 4})

    assert response.status_code == 200
    assert switch.call_args.args[1] == 4
    assert response.json()["active_profile_id"] == 4


def test_compare_rejects_a_blank_query_before_running_anything(client: TestClient) -> None:
    with patch.object(query_planner_routes, "compare_planner_routes") as compare:
        response = client.post(
            "/settings/planner-routes/compare", json={"query": "   ", "project_id": 4}
        )

    compare.assert_not_called()
    assert response.status_code == 422


def test_compare_strips_the_query_and_returns_every_route(client: TestClient) -> None:
    compare_payload = {
        "query": "夜景",
        "project_id": 4,
        "planner_enabled": True,
        "project_route_profile_id": 3,
        "common_to_all": 2,
        "same_order": False,
        "overlap": [],
        "results": [],
    }
    with patch.object(
        query_planner_routes, "compare_planner_routes", return_value=compare_payload
    ) as compare:
        response = client.post(
            "/settings/planner-routes/compare",
            json={"query": "  夜景 ", "project_id": 4, "page_size": 6},
        )

    assert response.status_code == 200
    assert compare.call_args.kwargs == {
        "project_id": 4,
        "query": "夜景",
        "page_size": 6,
    }
    assert response.json() == compare_payload


def test_compare_reports_an_unknown_project_as_404(client: TestClient) -> None:
    with patch.object(
        query_planner_routes,
        "compare_planner_routes",
        side_effect=PlannerRouteError("项目不存在", status_code=404),
    ):
        response = client.post(
            "/settings/planner-routes/compare", json={"query": "夜景", "project_id": 404}
        )

    assert response.status_code == 404


def test_compare_page_size_is_bounded(client: TestClient) -> None:
    response = client.post(
        "/settings/planner-routes/compare", json={"query": "夜景", "project_id": 4, "page_size": 500}
    )

    assert response.status_code == 422
