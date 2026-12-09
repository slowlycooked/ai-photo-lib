"""Search Engine V3 benchmark CLI.

Two modes, both executed outside the test suite because they need a real
model (the tests cover the code paths with fakes):

``planner``  plans every query and compares the plan with its expectation.
``full``     runs the whole V3 engine per query against a real project, on a
             read-only database session, and optionally measures the V2
             pipeline on the same queries as a baseline.

The planner endpoint is never hard-coded: ``planner`` takes it from arguments
or SEARCH_V3_PLANNER_ENDPOINT / SEARCH_V3_PLANNER_MODEL; ``full`` uses the
project's configured planner route unless overridden.

    python run_search_v3_benchmark.py --mode planner \\
        --endpoint-url http://127.0.0.1:PORT/v1 --model NAME --out report.json

    python run_search_v3_benchmark.py --mode full --env-file /path/to/.env \\
        --project-id 4 --baseline-v2 --out full.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def _preload_env(argv: List[str]) -> None:
    """Load ``--env-file`` before the application settings are instantiated."""
    for index, token in enumerate(argv):
        value = None
        if token == "--env-file" and index + 1 < len(argv):
            value = argv[index + 1]
        elif token.startswith("--env-file="):
            value = token.split("=", 1)[1]
        if value:
            from dotenv import load_dotenv

            load_dotenv(value, override=False)
            return


_preload_env(sys.argv[1:])

API_ROOT = Path(__file__).resolve().parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.services.search.v3.benchmark import (  # noqa: E402
    FullRunConfig,
    build_report,
    evaluate_planner,
    load_query_set,
    render_full_markdown,
    render_markdown_report,
    run_full_benchmark,
    summarize_by_group,
    summarize_planner_runs,
)
from app.services.search.v3.planner import (  # noqa: E402
    DEFAULT_MAX_TOKENS,
    V3QueryPlanner,
)
from app.services.search.v3.settings import settings_from_mapping  # noqa: E402

SUPPORTED_MODES = ("planner", "full")
NOT_RUN = "NOT RUN"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Search Engine V3 benchmark")
    parser.add_argument("--mode", default="planner", choices=SUPPORTED_MODES)
    parser.add_argument("--queries", default=None, help="query set JSON (default: bundled fixture)")
    parser.add_argument("--split", default="all", choices=("all", "dev", "holdout"))
    parser.add_argument("--endpoint-url", default=os.environ.get("SEARCH_V3_PLANNER_ENDPOINT", ""))
    parser.add_argument("--model", default=os.environ.get("SEARCH_V3_PLANNER_MODEL", ""))
    parser.add_argument("--api-key", default=os.environ.get("SEARCH_V3_PLANNER_API_KEY", ""))
    parser.add_argument("--preset", default="full", choices=("full", "compact"))
    parser.add_argument("--timeout", type=float, default=20.0, help="total planner budget per query")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    parser.add_argument(
        "--send-schema",
        action="store_true",
        help="send the strict JSON Schema to the server (off by default: the local "
             "llama.cpp grammar conversion is unreliable for this contract)",
    )
    parser.add_argument("--project-id", type=int, default=None)
    parser.add_argument("--out", default=None, help="write the full JSON report here")
    # full mode
    parser.add_argument("--env-file", default=None, help=".env with the application settings (loaded before anything else)")
    parser.add_argument(
        "--baseline-v2",
        action="store_true",
        help="also run the V2 pipeline on every query, in the same process and on the same database",
    )
    parser.add_argument("--v3-settings", default=None, help="JSON object with search_v3 overrides")
    parser.add_argument("--no-legacy-fallback", action="store_true", help="do not read the older composite vectors")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    query_set = load_query_set(args.queries)
    if args.split != "all":
        query_set.queries = [query for query in query_set.queries if query.split == args.split]
    if not query_set.queries:
        print(f"{NOT_RUN}: the selected split has no queries")
        return 2
    if args.mode == "full":
        return run_full(args, query_set)
    return run_planner(args, query_set)


# ── planner mode ────────────────────────────────────────────────────────────


def run_planner(args: argparse.Namespace, query_set: Any) -> int:
    if not args.endpoint_url or not args.model:
        print(
            f"{NOT_RUN}: a real planner run needs --endpoint-url and --model "
            "(or SEARCH_V3_PLANNER_ENDPOINT / SEARCH_V3_PLANNER_MODEL)"
        )
        return 2

    settings: Dict[str, Any] = {
        "enabled": True,
        "endpoint_url": args.endpoint_url,
        "api_key": args.api_key,
        "model_name": args.model,
        "timeout_seconds": args.timeout,
        "route_source": "benchmark_cli",
    }
    planner = V3QueryPlanner(
        preset=args.preset,
        max_tokens=args.max_tokens,
        send_json_schema=args.send_schema,
    )
    records = evaluate_planner(
        planner, query_set, settings=settings, project_id=args.project_id
    )
    summaries = summarize_by_group(records)
    report = build_report(
        {"V3 Actual": summaries["all"]},
        meta={
            "mode": args.mode,
            "model": args.model,
            "preset": args.preset,
            "send_json_schema": bool(args.send_schema),
            "queries": len(records),
            "split": args.split,
            "reference_now": query_set.now,
            "timezone": query_set.timezone,
            "note": "real-model planner run; V2 baseline is NOT RUN in this mode",
        },
    )
    print(render_markdown_report(report))
    for name, summary in summaries.items():
        if name != "all":
            print(f"\n[{name}] queries={summary['queries']} condition_recall={summary['condition_recall']} "
                  f"logic_accuracy={summary['logic_accuracy']} degraded={summary['degraded_plans']}")
    if args.out:
        payload = {
            "summary": summaries,
            "report": report,
            "per_query": [
                {
                    "query_id": record.query.query_id,
                    "split": record.query.split,
                    "capability": record.query.capability,
                    "degraded": record.outcome.degraded,
                    "reason": record.outcome.reason,
                    "latency_ms": record.outcome.diagnostics.latency_ms,
                    "prompt_tokens": record.outcome.diagnostics.prompt_tokens,
                    "completion_tokens": record.outcome.diagnostics.completion_tokens,
                    "invocation_count": record.outcome.diagnostics.invocation_count,
                    "plan": record.outcome.plan.model_dump(),
                    "comparison": record.comparison.to_dict() if record.comparison else None,
                }
                for record in records
            ],
        }
        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
    return 0


# ── full mode ───────────────────────────────────────────────────────────────


def run_full(args: argparse.Namespace, query_set: Any) -> int:
    if args.project_id is None:
        print(f"{NOT_RUN}: --mode full needs --project-id")
        return 2

    from sqlalchemy import text

    from app.database import SessionLocal
    from app.photo_understanding.retrieval import embed_texts
    from app.services.project_embedding_settings_service import resolve_embedding_settings_strict
    from app.services.project_query_planner_settings_service import resolve_query_planner_settings
    from app.services.search.app_service import search_photos  # V2 baseline; never imported by the v3 package

    project_id = int(args.project_id)
    db = SessionLocal()
    # The whole run is read-only: nothing the engine does may change the library.
    db.execute(text("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"))
    db.execute(text("SET statement_timeout = '30000ms'"))
    db.execute(text("SET lock_timeout = '5000ms'"))
    db.commit()

    planner_settings = dict(resolve_query_planner_settings(db, project_id, search_quality_settings=None))
    if args.endpoint_url and args.model:
        planner_settings.update(
            {"endpoint_url": args.endpoint_url, "model_name": args.model, "api_key": args.api_key, "timeout_seconds": args.timeout}
        )
    if not planner_settings.get("enabled") or not planner_settings.get("endpoint_url") or not planner_settings.get("model_name"):
        print(
            f"{NOT_RUN}: project {project_id} has no usable planner route "
            "(enable it in the project settings or pass --endpoint-url and --model)"
        )
        return 2

    try:
        embed_cfg = resolve_embedding_settings_strict(db, project_id)
    except Exception:  # noqa: BLE001 - reported as a condition of the run, not hidden
        embed_cfg = None
        print("note: embedding is not configured for the project; semantic conditions will be unknown")

    try:
        v3_settings, notes = settings_from_mapping(json.loads(args.v3_settings) if args.v3_settings else {})
    except json.JSONDecodeError as exc:
        print(f"{NOT_RUN}: --v3-settings is not valid JSON: {exc}")
        return 2
    for note in notes:
        print(f"settings: {note}")

    baseline = None
    if args.baseline_v2:
        def baseline(query: str) -> Dict[str, Any]:
            started = time.monotonic()
            total, items, _debug = search_photos(
                db, query, page=1, page_size=10, project_id=project_id, mode="auto", debug=False
            )
            return {
                "total": int(total),
                "top_ids": [int(item["photo_id"]) for item in items],
                "latency_ms": int(round((time.monotonic() - started) * 1000)),
            }

    config = FullRunConfig(
        project_id=project_id,
        planner_settings=planner_settings,
        v3_settings=v3_settings,
        embed_cfg=embed_cfg,
        session=db,
        embed_fn=embed_texts,
        baseline=baseline,
        preset=args.preset,
        legacy_fallback=not args.no_legacy_fallback,
        after_query=db.commit,  # ends the read-only transaction and releases its snapshot
    )
    report = run_full_benchmark(config, query_set, split="all", log=print)
    print()
    print(render_full_markdown(report))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\nreport written to {args.out}")
    db.close()
    return 0 if report["summary"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
