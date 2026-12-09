"""Search Engine V3 benchmark CLI.

Planner-only mode is implemented. A real run needs network access to the
planner endpoint and is executed outside the test suite; the tests cover the
code path with a fake planner. The endpoint is never hard-coded: pass it as
arguments or through SEARCH_V3_PLANNER_ENDPOINT / SEARCH_V3_PLANNER_MODEL /
SEARCH_V3_PLANNER_API_KEY.

    python run_search_v3_benchmark.py --mode planner \\
        --endpoint-url http://127.0.0.1:PORT/v1 --model NAME --preset compact --out report.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

API_ROOT = Path(__file__).resolve().parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.services.search.v3.benchmark import (  # noqa: E402
    build_report,
    evaluate_planner,
    load_query_set,
    render_markdown_report,
    summarize_by_group,
    summarize_planner_runs,
)
from app.services.search.v3.planner import (  # noqa: E402
    DEFAULT_MAX_TOKENS,
    V3QueryPlanner,
)

SUPPORTED_MODES = ("planner",)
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
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    query_set = load_query_set(args.queries)
    if args.split != "all":
        query_set.queries = [query for query in query_set.queries if query.split == args.split]
    if not query_set.queries:
        print(f"{NOT_RUN}: the selected split has no queries")
        return 2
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
            "send_schema": bool(args.send_schema),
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


if __name__ == "__main__":
    raise SystemExit(main())
