#!/usr/bin/env python3
"""Build the precomputed tag counts for every active project.

Run once after ``alembic upgrade head`` (revision 045_add_project_tag_counts)
and before restarting the API, so the first ``/projects/{id}/tags`` request
does not have to build inline:

    cd apps/api && .venv/bin/python backfill_tag_counts.py            # all projects
    cd apps/api && .venv/bin/python backfill_tag_counts.py 3 4        # selected ids
    cd apps/api && .venv/bin/python backfill_tag_counts.py --force    # rebuild even if fresh

The rebuild itself is the same code path the API uses
(``project_tag_counts_service.rebuild_project_tag_counts``): advisory-locked,
upsert/diff apply, and a no-op for projects whose counts are already fresh.
Finishes with ``ANALYZE`` on the two new tables so the planner has real stats
for the top-N index scans.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.config import settings  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.services.project_tag_counts_service import (  # noqa: E402
    is_stale,
    mark_project_tag_counts_dirty,
    rebuild_project_tag_counts,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("project_ids", nargs="*", type=int, help="only these project ids")
    parser.add_argument(
        "--force",
        action="store_true",
        help="rebuild even when the stored counts are already fresh",
    )
    parser.add_argument(
        "--no-analyze",
        action="store_true",
        help="skip ANALYZE on the new tables",
    )
    args = parser.parse_args(argv)

    engine = create_engine(str(settings.database_url))
    session_factory = sessionmaker(bind=engine)
    db = session_factory()
    failures = 0
    try:
        query = db.query(Project).filter(Project.deleted_at.is_(None))
        if args.project_ids:
            query = query.filter(Project.id.in_(args.project_ids))
        projects = query.order_by(Project.id).all()
        if not projects:
            print("no matching projects")

        for project in projects:
            if args.force:
                mark_project_tag_counts_dirty(db, project.id)
                db.commit()
            started = time.perf_counter()
            try:
                state = rebuild_project_tag_counts(db, project.id)
            except Exception as exc:  # noqa: BLE001 — report every project, exit non-zero
                failures += 1
                print(f"project {project.id}: FAILED {type(exc).__name__}: {exc}")
                continue
            wall_ms = int((time.perf_counter() - started) * 1000)
            stale = " STALE (changed during rebuild; API will refresh)" if is_stale(state) else ""
            print(
                f"project {project.id}: rows={state.built_row_count} "
                f"rebuild_ms={state.built_duration_ms} wall_ms={wall_ms} "
                f"built_epoch={state.built_epoch} dirty_epoch={state.dirty_epoch}{stale}"
            )

        if not args.no_analyze:
            db.execute(text("ANALYZE project_tag_counts"))
            db.execute(text("ANALYZE project_tag_count_state"))
            db.commit()
            print("analyzed project_tag_counts, project_tag_count_state")
    finally:
        db.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
