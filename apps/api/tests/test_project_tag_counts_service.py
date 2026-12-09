from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

import app.services.project_tag_counts_service as svc
from app.database import Base
from app.models.project import Project  # noqa: F401 — registers metadata for create_all
from app.models.tag_counts import ProjectTagCount, ProjectTagCountState
from app.services.project_tag_counts_service import (
    TAG_COUNT_CATEGORIES,
    TagCountsBackgroundRefresher,
    get_tag_count_state,
    is_never_built,
    is_stale,
    load_top_tag_counts,
    mark_project_tag_counts_dirty,
    rebuild_project_tag_counts,
)


class FakeState:
    def __init__(self, *, dirty_epoch: int, built_epoch: int):
        self.dirty_epoch = dirty_epoch
        self.built_epoch = built_epoch
        self.built_at = None
        self.built_duration_ms = None
        self.built_row_count = None
        self.last_error = None


class FakeResult:
    def __init__(self, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one(self):
        return self._scalar

    def fetchall(self):
        return list(self._rows)


class FakeSession:
    """Records executed statements in order and the transaction boundaries."""

    def __init__(self, *, rows=None, scalar=None):
        self.executions: list[tuple[str, object]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0
        self._rows = rows
        self._scalar = scalar

    def execute(self, statement, params=None):
        self.executions.append((str(statement), params))
        if "COUNT(*) FROM tmp_project_tag_counts_new" in str(statement):
            return FakeResult(scalar=self._scalar)
        return FakeResult(rows=self._rows)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closes += 1

    def flush(self):
        pass

    def statements(self) -> list[str]:
        return [" ".join(sql.split()) for sql, _ in self.executions]


# ── pure state helpers ──────────────────────────────────────────────────────


def test_never_built_and_stale_rules():
    assert is_never_built(None)
    assert is_never_built(FakeState(dirty_epoch=3, built_epoch=-1))
    assert not is_never_built(FakeState(dirty_epoch=3, built_epoch=0))
    assert is_stale(FakeState(dirty_epoch=73243, built_epoch=73200))
    assert is_stale(FakeState(dirty_epoch=0, built_epoch=1))
    assert not is_stale(FakeState(dirty_epoch=5, built_epoch=5))


def test_categories_cover_every_response_field():
    assert TAG_COUNT_CATEGORIES == (
        "scene_tags",
        "object_tags",
        "activity_tags",
        "quality_tags",
        "search_keywords",
        "location_clues",
    )


# ── read path ───────────────────────────────────────────────────────────────


def test_load_top_tag_counts_reads_all_categories_in_one_query():
    db = FakeSession(
        rows=[
            ("scene_tags", "beach", 4),
            ("scene_tags", "city", 2),
            ("search_keywords", "neon", 3),
        ]
    )

    groups = load_top_tag_counts(db, project_id=7, limit=100)

    assert len(db.executions) == 1
    statement, params = db.executions[0]
    assert params == {"pid": 7, "categories": list(TAG_COUNT_CATEGORIES), "limit": 100}
    assert "SELECT cats.category, c.tag, c.cnt" in statement
    assert "CROSS JOIN LATERAL" in statement
    assert "ORDER BY t.cnt DESC, t.tag" in statement
    assert "LIMIT :limit" in statement
    assert "COUNT(DISTINCT" not in statement
    assert groups["scene_tags"] == [svc.TagCount(tag="beach", count=4), svc.TagCount(tag="city", count=2)]
    assert groups["search_keywords"][0].count == 3
    assert groups["object_tags"] == []
    assert groups["location_clues"] == []
    assert set(groups) == set(TAG_COUNT_CATEGORIES)


def test_load_top_tag_counts_rejects_non_positive_limit():
    with pytest.raises(ValueError):
        load_top_tag_counts(FakeSession(), project_id=1, limit=0)
    with pytest.raises(ValueError):
        load_top_tag_counts(FakeSession(), project_id=1, limit=-5)


# ── rebuild path ────────────────────────────────────────────────────────────


def _patch_state(monkeypatch, state):
    monkeypatch.setattr(svc, "get_tag_count_state", lambda db, project_id: state)


def test_rebuild_runs_locked_aggregation_and_commits(monkeypatch):
    state = FakeState(dirty_epoch=73243, built_epoch=73200)
    _patch_state(monkeypatch, state)
    db = FakeSession(scalar=99375)

    result = rebuild_project_tag_counts(db, project_id=4)

    statements = db.statements()
    assert statements[0].startswith("SELECT pg_advisory_xact_lock")
    assert "SET LOCAL work_mem = '32MB'" in statements
    assert "SET LOCAL enable_memoize = off" in statements
    assert any("CREATE TEMP TABLE tmp_project_tag_counts_new" in s for s in statements)
    assert any(s.startswith("ANALYZE tmp_project_tag_counts_new") for s in statements)
    aggregate = next(s for s in statements if "INSERT INTO tmp_project_tag_counts_new" in s)
    assert "COUNT(*)::integer" in aggregate
    assert "COUNT(DISTINCT" not in aggregate
    assert "SELECT DISTINCT unnest(tg.tags)" in aggregate
    assert aggregate.count("COLLATE \"C\"") >= 2
    assert "p.deleted_at IS NULL" in aggregate
    assert "'location_clues'::text" in aggregate
    upsert = next(s for s in statements if "INSERT INTO project_tag_counts" in s)
    assert "ON CONFLICT (project_id, category, tag) DO UPDATE" in upsert
    assert "WHERE t.cnt IS DISTINCT FROM EXCLUDED.cnt" in upsert
    delete = next(s for s in statements if s.startswith("DELETE FROM project_tag_counts"))
    assert "NOT EXISTS" in delete
    assert db.executions[0][1] == {"lock_name": "ai-photo-lib:project_tag_counts:4"}
    assert db.executions[next(i for i, s in enumerate(statements) if "INSERT INTO tmp_project_tag_counts_new" in s)][1] == {"pid": 4}
    assert db.commits == 1
    assert db.rollbacks == 0
    assert result is state
    assert result.built_epoch == 73243
    assert result.built_row_count == 99375
    assert result.built_duration_ms is not None
    assert result.last_error is None


def test_rebuild_records_the_epoch_it_built_not_a_later_dirty_epoch(monkeypatch):
    # dirty_epoch advances while the aggregation runs (a trigger fires in a
    # concurrent transaction and is visible to the state object). The rebuild
    # must still record the epoch it actually computed from, so the project
    # stays stale and gets rebuilt again afterwards.
    state = FakeState(dirty_epoch=10, built_epoch=5)
    _patch_state(monkeypatch, state)
    db = FakeSession(scalar=1)
    original_execute = db.execute

    def execute(statement, params=None):
        result = original_execute(statement, params)
        if "INSERT INTO tmp_project_tag_counts_new" in str(statement):
            state.dirty_epoch = 11  # concurrent change landed
        return result

    db.execute = execute

    rebuild_project_tag_counts(db, project_id=1)

    assert state.built_epoch == 10
    assert state.dirty_epoch == 11
    assert is_stale(state)


def test_rebuild_is_a_noop_when_another_process_already_made_it_fresh(monkeypatch):
    state = FakeState(dirty_epoch=3, built_epoch=3)
    _patch_state(monkeypatch, state)
    db = FakeSession()

    rebuild_project_tag_counts(db, project_id=2)

    assert len(db.executions) == 1  # advisory lock only
    assert db.commits == 1  # releases the transaction-scoped lock
    assert db.rollbacks == 0


def test_rebuild_rolls_back_records_error_and_reraises(monkeypatch):
    state = FakeState(dirty_epoch=2, built_epoch=-1)
    _patch_state(monkeypatch, state)
    db = FakeSession()
    original_execute = db.execute

    def execute(statement, params=None):
        if "INSERT INTO tmp_project_tag_counts_new" in str(statement):
            raise RuntimeError("statement timeout")
        return original_execute(statement, params)

    db.execute = execute

    with pytest.raises(RuntimeError, match="statement timeout"):
        rebuild_project_tag_counts(db, project_id=5)

    assert db.rollbacks == 1
    assert db.commits == 1  # only the best-effort error record
    assert state.built_epoch == -1
    assert "RuntimeError: statement timeout" in state.last_error


def test_rebuild_creates_state_when_project_has_none(monkeypatch):
    # First ever build: no state row -> dirty_epoch starts at 0 and a row is created.
    holder = {"state": None}
    monkeypatch.setattr(
        svc, "get_tag_count_state", lambda db, project_id: holder["state"]
    )
    created = FakeState(dirty_epoch=0, built_epoch=-1)

    original_upsert = svc._upsert_state

    def upsert(db, project_id, *, built_epoch, built_duration_ms, built_row_count):
        holder["state"] = created
        return original_upsert(db, project_id, built_epoch=built_epoch,
                               built_duration_ms=built_duration_ms, built_row_count=built_row_count)

    monkeypatch.setattr(svc, "_upsert_state", upsert)
    monkeypatch.setattr(svc, "get_tag_count_state", lambda db, project_id: holder["state"])
    db = FakeSession(scalar=0)

    result = rebuild_project_tag_counts(db, project_id=9)

    assert result.built_epoch == 0
    assert result.built_row_count == 0
    assert not is_stale(result)


# ── dirty marking on a real (SQLite) session ───────────────────────────────


def _sqlite_session():
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Project.__table__,
            ProjectTagCount.__table__,
            ProjectTagCountState.__table__,
        ],
    )
    return sessionmaker(bind=engine)()


def test_mark_dirty_creates_then_increments_state_row():
    db = _sqlite_session()
    assert get_tag_count_state(db, 1) is None

    assert mark_project_tag_counts_dirty(db, 1) == 1
    assert mark_project_tag_counts_dirty(db, 1) == 2
    assert mark_project_tag_counts_dirty(db, 1, increment=5) == 7
    assert mark_project_tag_counts_dirty(db, 2) == 1
    db.commit()

    state = get_tag_count_state(db, 1)
    assert (state.dirty_epoch, state.built_epoch) == (7, -1)
    assert is_never_built(state)


# ── background refresher ────────────────────────────────────────────────────


class ControllableRebuild:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls: list[tuple[int, bool]] = []
        self.error: Exception | None = None

    def __call__(self, db, project_id):
        self.calls.append((project_id, db.closed))
        self.started.set()
        assert self.release.wait(timeout=5)
        if self.error:
            raise self.error


class ClosableSession:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_refresher_is_single_flight_and_closes_its_session():
    rebuild = ControllableRebuild()
    sessions: list[ClosableSession] = []

    def factory():
        session = ClosableSession()
        sessions.append(session)
        return session

    refresher = TagCountsBackgroundRefresher(min_interval_seconds=0, rebuild=rebuild, session_factory=factory)

    assert refresher.request_rebuild(4) is True
    assert rebuild.started.wait(timeout=5)
    assert refresher.inflight_projects == frozenset({4})
    assert refresher.request_rebuild(4) is False  # already running

    rebuild.release.set()
    _wait_until(lambda: 4 not in refresher.inflight_projects)

    assert rebuild.calls == [(4, False)]
    assert len(sessions) == 1 and sessions[0].closed


def test_refresher_throttles_repeated_requests_per_project():
    rebuild = ControllableRebuild()
    rebuild.release.set()
    refresher = TagCountsBackgroundRefresher(min_interval_seconds=3600, rebuild=rebuild, session_factory=ClosableSession)

    assert refresher.request_rebuild(1) is True
    _wait_until(lambda: 1 not in refresher.inflight_projects)
    assert refresher.request_rebuild(1) is False  # within min interval
    assert refresher.request_rebuild(2) is True  # other projects unaffected
    _wait_until(lambda: 2 not in refresher.inflight_projects)
    assert sorted(pid for pid, _ in rebuild.calls) == [1, 2]


def test_refresher_swallows_rebuild_failures_and_clears_inflight():
    rebuild = ControllableRebuild()
    rebuild.error = RuntimeError("db unavailable")
    rebuild.release.set()
    refresher = TagCountsBackgroundRefresher(min_interval_seconds=0, rebuild=rebuild, session_factory=ClosableSession)

    assert refresher.request_rebuild(3) is True
    _wait_until(lambda: 3 not in refresher.inflight_projects)
    assert rebuild.calls == [(3, False)]


def _wait_until(predicate, timeout: float = 5.0) -> None:
    done = threading.Event()

    def watcher():
        while not predicate():
            if done.wait(0.005):
                return
        done.set()

    thread = threading.Thread(target=watcher, daemon=True)
    thread.start()
    assert done.wait(timeout=timeout), "condition not reached in time"
