"""HTTP surface of the engine switch: /projects/{id}/search with v2 (default) and v3."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace
from typing import List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import test_search_v3_execution as base
import v3_test_db
from app.api.deps import get_db, require_project
from app.database import Base
from app.main import app
from app.models.ai import ProjectEmbeddingSettings, ProjectQueryPlannerSettings
from app.models.project_search_settings import ProjectSearchSettings
from app.models.user import AIServiceProfile
from app.photo_understanding import retrieval as retrieval_module
from app.routers import project_search
from app.services.search import v3_integration
from app.services.search.v3 import planner as pl
from app.services.search.v3.settings import settings_from_mapping, validate_search_quality_settings
import test_search_v3_execution  # noqa: F401 - shared ``world`` fixture

os.environ.setdefault("QUERY_PLANNER_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens here
os.environ.setdefault("QUERY_PLANNER_ALIAS", "planner-test")

world = base.world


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


PLAN = {
    "version": "3.0",
    "original_query": "q",
    "conditions": [base.SCENE, base.ACTIVITY],
    "expression": {"op": "AND", "children": [{"ref": "scene"}, {"ref": "activity"}]},
}
STATE = {"transport": None}


V2_ITEM = {"photo_id": 201, "file_name": "201.jpg", "thumbnail_url": "/t", "updated_at": "2026-12-09T00:00:00", "matched_tags": [], "score": 1.0}


class FakeV2:
    """Stands in for the V2 pipeline: records calls, returns one fixed item."""

    def __init__(self) -> None:
        self.calls: List[dict] = []

    def __call__(self, db, query, **kwargs):
        self.calls.append(dict(kwargs, query=query))
        return 1, [dict(V2_ITEM)], {"engine": "v2"}


class ContentOnlyEmbedder:
    """The resolved configuration adds document / query prefixes; the toy
    embedder hashes character pairs, so a shared prefix would look like
    similarity. Only the text after the prefix line is embedded here."""

    def __init__(self, inner) -> None:
        self.inner = inner

    def __call__(self, texts, **kwargs):
        return self.inner([str(text).split("\n", 1)[-1] for text in texts], **kwargs)


@pytest.fixture()
def api(world):
    engine = world["db"].get_bind()
    # The ``*_settings.project_id`` columns carry both a unique constraint and
    # ``index=True``: on SQLite ``create_all`` emits the same index twice for
    # such a table. Tables are therefore created one by one and the
    # duplicate-index error of the second statement is ignored.
    for table in Base.metadata.sorted_tables:
        try:
            Base.metadata.create_all(engine, tables=[table])
        except OperationalError as exc:  # only the duplicated index statement may fail
            assert "already exists" in str(exc), exc
    db = world["db"]
    db.add(
        ProjectQueryPlannerSettings(
            project_id=1,
            enabled=True,
            provider="llama-server",
            endpoint_url="http://127.0.0.1:9/v1",
            api_key="",
            model_name="planner-test",
            temperature=0.0,
            top_p=0.8,
            max_tokens=1536,
            timeout_seconds=10,
        )
    )
    db.add(
        ProjectEmbeddingSettings(
            project_id=1,
            provider="openai-compatible",
            endpoint_url=base.CFG["endpoint_url"],
            api_key="test",
            model_name=base.CFG["model_name"],
            embedding_dimension=base.CFG["embedding_dimension"],
            batch_size=8,
            timeout_seconds=5,
            enabled=True,
        )
    )
    db.commit()
    # The integration layer resolves the embedding configuration itself. The
    # vector identity includes the configured document prefix, so the test
    # index has to be built with exactly that configuration.
    from app.services.project_embedding_settings_service import resolve_embedding_settings_strict
    from app.services.semantic_index_service import SemanticIndexService

    real_cfg = resolve_embedding_settings_strict(db, 1)
    embedder = ContentOnlyEmbedder(world["embedder"])
    indexer = SemanticIndexService(db, embed_fn=embedder)
    for project_id in (1, 2):
        indexer.index_batch(
            project_id=project_id,
            pairs=indexer.list_analysis_pairs(project_id=project_id),
            embed_cfg=real_cfg,
        )
    db.commit()
    v3_integration.reset_v3_runtime()
    transport = FakeTransport(PLAN)
    STATE["transport"] = transport
    runtime = v3_integration.get_v3_runtime()
    runtime["planner"] = pl.V3QueryPlanner(transport=transport)
    runtime["session_factory"] = world["factory"]
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_project] = lambda project_id: SimpleNamespace(id=project_id)
    app.dependency_overrides[project_search._manager_or_none] = lambda: SimpleNamespace(id=1)
    fake_v2 = FakeV2()
    STATE["v2"] = fake_v2
    # No ``with``: entering the context would run the app lifespan and its
    # production schema check against the configured database.
    test_client = TestClient(app)
    with patch.object(retrieval_module, "embed_texts", embedder), patch.object(
        v3_integration, "search_photos", fake_v2
    ):
        yield test_client
    app.dependency_overrides.clear()
    v3_integration.reset_v3_runtime()


def _set_engine(db, version: str, v3_settings=None) -> None:
    row = db.query(ProjectSearchSettings).filter(ProjectSearchSettings.project_id == 1).first()
    if row is None:
        row = ProjectSearchSettings(project_id=1)
        db.add(row)
    quality = dict(row.search_quality_settings or {})
    quality["search_engine_version"] = version
    if v3_settings is not None:
        quality["search_v3"] = v3_settings
    validate_search_quality_settings(quality)
    row.search_quality_settings = quality
    db.commit()


def test_default_engine_is_v2_and_the_response_is_unchanged(api, world) -> None:
    response = api.get("/projects/1/search", params={"q": "海边", "debug": "true"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("search_version") is None
    assert [item["photo_id"] for item in body["items"]] == [201]
    assert all(item.get("match_group") is None for item in body["items"])
    assert STATE["transport"].calls == []  # the V3 planner is never asked
    assert len(STATE["v2"].calls) == 1


def test_v3_returns_grouped_results_and_interpretation(api, world) -> None:
    _set_engine(world["db"], "v3")
    response = api.get("/projects/1/search", params={"q": "q", "debug": "true"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["search_version"] == "v3" and body["search_status"] == "complete", (
        body["warnings"],
        body["debug"]["planner"],
    )
    assert body["matched_count"] == 3 and body["partial_match_count"] == 2  # 201/203/204 have both, 202/205 one each
    groups = [item["match_group"] for item in body["items"]]
    assert groups == ["matched"] * 3 + ["partial_match"] * 2
    assert body["interpretation"]["logic"] == "(scene AND activity)"
    assert body["debug"]["search_version"] == "v3" and body["debug"]["planner"]["invocation_count"] == 1
    assert body["debug"]["retrieval"]["rescored_candidates"] >= 2


def test_engine_override_does_not_change_the_project_setting(api, world) -> None:
    _set_engine(world["db"], "v2")
    v3 = api.get("/projects/1/search", params={"q": "q", "engine": "v3"}).json()
    assert v3["search_version"] == "v3"
    v2 = api.get("/projects/1/search", params={"q": "q"}).json()
    assert v2.get("search_version") is None


def test_explicit_legacy_modes_keep_the_v2_pipeline(api, world) -> None:
    _set_engine(world["db"], "v3")
    keyword = api.get("/projects/1/search", params={"q": "海边", "mode": "keyword"}).json()
    assert keyword.get("search_version") is None
    assert STATE["transport"].calls == [] and len(STATE["v2"].calls) == 1


def test_compare_requires_manager_and_debug(api, world) -> None:
    app.dependency_overrides[project_search._manager_or_none] = lambda: None
    forbidden = api.get("/projects/1/search", params={"q": "q", "compare": "true", "debug": "true"})
    assert forbidden.status_code == 403
    app.dependency_overrides[project_search._manager_or_none] = lambda: SimpleNamespace(id=1)
    missing_debug = api.get("/projects/1/search", params={"q": "q", "compare": "true"})
    assert missing_debug.status_code == 422
    both = api.get("/projects/1/search", params={"q": "q", "compare": "true", "debug": "true"}).json()
    comparison = both["debug"]["compare"]
    assert set(comparison) >= {"selected", "v2", "v3", "overlap_at_10"}
    assert isinstance(comparison["v3"].get("matched_count"), int)


def test_results_are_cached_until_the_project_epoch_changes(api, world) -> None:
    _set_engine(world["db"], "v3", {"result_cache_ttl_seconds": 60})
    first = api.get("/projects/1/search", params={"q": "q"}).json()
    runtime = v3_integration.get_v3_runtime()
    assert runtime["result_cache"].stats()["entries"] == 1
    second = api.get("/projects/1/search", params={"q": "q"}).json()
    assert second["items"] == first["items"]
    assert runtime["result_cache"].stats()["hits"] == 1
    from app.services.search.result_cache import bump_project_search_cache_epoch

    bump_project_search_cache_epoch(world["db"], 1, reason="test")
    world["db"].commit()
    third = api.get("/projects/1/search", params={"q": "q"}).json()
    assert third["items"] == first["items"]  # same data, but recomputed under the new epoch
    assert runtime["result_cache"].stats()["misses"] >= 2


def test_degraded_results_are_never_cached(api, world) -> None:
    _set_engine(world["db"], "v3", {"result_cache_ttl_seconds": 60})

    class Broken:
        def __call__(self, **kwargs):
            raise pl.PlannerTransportError("down")

    v3_integration.get_v3_runtime()["planner"] = pl.V3QueryPlanner(transport=Broken())
    body = api.get("/projects/1/search", params={"q": "q"}).json()
    assert body["search_status"] == "degraded" and body["warnings"]
    assert v3_integration.get_v3_runtime()["result_cache"].stats()["entries"] == 0


def test_invalid_engine_version_is_rejected_when_saved() -> None:
    with pytest.raises(ValueError):
        validate_search_quality_settings({"search_engine_version": "v9"})
    with pytest.raises(ValueError):
        validate_search_quality_settings({"search_v3": {"reranker_mode": "vision"}})
    validate_search_quality_settings({"search_engine_version": "v3", "search_v3": {"candidate_budget": "many"}})
    settings, notes = settings_from_mapping({"candidate_budget": "many", "retriever_top_k": 99999})
    assert settings.candidate_budget == 2000 and settings.retriever_top_k == 500
    assert any("candidate_budget" in note for note in notes) and any("retriever_top_k" in note for note in notes)


def test_the_guaranteed_execution_window_is_bounded_and_stays_below_the_budget() -> None:
    defaults, notes = settings_from_mapping({})
    assert (defaults.execution_timeout_seconds, defaults.execution_min_seconds) == (15.0, 5.0) and notes == []
    settings, notes = settings_from_mapping({"execution_min_seconds": 99, "execution_timeout_seconds": 4})
    assert (settings.execution_timeout_seconds, settings.execution_min_seconds) == (4.0, 2.0)
    assert any("clamped" in note for note in notes) and any("must be below" in note for note in notes)


def test_effective_settings_expose_the_engine_choice(api, world) -> None:
    _set_engine(world["db"], "v3", {"retriever_top_k": 20})
    response = api.get("/projects/1/settings/effective")
    assert response.status_code == 200, response.text
    search = response.json()["search"]
    assert search["search_engine_version"]["value"] == "v3"
    assert search["search_v3_settings"]["value"] == {"retriever_top_k": 20}


def test_a_fact_only_query_pages_through_the_exact_total(api, world) -> None:
    """R11: "photos of 2019" is counted in SQL and every page is reachable."""
    _set_engine(world["db"], "v3")
    STATE["transport"].plan = {
        "version": "3.0",
        "original_query": "q",
        "conditions": [base.TIME_2019],
        "expression": {"op": "AND", "children": [{"ref": "time"}]},
    }
    seen = []
    for page in (1, 2, 3):
        body = api.get("/projects/1/search", params={"q": "2019", "page": page, "page_size": 2, "debug": "true"}).json()
        assert body["total"] == 4 and body["matched_count"] == 4 and body["counts_exact"] is True, body
        assert not any("lower bound" in item for item in body["warnings"])
        seen.append([item["photo_id"] for item in body["items"]])
    assert seen == [[207, 205], [202, 201], []]
