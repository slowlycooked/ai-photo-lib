from __future__ import annotations

import os
import tempfile
import unittest
from typing import Generator
from unittest.mock import patch

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")
os.environ.setdefault("QUERY_PLANNER_BASE_URL", "http://127.0.0.1:18084/v1")
os.environ.setdefault("QUERY_PLANNER_ALIAS", "qwen3-4b-query-planner")

from app.database import get_db  # noqa: E402
from app.api.deps import get_current_user  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.user import CurrentUser  # noqa: E402
from app.services import ai_model_snapshot_service  # noqa: E402
from app.services.vlm_client import VLM_REQUEST_TIMEOUT_SECONDS  # noqa: E402


def _capability(payload: dict, name: str) -> dict:
    return next(item for item in payload["capabilities"] if item["capability"] == name)


def _parameter(capability: dict, key: str) -> dict:
    return next(item for item in capability["parameters"] if item["key"] == key)


SCHEMA_SQL = """
CREATE TABLE projects (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  photo_library_path TEXT NOT NULL,
  thumbnail_path TEXT,
  is_default BOOLEAN NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at TEXT
);

CREATE TABLE project_search_settings (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL UNIQUE,
  default_mode TEXT NOT NULL DEFAULT 'hybrid',
  keyword_top_k INTEGER NOT NULL DEFAULT 2000,
  vector_top_k INTEGER NOT NULL DEFAULT 200,
  page_size_default INTEGER NOT NULL DEFAULT 50,
  page_size_max INTEGER NOT NULL DEFAULT 200,
  rrf_k INTEGER NOT NULL DEFAULT 60,
  keyword_weight REAL NOT NULL DEFAULT 0.55,
  vector_weight REAL NOT NULL DEFAULT 0.45,
  vector_min_score REAL NOT NULL DEFAULT 0.25,
  keyword_field_weights JSON,
  vector_field_weights JSON,
  ocr_query_vector_field_weights JSON,
  enable_query_understanding BOOLEAN NOT NULL DEFAULT 1,
  enable_structured_filters BOOLEAN NOT NULL DEFAULT 0,
  enable_semantic_tag_boost BOOLEAN NOT NULL DEFAULT 0,
  search_result_cache_ttl_seconds INTEGER NOT NULL DEFAULT 600,
  search_quality_settings JSON,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_embedding_settings (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL UNIQUE,
  provider TEXT NOT NULL DEFAULT 'openai-compatible',
  endpoint_url TEXT NOT NULL,
  api_key TEXT,
  model_name TEXT NOT NULL,
  embedding_dimension INTEGER NOT NULL DEFAULT 1024,
  batch_size INTEGER NOT NULL DEFAULT 16,
  timeout_seconds INTEGER NOT NULL DEFAULT 60,
  input_prefix_query TEXT,
  input_prefix_document TEXT,
  ai_service_profile_id INTEGER,
  enabled BOOLEAN NOT NULL DEFAULT 1,
  search_content_vector_weight REAL NOT NULL DEFAULT 0.5,
  search_tag_vector_weight REAL NOT NULL DEFAULT 0.25,
  search_caption_vector_weight REAL NOT NULL DEFAULT 0.2,
  search_ocr_vector_weight REAL NOT NULL DEFAULT 0.05,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_query_planner_settings (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL UNIQUE,
  enabled BOOLEAN NOT NULL DEFAULT 1,
  provider TEXT NOT NULL DEFAULT 'llama-server',
  endpoint_url TEXT,
  api_key TEXT,
  model_name TEXT,
  temperature REAL NOT NULL DEFAULT 0,
  top_p REAL NOT NULL DEFAULT 0.1,
  max_tokens INTEGER NOT NULL DEFAULT 220,
  timeout_seconds INTEGER NOT NULL DEFAULT 20,
  json_parse_strategy TEXT NOT NULL DEFAULT 'strict_json_then_extract',
  planner_version TEXT NOT NULL DEFAULT 'llm_query_planner_v1',
  prompt_template TEXT,
  system_prompt TEXT,
  fallback_mode TEXT NOT NULL DEFAULT 'rule_fallback',
  ai_service_profile_id INTEGER,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_ai_settings (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL UNIQUE,
  provider TEXT NOT NULL DEFAULT 'llama-server',
  endpoint_url TEXT NOT NULL,
  model_name TEXT NOT NULL,
  temperature REAL NOT NULL DEFAULT 0,
  top_p REAL NOT NULL DEFAULT 0.8,
  max_tokens INTEGER NOT NULL DEFAULT 1024,
  retry_count INTEGER NOT NULL DEFAULT 1,
  output_language TEXT NOT NULL DEFAULT 'zh-CN',
  json_parse_strategy TEXT NOT NULL DEFAULT 'auto_extract',
  ai_service_profile_id INTEGER,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  active_prompt_template_id INTEGER,
  understanding_schema_version TEXT NOT NULL DEFAULT 'legacy',
  understanding_prompt_variant TEXT NOT NULL DEFAULT 'standard'
);

CREATE TABLE ai_service_profiles (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  capability TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT 'openai-compatible',
  endpoint_url TEXT NOT NULL,
  api_key TEXT,
  model_name TEXT NOT NULL,
  model_params_json JSON,
  timeout_seconds INTEGER NOT NULL DEFAULT 60,
  enabled BOOLEAN NOT NULL DEFAULT 1,
  visible_to_projects BOOLEAN NOT NULL DEFAULT 1,
  is_default BOOLEAN NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_prompt_templates (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  task_type TEXT NOT NULL DEFAULT 'image_analysis',
  system_prompt TEXT,
  user_prompt TEXT NOT NULL,
  output_schema JSON,
  is_active BOOLEAN NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_memberships (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  project_role TEXT NOT NULL DEFAULT 'viewer',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


SEED_SQL = """
INSERT INTO projects (id, name, photo_library_path, thumbnail_path, is_default)
VALUES
  (1, 'Search Project', '/tmp/p1', '/tmp/t1', 1),
  (2, 'Embedding Fallback Project', '/tmp/p2', '/tmp/t2', 0);

INSERT INTO project_search_settings (
  id, project_id, default_mode, keyword_top_k, vector_top_k, page_size_default, page_size_max,
  rrf_k, keyword_weight, vector_weight, vector_min_score,
  keyword_field_weights, vector_field_weights, ocr_query_vector_field_weights,
  enable_query_understanding, enable_structured_filters, enable_semantic_tag_boost,
  search_result_cache_ttl_seconds,
  search_quality_settings
)
VALUES (
  1, 1, 'hybrid', 1500, 321, 50, 200,
  44, 0.4, 0.6, 0.31,
  '{"caption": 2.0}', '{"content_embedding": 1.0}', '{"ocr_embedding": 1.0}',
  1, 0, 1, 600,
  '{"vector_strict_score": 0.5, "query_planner_enabled": false, "query_planner_max_tokens": 333}'
);

INSERT INTO project_embedding_settings (
  id, project_id, endpoint_url, model_name,
  search_content_vector_weight, search_tag_vector_weight,
  search_caption_vector_weight, search_ocr_vector_weight
)
VALUES (
  1, 2, 'http://127.0.0.1:9999/v1', 'embedding-test',
  0.1, 0.2, 0.3, 0.4
);

INSERT INTO projects (id, name, photo_library_path, thumbnail_path, is_default)
VALUES (3, 'Bound Project', '/tmp/p3', '/tmp/t3', 0);

INSERT INTO ai_service_profiles (
  id, name, capability, provider, endpoint_url, api_key, model_name,
  model_params_json, timeout_seconds, enabled, is_default
)
VALUES
  (1, '带凭证的视觉服务', 'vision', 'llama-server',
   'http://svc-user:secret-key@127.0.0.1:8082/v1/chat/completions?api_key=abc',
   'profile-secret', 'Vision-Profile-Model', NULL, 90, 1, 1),
  (2, '已停用的向量服务', 'embedding', 'openai-compatible',
   'http://127.0.0.1:8083/v1', 'embedding-secret', 'Disabled-Embedding', NULL, 30, 0, 0);

INSERT INTO project_memberships (id, project_id, user_id, project_role)
VALUES
  (1, 3, 5, 'viewer'),
  (2, 3, 6, 'manager');

INSERT INTO project_ai_settings (
  id, project_id, provider, endpoint_url, model_name, temperature, top_p, max_tokens,
  ai_service_profile_id, active_prompt_template_id
)
VALUES (
  1, 3, 'llama-server', 'http://127.0.0.1:9999/v1/chat/completions', 'test-model',
  0.1, 0.8, 2048, 1, 10
);

INSERT INTO project_prompt_templates (id, project_id, name, task_type, user_prompt, is_active, version)
VALUES (10, 3, '海边提示词', 'image_analysis', '描述海边', 1, 4);

INSERT INTO project_embedding_settings (id, project_id, endpoint_url, model_name, ai_service_profile_id)
VALUES (2, 3, 'http://127.0.0.1:9999/v1', 'embedding-test', 2);

INSERT INTO project_query_planner_settings (
  id, project_id, provider, endpoint_url, api_key, model_name, temperature, top_p,
  max_tokens, timeout_seconds
)
VALUES (
  1, 3, 'llama-server', 'http://127.0.0.1:18084/v1', NULL, 'qwen3-4b-query-planner',
  0, 0.8, 512, 20
);
"""

#: The system planner route. Seeded only by the tests that need one, so the
#: other cases keep describing a deployment without a route.
SYSTEM_ROUTE_SQL = """
INSERT INTO ai_service_profiles (
  id, name, capability, provider, endpoint_url, api_key, model_name,
  model_params_json, timeout_seconds, enabled, is_default
)
VALUES (
  3, '本地 Qwen3.8-27B', 'query_planner', 'llama-server',
  'http://127.0.0.1:18085/v1', 'planner-secret', 'Qwen3.8-27B-Query-Planner',
  '{"planner_prompt_preset": "compact"}', 30, 1, 1
);
"""


class ProjectEffectiveSettingsEndpointTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._db_path = self._tmp.name
        self._tmp.close()
        self._engine = sa.create_engine(
            f"sqlite:///{self._db_path}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        self._SessionLocal = sessionmaker(
            bind=self._engine,
            autoflush=False,
            autocommit=False,
        )

        with self._engine.begin() as conn:
            for stmt in SCHEMA_SQL.split(";"):
                sql = stmt.strip()
                if sql:
                    conn.execute(sa.text(sql))
            for stmt in SEED_SQL.split(";"):
                sql = stmt.strip()
                if sql:
                    conn.execute(sa.text(sql))

        def override_get_db() -> Generator[Session, None, None]:
            db = self._SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        # Auth is disabled in tests; act as a database admin so the
        # project-manager dependency is exercised instead of bypassed.
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            id=1, username="admin", role="admin", bootstrap=False
        )
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self._engine.dispose()
        if os.path.exists(self._db_path):
            os.unlink(self._db_path)

    def _seed_system_planner_route(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text(SYSTEM_ROUTE_SQL))

    def test_effective_settings_endpoint_explains_project_sources(self) -> None:
        response = self.client.get("/projects/1/settings/effective")

        assert response.status_code == 200
        search = response.json()["search"]
        assert search["vector_top_k"] == {
            "value": 321,
            "source": "project_search_settings",
        }
        assert search["vector_strict_score"] == {
            "value": 0.5,
            "source": "project_search_settings.search_quality_settings",
        }
        assert search["query_planner_enabled"] == {
            "value": False,
            "source": "project_search_settings.search_quality_settings",
        }
        assert search["query_planner_max_tokens"] == {
            "value": 333,
            "source": "project_search_settings.search_quality_settings",
        }
        assert search["query_planner_model_name"]["source"] == "global_config"

    def test_effective_settings_endpoint_explains_embedding_fallback(self) -> None:
        response = self.client.get("/projects/2/settings/effective")

        assert response.status_code == 200
        search = response.json()["search"]
        assert search["vector_top_k"]["source"] == "global_config"
        assert search["vector_field_weights"] == {
            "value": {
                "content_embedding": 0.1,
                "tag_embedding": 0.2,
                "caption_embedding": 0.3,
                "ocr_embedding": 0.4,
            },
            "source": "project_embedding_settings",
        }

    # ── Model snapshot ────────────────────────────────────────────────────────

    def test_snapshot_reports_the_inherited_default_models_of_an_unconfigured_project(self) -> None:
        payload = self.client.get("/projects/1/settings/effective").json()

        assert payload["project"] == {"id": 1, "name": "Search Project"}
        assert [item["capability"] for item in payload["capabilities"]] == [
            "vision",
            "embedding",
            "query_planner",
            "search",
        ]

        vision = _capability(payload, "vision")
        assert vision["status"] == "configured"
        assert vision["model_id"] == "test-model"
        assert vision["source"] == "system_default"
        assert vision["source_label"] == "系统默认"
        assert "项目尚未保存图片理解配置" in vision["notes"][0]
        assert _parameter(vision, "prompt_version")["value"] == "默认图片分析模板 v1"
        # A real 0 is a value, not a missing one.
        temperature = _parameter(vision, "temperature")
        assert temperature["value"] == 0.1
        assert "missing_reason" not in temperature

        embedding = _capability(payload, "embedding")
        assert embedding["status"] == "not_configured"
        assert embedding["status_label"] == "未配置"
        assert embedding["model_id"] is None
        assert "尚未建立向量检索配置" in embedding["notes"][0]

        planner = _capability(payload, "query_planner")
        assert planner["model_id"] == "qwen3-4b-query-planner"
        assert planner["source"] == "system_default"
        # Legacy keys below project_search_settings are the project's own values.
        assert _parameter(planner, "enabled")["value"] is False
        assert _parameter(planner, "enabled")["source"] == "project_override"
        assert _parameter(planner, "max_tokens")["value"] == 333
        assert _parameter(planner, "temperature")["value"] == 0
        assert _parameter(planner, "temperature")["source"] == "system_default"

    def test_snapshot_reports_the_active_search_engine(self) -> None:
        payload = self.client.get("/projects/2/settings/effective").json()
        search = _capability(payload, "search")

        assert search["status"] == "configured"
        assert search["model_id"] == "v2"
        assert search["source"] == "system_default"
        assert _parameter(search, "search_engine_version")["value"] == "v2"

        # A stored project value wins over the built-in default.
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE project_search_settings"
                    " SET search_quality_settings = '{\"search_engine_version\": \"v3\"}'"
                    " WHERE project_id = 2"
                )
            )
        override = _capability(self.client.get("/projects/2/settings/effective").json(), "search")
        assert override["model_id"] == "v3"
        assert override["source"] == "project_override"
        assert _parameter(override, "search_engine_version")["value"] == "v3"

    def test_snapshot_names_the_winning_layer_of_each_embedding_value(self) -> None:
        embedding = _capability(self.client.get("/projects/2/settings/effective").json(), "embedding")

        assert embedding["status"] == "configured"
        assert embedding["model_id"] == "embedding-test"
        assert embedding["source"] == "project_override"
        assert _parameter(embedding, "endpoint")["source"] == "system_default"
        assert _parameter(embedding, "embedding_dimension") == {
            "key": "embedding_dimension",
            "label": "向量维度",
            "value": 1024,
            "unit": "维",
            "source": "system_default",
            "detail": "与全局默认一致",
        }

    def test_snapshot_follows_bound_services_and_the_system_planner_route(self) -> None:
        self._seed_system_planner_route()
        payload = self.client.get("/projects/3/settings/effective").json()

        vision = _capability(payload, "vision")
        assert vision["model_id"] == "Vision-Profile-Model"
        assert vision["source"] == "project_override"
        assert vision["source_detail"] == "项目绑定的 AI 服务「带凭证的视觉服务」"
        assert vision["endpoint"] == "http://***@127.0.0.1:8082/v1/chat/completions"
        assert _parameter(vision, "max_tokens")["source"] == "project_override"
        assert _parameter(vision, "temperature")["source"] == "system_default"
        assert _parameter(vision, "prompt_version")["value"] == "海边提示词 v4"
        assert _parameter(vision, "request_timeout")["value"] == VLM_REQUEST_TIMEOUT_SECONDS
        assert _parameter(vision, "request_timeout")["unit"] == "秒"

        embedding = _capability(payload, "embedding")
        # The bound profile is disabled: the runtime refuses the request, and the
        # page says so instead of silently showing another model.
        assert embedding["model_id"] == "embedding-test"
        assert embedding["source"] == "project_override"
        assert [issue["code"] for issue in embedding["issues"]] == ["bound_profile_unavailable"]
        assert "不可用" in embedding["issues"][0]["message"]

        planner = _capability(payload, "query_planner")
        assert planner["model_id"] == "Qwen3.8-27B-Query-Planner"
        assert planner["source"] == "system_default"
        assert planner["source_detail"] == "系统默认路由「本地 Qwen3.8-27B」"
        assert _parameter(planner, "timeout_seconds")["value"] == 30
        assert _parameter(planner, "timeout_seconds")["detail"] == "沿用 Planner 路由的超时设置"
        assert _parameter(planner, "prompt_preset")["value"] == "compact"
        # Sampling parameters stay the project's own row values.
        assert _parameter(planner, "max_tokens")["value"] == 512

    def test_an_unreadable_capability_is_reported_while_the_others_stay_readable(self) -> None:
        with patch.object(
            ai_model_snapshot_service,
            "_vision_prompt_version",
            side_effect=RuntimeError("prompt table unavailable"),
        ):
            response = self.client.get("/projects/3/settings/effective")

        assert response.status_code == 200
        payload = response.json()
        vision = _capability(payload, "vision")
        assert vision["status"] == "error"
        assert vision["status_label"] == "读取失败"
        assert [issue["code"] for issue in vision["issues"]] == ["read_failed"]
        assert vision["model_id"] is None
        assert _capability(payload, "embedding")["model_id"] == "embedding-test"
        assert _capability(payload, "query_planner")["status"] == "configured"

    def test_a_failed_legacy_view_does_not_hide_the_model_snapshot(self) -> None:
        with patch.object(
            ai_model_snapshot_service.SearchSettingsResolver,
            "resolve_effective_with_sources",
            side_effect=RuntimeError("legacy view unavailable"),
        ):
            response = self.client.get("/projects/3/settings/effective")

        assert response.status_code == 200
        payload = response.json()
        assert payload["search"] == {}
        assert payload["warnings"] == ["旧版参数明细读取失败；模型快照不受影响。"]
        assert _capability(payload, "vision")["model_id"] == "Vision-Profile-Model"

    def test_snapshot_never_returns_credentials(self) -> None:
        self._seed_system_planner_route()
        for path in ("/projects/3/settings/effective", "/settings/ai-model-defaults"):
            body = self.client.get(path).text

            for secret in ("secret-key", "api_key=abc", "profile-secret", "embedding-secret", "planner-secret"):
                assert secret not in body, f"{secret} leaked from {path}"

        search = self.client.get("/projects/1/settings/effective").json()["search"]
        assert "query_planner_api_key" not in search

    def test_system_defaults_list_the_planner_route_and_the_ai_services(self) -> None:
        self._seed_system_planner_route()
        payload = self.client.get("/settings/ai-model-defaults").json()

        assert payload["planner_route"] == {"profile_id": 3, "name": "本地 Qwen3.8-27B", "is_active": True}
        assert [item["capability"] for item in payload["capabilities"]] == [
            "vision",
            "embedding",
            "query_planner",
            "search",
        ]
        planner = _capability(payload, "query_planner")
        assert planner["model_id"] == "Qwen3.8-27B-Query-Planner"
        assert planner["source"] == "system_default"
        assert _capability(payload, "vision")["model_id"] == "test-model"

        services = payload["ai_services"]
        assert [(item["capability"], item["is_default"]) for item in services] == [
            ("embedding", False),
            ("query_planner", True),
            ("vision", True),
        ]
        assert services[0]["has_api_key"] is True
        assert services[0]["enabled"] is False
        assert services[1]["prompt_preset"] == "compact"

    def test_project_snapshot_is_limited_to_project_managers(self) -> None:
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            id=5, username="viewer", role="viewer"
        )
        assert self.client.get("/projects/3/settings/effective").status_code == 403
        # A user without any membership does not learn that the project exists.
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            id=99, username="stranger", role="viewer"
        )
        assert self.client.get("/projects/3/settings/effective").status_code == 404

        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            id=6, username="manager", role="project_manager"
        )
        response = self.client.get("/projects/3/settings/effective")
        assert response.status_code == 200
        assert _capability(response.json(), "vision")["model_id"] == "Vision-Profile-Model"
        # Project managers do not get the system-wide defaults.
        assert self.client.get("/settings/ai-model-defaults").status_code == 403
