"""Precomputed per-project tag counts.

The ``/projects/{id}/tags`` endpoint used to aggregate every tag of every
analysed photo on request. On a 30k-photo library with ~50 tags per photo that
meant unnesting ~1.7M rows and running ``COUNT(DISTINCT)`` + a window ranking,
which took 50-75s and was CPU-bound. The on-demand cache could not hide it
because it was keyed on the search cache epoch, which is bumped after every
single AI job.

This service keeps the counts in ``project_tag_counts`` (derived data) and
tracks freshness in ``project_tag_count_state``:

* Database triggers bump ``dirty_epoch`` whenever ``photos`` or
  ``photo_ai_analysis`` change for a project (see alembic 045). That covers
  every write path — AI re-analysis, quarantine move/restore, cleanup, scan
  prune, bulk reindex — without application-level hooks that could be missed.
* ``rebuild_project_tag_counts`` recomputes the whole project under an advisory
  lock and applies the result as an upsert/delete diff, so only rows whose
  count actually changed are touched.
* The router serves whatever is stored, rebuilding synchronously only when the
  project has never been built, and otherwise asking
  ``tag_counts_refresher`` for a background rebuild when the state is stale.

Reads are a per-category top-N index scan (a few hundred rows), independent of
library size.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..database import SessionLocal
# The state/counts rows reference projects(id); importing the model keeps the
# referenced table in Base.metadata even when this module is imported on its
# own (scripts, tests), otherwise ORM flush cannot resolve the foreign key.
from ..models.project import Project  # noqa: F401
from ..models.tag_counts import ProjectTagCount
from ..models.tag_counts import ProjectTagCountState
from ..schemas.tags import TagCount

logger = logging.getLogger(__name__)

TAG_COUNT_CATEGORIES: tuple[str, ...] = (
    "scene_tags",
    "object_tags",
    "activity_tags",
    "quality_tags",
    "search_keywords",
    "location_clues",
)

# Session-local settings for the aggregation: the hash aggregate over ~1.5M
# unnested rows needs more than the 4MB default to stay single-batch, and
# Memoize only wastes memory here because almost every photo has a different
# tag array (measured ~20% hit rate, 86MB of cache at 64MB work_mem).
_REBUILD_WORK_MEM = "32MB"

_ADVISORY_LOCK_SQL = text(
    "SELECT pg_advisory_xact_lock(hashtextextended(:lock_name, 0))"
)

_CREATE_NEW_COUNTS_SQL = text(
    """
    CREATE TEMP TABLE tmp_project_tag_counts_new (
      category text COLLATE "C" NOT NULL,
      tag text COLLATE "C" NOT NULL,
      cnt integer NOT NULL
    ) ON COMMIT DROP
    """
)

# ``COLLATE "C"`` on the sort/group keys avoids strcoll on every tie. Counts
# are small integers, so ties are the common case; under the database default
# en_HK.UTF-8 collation the ranking sort alone cost ~60us per row.
# The per-row ``SELECT DISTINCT`` guards against duplicate tags inside one
# array: photo_ai_analysis has one row per photo, so COUNT(*) is then exactly
# the number of distinct photos carrying the tag.
_AGGREGATE_SQL = text(
    """
    INSERT INTO tmp_project_tag_counts_new (category, tag, cnt)
    WITH expanded AS (
      SELECT tg.category COLLATE "C" AS category, d.tag COLLATE "C" AS tag, paa.photo_id
      FROM photo_ai_analysis paa
      JOIN photos p ON p.id = paa.photo_id AND p.project_id = paa.project_id
      CROSS JOIN LATERAL (
        VALUES
          ('scene_tags'::text, paa.scene_tags),
          ('object_tags'::text, paa.object_tags),
          ('activity_tags'::text, paa.activity_tags),
          ('quality_tags'::text, paa.quality_tags),
          ('search_keywords'::text, paa.search_keywords),
          ('location_clues'::text, paa.location_clues)
      ) AS tg(category, tags)
      CROSS JOIN LATERAL (SELECT DISTINCT unnest(tg.tags) AS tag) d
      WHERE paa.project_id = :pid
        AND p.deleted_at IS NULL
        AND d.tag IS NOT NULL
    )
    SELECT category, tag, COUNT(*)::integer AS cnt
    FROM expanded
    GROUP BY category, tag
    """
)

_UPSERT_COUNTS_SQL = text(
    """
    INSERT INTO project_tag_counts AS t (project_id, category, tag, cnt, updated_at)
    SELECT :pid, n.category, n.tag, n.cnt, now()
    FROM tmp_project_tag_counts_new n
    ON CONFLICT (project_id, category, tag) DO UPDATE
      SET cnt = EXCLUDED.cnt, updated_at = now()
    WHERE t.cnt IS DISTINCT FROM EXCLUDED.cnt
    """
)

_DELETE_STALE_COUNTS_SQL = text(
    """
    DELETE FROM project_tag_counts t
    WHERE t.project_id = :pid
      AND NOT EXISTS (
        SELECT 1 FROM tmp_project_tag_counts_new n
        WHERE n.category = t.category AND n.tag = t.tag
      )
    """
)

_COUNT_NEW_ROWS_SQL = text("SELECT COUNT(*) FROM tmp_project_tag_counts_new")

_TOP_TAGS_SQL = text(
    """
    SELECT cats.category, c.tag, c.cnt
    FROM unnest(CAST(:categories AS text[])) AS cats(category)
    CROSS JOIN LATERAL (
      SELECT t.tag, t.cnt
      FROM project_tag_counts t
      WHERE t.project_id = :pid AND t.category = cats.category
      ORDER BY t.cnt DESC, t.tag
      LIMIT :limit
    ) AS c
    """
)


def _lock_name(project_id: int) -> str:
    return f"ai-photo-lib:project_tag_counts:{project_id}"


def empty_tag_groups() -> dict[str, list[TagCount]]:
    return {category: [] for category in TAG_COUNT_CATEGORIES}


def get_tag_count_state(db: Session, project_id: int) -> Optional[ProjectTagCountState]:
    return (
        db.query(ProjectTagCountState)
        .filter(ProjectTagCountState.project_id == project_id)
        .first()
    )


def is_never_built(state: Optional[ProjectTagCountState]) -> bool:
    return state is None or state.built_epoch is None or state.built_epoch < 0


def is_stale(state: ProjectTagCountState) -> bool:
    return state.dirty_epoch != state.built_epoch


def mark_project_tag_counts_dirty(db: Session, project_id: int, *, increment: int = 1) -> int:
    """Application-level mirror of the database dirty trigger.

    Production relies on the triggers from alembic 045; this exists for
    non-PostgreSQL databases (tests) and for operational scripts that need to
    force a rebuild.
    """
    state = get_tag_count_state(db, project_id)
    if state is None:
        state = ProjectTagCountState(project_id=project_id, dirty_epoch=increment, built_epoch=-1)
        db.add(state)
    else:
        state.dirty_epoch = int(state.dirty_epoch or 0) + increment
    db.flush()
    return int(state.dirty_epoch)


def _upsert_state(
    db: Session,
    project_id: int,
    *,
    built_epoch: int,
    built_duration_ms: int,
    built_row_count: int,
) -> ProjectTagCountState:
    state = get_tag_count_state(db, project_id)
    now = datetime.now(timezone.utc)
    if state is None:
        state = ProjectTagCountState(
            project_id=project_id,
            dirty_epoch=0,
            built_epoch=built_epoch,
            built_at=now,
            built_duration_ms=built_duration_ms,
            built_row_count=built_row_count,
        )
        db.add(state)
    else:
        # Only the built_* columns are written: dirty_epoch may have advanced
        # while the aggregation ran, and that must leave the project stale.
        state.built_epoch = built_epoch
        state.built_at = now
        state.built_duration_ms = built_duration_ms
        state.built_row_count = built_row_count
        state.last_error = None
    db.flush()
    return state


def _record_rebuild_error(db: Session, project_id: int, error: BaseException) -> None:
    """Best-effort: persist the failure so operators can see it without logs."""
    try:
        state = get_tag_count_state(db, project_id)
        if state is None:
            state = ProjectTagCountState(project_id=project_id, dirty_epoch=0, built_epoch=-1)
            db.add(state)
        state.last_error = f"{type(error).__name__}: {error}"[:2000]
        db.commit()
    except Exception:  # noqa: BLE001 — never mask the original failure
        db.rollback()
        logger.warning("tag_counts: could not record rebuild error project_id=%s", project_id)


def rebuild_project_tag_counts(db: Session, project_id: int) -> ProjectTagCountState:
    """Recompute ``project_tag_counts`` for one project and mark it fresh.

    Commits on success and rolls back on failure. The whole rebuild runs under
    a transaction-scoped advisory lock so concurrent rebuilds of the same
    project (API request, background thread, backfill script) serialise and
    the later ones find the state already fresh.
    """
    started = time.perf_counter()
    try:
        db.execute(_ADVISORY_LOCK_SQL, {"lock_name": _lock_name(project_id)})

        # Serialised now: another process may have just rebuilt this project.
        state = get_tag_count_state(db, project_id)
        if state is not None and not is_never_built(state) and not is_stale(state):
            db.commit()
            return state

        # The epoch the new rows will reflect. Changes landing after this read
        # bump dirty_epoch further and leave the project stale afterwards.
        dirty_epoch = int(state.dirty_epoch or 0) if state is not None else 0

        # SET does not accept bind parameters; the value is a module constant.
        db.execute(text(f"SET LOCAL work_mem = '{_REBUILD_WORK_MEM}'"))
        db.execute(text("SET LOCAL enable_memoize = off"))
        db.execute(_CREATE_NEW_COUNTS_SQL)
        db.execute(_AGGREGATE_SQL, {"pid": project_id})
        # Fresh stats on the temp table keep the anti-join/upsert plans stable
        # (hash joins) as the project grows; it is a few ms per 100k rows.
        db.execute(text("ANALYZE tmp_project_tag_counts_new"))
        db.execute(_UPSERT_COUNTS_SQL, {"pid": project_id})
        db.execute(_DELETE_STALE_COUNTS_SQL, {"pid": project_id})
        row_count = int(db.execute(_COUNT_NEW_ROWS_SQL).scalar_one())

        duration_ms = int((time.perf_counter() - started) * 1000)
        state = _upsert_state(
            db,
            project_id,
            built_epoch=dirty_epoch,
            built_duration_ms=duration_ms,
            built_row_count=row_count,
        )
        db.commit()
        logger.info(
            "tag_counts rebuilt project_id=%s rows=%s duration_ms=%s",
            project_id,
            row_count,
            duration_ms,
        )
        return state
    except Exception as exc:
        db.rollback()
        _record_rebuild_error(db, project_id, exc)
        logger.warning(
            "tag_counts rebuild failed project_id=%s error=%s",
            project_id,
            type(exc).__name__,
        )
        raise


def load_top_tag_counts(
    db: Session, project_id: int, *, limit: int = 100
) -> dict[str, list[TagCount]]:
    """Top-N tags per category from the precomputed table (index-only reads)."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    rows = db.execute(
        _TOP_TAGS_SQL,
        {"pid": project_id, "categories": list(TAG_COUNT_CATEGORIES), "limit": limit},
    ).fetchall()
    groups = empty_tag_groups()
    for category, tag, count in rows:
        if category in groups:
            groups[category].append(TagCount(tag=tag, count=int(count)))
    return groups


def load_tag_counts_page(
    db: Session,
    project_id: int,
    *,
    category: str,
    page: int,
    page_size: int,
    query: Optional[str] = None,
    sort: str = "count_desc",
) -> tuple[int, list[TagCount]]:
    """Return one server-paged category without materialising other groups."""
    if page < 1:
        raise ValueError("page must be >= 1")
    if page_size < 1:
        raise ValueError("page_size must be >= 1")
    if category not in TAG_COUNT_CATEGORIES:
        raise ValueError("unknown tag category")

    tag_query = db.query(ProjectTagCount).filter(
        ProjectTagCount.project_id == project_id,
        ProjectTagCount.category == category,
    )
    if query:
        tag_query = tag_query.filter(ProjectTagCount.tag.ilike(f"%{query}%"))

    total = tag_query.count()
    order_by = (
        (ProjectTagCount.tag.asc(),)
        if sort == "tag_asc"
        else (ProjectTagCount.cnt.desc(), ProjectTagCount.tag.asc())
    )
    rows = (
        tag_query.order_by(*order_by)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return total, [TagCount(tag=row.tag, count=int(row.cnt)) for row in rows]


class TagCountsBackgroundRefresher:
    """Single-flight, rate-limited background rebuilds.

    ``request_rebuild`` never blocks: it starts a daemon thread unless a
    rebuild for the same project is already running or started within
    ``min_interval_seconds``. A failed rebuild is logged and simply retried on
    a later request; callers keep serving the stored (slightly stale) counts.
    """

    def __init__(
        self,
        *,
        min_interval_seconds: float,
        rebuild: Callable[[Session, int], object] = rebuild_project_tag_counts,
        session_factory: Callable[[], Session] = SessionLocal,
    ) -> None:
        self._min_interval_seconds = min_interval_seconds
        self._rebuild = rebuild
        self._session_factory = session_factory
        self._lock = threading.Lock()
        self._inflight: set[int] = set()
        self._last_started: dict[int, float] = {}

    @property
    def min_interval_seconds(self) -> float:
        return self._min_interval_seconds

    @property
    def inflight_projects(self) -> frozenset[int]:
        with self._lock:
            return frozenset(self._inflight)

    def request_rebuild(self, project_id: int) -> bool:
        """Schedule a rebuild; returns True if this call started one."""
        now = time.monotonic()
        with self._lock:
            if project_id in self._inflight:
                return False
            last = self._last_started.get(project_id)
            if last is not None and (now - last) < self._min_interval_seconds:
                return False
            self._inflight.add(project_id)
            self._last_started[project_id] = now
        thread = threading.Thread(
            target=self._run,
            args=(project_id,),
            name=f"tag-counts-rebuild-{project_id}",
            daemon=True,
        )
        thread.start()
        return True

    def _run(self, project_id: int) -> None:
        try:
            db = self._session_factory()
            try:
                self._rebuild(db, project_id)
            finally:
                db.close()
        except Exception as exc:  # noqa: BLE001 — background path, keep serving stale rows
            logger.warning(
                "tag_counts background rebuild failed project_id=%s error=%s",
                project_id,
                type(exc).__name__,
            )
        finally:
            with self._lock:
                self._inflight.discard(project_id)
