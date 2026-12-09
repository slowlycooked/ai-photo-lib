from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.routers.project_tags as project_tags_router
from app.routers.project_tags import TAG_COUNT_LIMIT, project_tags
from app.schemas.tags import TagCount
from app.services.project_tag_counts_service import empty_tag_groups


class FakeState:
    def __init__(self, *, dirty_epoch: int, built_epoch: int):
        self.dirty_epoch = dirty_epoch
        self.built_epoch = built_epoch
        self.built_at = None
        self.built_duration_ms = None
        self.built_row_count = None
        self.last_error = None


class FakeRefresher:
    def __init__(self):
        self.requests: list[int] = []

    def request_rebuild(self, project_id: int) -> bool:
        self.requests.append(project_id)
        return True


def _install(monkeypatch, *, state, rows=None):
    calls = {"rebuild": [], "load": [], "state": []}

    def fake_get_state(db, project_id):
        calls["state"].append(project_id)
        return state

    def fake_rebuild(db, project_id):
        calls["rebuild"].append(project_id)
        return FakeState(dirty_epoch=0, built_epoch=0)

    def fake_load(db, project_id, *, limit):
        calls["load"].append((project_id, limit))
        groups = empty_tag_groups()
        for category, tag, count in rows or []:
            groups[category].append(TagCount(tag=tag, count=count))
        return groups

    refresher = FakeRefresher()
    monkeypatch.setattr(project_tags_router, "get_tag_count_state", fake_get_state)
    monkeypatch.setattr(project_tags_router, "rebuild_project_tag_counts", fake_rebuild)
    monkeypatch.setattr(project_tags_router, "load_top_tag_counts", fake_load)
    monkeypatch.setattr(project_tags_router, "tag_counts_refresher", refresher)
    return calls, refresher


def test_never_built_project_is_rebuilt_inline_once(monkeypatch):
    calls, refresher = _install(
        monkeypatch,
        state=None,
        rows=[("scene_tags", "beach", 4), ("location_clues", "shanghai", 1)],
    )

    response = project_tags(project_id=7, project=object(), db=object())

    assert calls["rebuild"] == [7]
    assert refresher.requests == []
    assert calls["load"] == [(7, TAG_COUNT_LIMIT)]
    assert response.scene_tags[0].tag == "beach"
    assert response.scene_tags[0].count == 4
    assert response.location_clues[0].tag == "shanghai"
    assert response.object_tags == []
    assert response.activity_tags == []
    assert response.quality_tags == []
    assert response.search_keywords == []


def test_state_row_with_negative_built_epoch_counts_as_never_built(monkeypatch):
    calls, refresher = _install(
        monkeypatch, state=FakeState(dirty_epoch=12, built_epoch=-1), rows=[]
    )

    project_tags(project_id=3, project=object(), db=object())

    assert calls["rebuild"] == [3]
    assert refresher.requests == []


def test_fresh_project_is_served_from_stored_counts_without_rebuild(monkeypatch):
    calls, refresher = _install(
        monkeypatch,
        state=FakeState(dirty_epoch=5, built_epoch=5),
        rows=[("search_keywords", "neon", 9)],
    )

    response = project_tags(project_id=11, project=object(), db=object())

    assert calls["rebuild"] == []
    assert refresher.requests == []
    assert calls["state"] == [11]
    assert response.search_keywords[0].count == 9


def test_stale_project_serves_stored_rows_and_schedules_background_rebuild(monkeypatch):
    calls, refresher = _install(
        monkeypatch,
        state=FakeState(dirty_epoch=73243, built_epoch=73200),
        rows=[("object_tags", "camera", 3)],
    )

    response = project_tags(project_id=4, project=object(), db=object())

    assert calls["rebuild"] == []
    assert refresher.requests == [4]
    assert response.object_tags[0].tag == "camera"


def test_router_refresher_uses_the_configured_min_interval():
    from app.config import settings
    from app.services.project_tag_counts_service import TagCountsBackgroundRefresher

    refresher = project_tags_router.tag_counts_refresher
    assert isinstance(refresher, TagCountsBackgroundRefresher)
    assert refresher.min_interval_seconds == settings.tag_counts_rebuild_min_interval_seconds


def test_response_schema_keeps_location_clues_optional_default():
    # Guards the contract other clients may rely on: the field is optional with
    # an empty default even if a category is absent from the stored rows.
    response = project_tags_router.TagsResponse(**empty_tag_groups())
    assert response.location_clues == []
    assert SimpleNamespace(**response.model_dump()).scene_tags == []
