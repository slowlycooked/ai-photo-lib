#!/usr/bin/env python3
"""Semantic index migration tool for Photo Understanding V3 (Stage A / C).

Nothing here runs on a schedule and nothing re-analyzes the whole library.
Every command needs an explicit ``--project-id`` (or ``--all-projects`` for the
read-only and Stage A commands).

Usage (from apps/api, with the virtualenv active):

    python backfill_semantic_index.py status  --project-id 1
    python backfill_semantic_index.py backfill --project-id 1 --scope missing --dry-run
    python backfill_semantic_index.py backfill --project-id 1 --scope missing --batch-size 50 --sleep-seconds 0.5
    python backfill_semantic_index.py backfill --project-id 1 --scope missing --after-photo-id 48120   # resume
    python backfill_semantic_index.py mark-stale --project-id 1
    python backfill_semantic_index.py prune --project-id 1
    python backfill_semantic_index.py upgrade --project-id 1 --photo-ids 12,13,14 --dry-run
    python backfill_semantic_index.py upgrade --project-id 1 --photo-ids-file ids.txt --limit 100 --yes

Stages:
  A  backfill  — documents + vectors for photos that already have an analysis
                 (no vision model call, resumable, safe to repeat).
  B  (no command) — new photos use the V3 prompt once the project's
                 understanding switch is on (PUT .../semantic-index/understanding-settings).
  C  upgrade   — queue re-analysis jobs for the photos you list explicitly.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import List, Optional

# Allow running from apps/api dir
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.database import SessionLocal  # noqa: E402
from app.services.semantic_index_service import SemanticIndexService  # noqa: E402
from app.services.semantic_index_tools import (  # noqa: E402
    BACKFILL_SCOPES,
    DEFAULT_BATCH_SIZE,
    DEFAULT_UPGRADE_LIMIT,
    UnderstandingUpgradeRefusedError,
    enqueue_understanding_upgrade,
    mark_stale_analyses,
    prune_orphan_documents,
    run_backfill,
)
from app.models.project import Project  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("semantic_index_tool")


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))


def _project_ids(db, project_id: Optional[int], all_projects: bool) -> List[int]:
    if project_id is not None:
        return [int(project_id)]
    if not all_projects:
        raise SystemExit("error: pass --project-id N or --all-projects")
    return [
        int(value)
        for (value,) in db.query(Project.id).filter(Project.deleted_at.is_(None)).order_by(Project.id).all()
    ]


def _parse_photo_ids(values: Optional[List[str]], path: Optional[str]) -> List[int]:
    tokens: List[str] = []
    for chunk in values or []:
        tokens.extend(part for part in chunk.replace("，", ",").split(",") if part.strip())
    if path:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                tokens.extend(part for part in line.replace("，", ",").split(",") if part.strip())
    try:
        return [int(token.strip()) for token in tokens]
    except ValueError as exc:
        raise SystemExit(f"error: photo ids must be integers ({exc})") from exc


def cmd_status(db, args: argparse.Namespace) -> int:
    for project_id in _project_ids(db, args.project_id, args.all_projects):
        _emit({"command": "status", **SemanticIndexService(db).get_status(project_id)})
    return 0


def cmd_backfill(db, args: argparse.Namespace) -> int:
    exit_code = 0
    for project_id in _project_ids(db, args.project_id, args.all_projects):
        report = run_backfill(
            db,
            project_id=project_id,
            scope=args.scope,
            batch_size=args.batch_size,
            max_photos=args.max_photos,
            after_photo_id=args.after_photo_id,
            dry_run=args.dry_run,
            commit=db.commit,
            sleep_seconds=args.sleep_seconds,
        )
        _emit({"command": "backfill", **report.summary()})
        if report.stopped_on_error:
            logger.error(
                "project_id=%s: embedding service unavailable; nothing was marked ready. "
                "Resume with `--scope failed --after-photo-id %s` (retry the stopped batch), "
                "then `--scope missing --after-photo-id %s` (continue the rest).",
                project_id,
                report.after_photo_id,
                report.next_after_photo_id,
            )
            exit_code = 2
            break
        if not report.complete:
            _emit(
                {
                    "command": "resume-hint",
                    "project_id": project_id,
                    "next_args": f"--after-photo-id {report.next_after_photo_id}",
                }
            )
    return exit_code


def cmd_mark_stale(db, args: argparse.Namespace) -> int:
    for project_id in _project_ids(db, args.project_id, args.all_projects):
        flagged = mark_stale_analyses(db, project_id=project_id, limit=args.limit)
        db.commit()
        _emit({"command": "mark-stale", "project_id": project_id, "flagged": flagged})
    return 0


def cmd_prune(db, args: argparse.Namespace) -> int:
    for project_id in _project_ids(db, args.project_id, args.all_projects):
        removed = prune_orphan_documents(db, project_id=project_id, limit=args.limit)
        db.commit()
        _emit({"command": "prune", "project_id": project_id, "removed_documents": removed})
    return 0


def cmd_upgrade(db, args: argparse.Namespace) -> int:
    if args.project_id is None:
        raise SystemExit("error: upgrade needs an explicit --project-id")
    photo_ids = _parse_photo_ids(args.photo_ids, args.photo_ids_file)
    try:
        report = enqueue_understanding_upgrade(
            db,
            project_id=int(args.project_id),
            photo_ids=photo_ids,
            limit=args.limit,
            dry_run=not args.yes,
        )
    except UnderstandingUpgradeRefusedError as exc:
        raise SystemExit(f"error: {exc}") from exc
    if args.yes:
        db.commit()
    _emit({"command": "upgrade", **report.summary()})
    if not args.yes and report.candidates:
        _emit({"command": "upgrade-hint", "next_args": "add --yes to queue the listed candidate photos"})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def _scope(parser_: argparse.ArgumentParser) -> None:
        parser_.add_argument("--project-id", type=int, default=None)
        parser_.add_argument("--all-projects", action="store_true", help="iterate every active project")

    status = sub.add_parser("status", help="index coverage (read-only)")
    _scope(status)
    status.set_defaults(func=cmd_status)

    backfill = sub.add_parser("backfill", help="Stage A: build documents + vectors from existing analyses")
    _scope(backfill)
    backfill.add_argument("--scope", choices=BACKFILL_SCOPES, default="missing")
    backfill.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    backfill.add_argument("--max-photos", type=int, default=None)
    backfill.add_argument("--after-photo-id", type=int, default=0, help="resume cursor of a previous run")
    backfill.add_argument("--sleep-seconds", type=float, default=0.0)
    backfill.add_argument("--dry-run", action="store_true")
    backfill.set_defaults(func=cmd_backfill)

    stale = sub.add_parser("mark-stale", help="flag analyses whose source file changed")
    _scope(stale)
    stale.add_argument("--limit", type=int, default=500)
    stale.set_defaults(func=cmd_mark_stale)

    prune = sub.add_parser("prune", help="drop documents whose analysis no longer exists")
    _scope(prune)
    prune.add_argument("--limit", type=int, default=1000)
    prune.set_defaults(func=cmd_prune)

    upgrade = sub.add_parser("upgrade", help="Stage C: queue re-analysis for explicitly listed photos")
    upgrade.add_argument("--project-id", type=int, required=True)
    upgrade.add_argument("--photo-ids", action="append", default=None, help="comma separated ids (repeatable)")
    upgrade.add_argument("--photo-ids-file", default=None, help="text file with ids (comma/line separated)")
    upgrade.add_argument("--limit", type=int, default=DEFAULT_UPGRADE_LIMIT)
    upgrade.add_argument("--yes", action="store_true", help="actually queue jobs (default is a dry run)")
    upgrade.set_defaults(func=cmd_upgrade)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    with SessionLocal() as db:
        try:
            return int(args.func(db, args))
        except KeyboardInterrupt:
            _emit({"command": "interrupted", "note": "the last committed batch is kept; resume with the printed cursor"})
            return 130


if __name__ == "__main__":
    sys.exit(main())
