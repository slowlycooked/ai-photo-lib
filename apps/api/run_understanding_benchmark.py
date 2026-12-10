#!/usr/bin/env python3
"""Photo Understanding V3 benchmark runner (Phase 10).

Usage (from apps/api, with the virtualenv active):

    python run_understanding_benchmark.py predict --dataset bench.json --project-id 1 --out predictions.json
    python run_understanding_benchmark.py evaluate --dataset bench.json --predictions predictions.json --out report.json
    python run_understanding_benchmark.py consistency --project-id 1
    python run_understanding_benchmark.py index-cost --project-id 1

``evaluate`` only reports what its inputs allow. Without predictions the
vision-model metrics are ``NOT RUN``; without detailed ``payload`` labels the
D/E index groups are ``NOT RUN``. No number here is estimated. ``predict``
never writes to ``photo_ai_analysis``: its output goes to the report file only.

Dataset format (JSON):

    {
      "photos": [
        {"photo_id": 101, "image_path": "/abs/path.jpg", "people_count": 2,
         "scenes": ["海边"], "objects": ["人物", "风筝"], "activities": ["放风筝"],
         "attributes": [{"subject": "人物", "value": "红色"}],
         "relations": [{"subject": "人物", "predicate": "操控", "object": "风筝"}],
         "payload": { ...optional gold PhotoUnderstanding V3 payload... }}
      ],
      "queries": [
        {"query_id": "q1", "text": "2019年我和苗苗在海边放风筝",
         "conditions": [ ...QueryPlan V3 conditions... ],
         "relevant_photo_ids": [101], "grades": {"101": 2}}
      ]
    }
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.database import SessionLocal  # noqa: E402
from app.photo_understanding.benchmark import (  # noqa: E402
    AblationQuery,
    TARGETS,
    evaluate_understanding,
    run_index_ablation,
)
from app.photo_understanding.grounding import PersonObject  # noqa: E402
from app.services.semantic_index_tools import (  # noqa: E402
    consistency_all_zero,
    index_consistency_report,
    index_size_report,
)

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("understanding_benchmark")


def load_dataset(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("photos"), list):
        raise SystemExit(f"error: {path} must contain a 'photos' list")
    return data


def _dump(path: Optional[str], payload: Dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    if path:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)


def cmd_predict(args: argparse.Namespace) -> int:
    """Run the configured vision model over the dataset and store raw outcomes.

    Nothing is written to ``photo_ai_analysis``: predictions go to the report
    file only, so a benchmark run never changes what search serves.
    """
    from app.models.photo import Photo
    from app.photo_understanding.pipeline import resolve_understanding_mode, understand_photo
    from app.photo_understanding.prompts import (
        UNDERSTANDING_MIN_MAX_TOKENS,
        build_understanding_system_prompt,
        build_understanding_user_prompt,
    )
    from app.services.project_ai_service import resolve_project_ai_runtime_settings
    from app.services.vlm_client import VLMRequestError, analyze_image

    dataset = load_dataset(args.dataset)
    photos = dataset["photos"][: args.limit] if args.limit else dataset["photos"]
    result: Dict[str, Any] = {
        "project_id": int(args.project_id),
        "variant": None,
        "prompt_version": None,
        "predictions": {},
        "rejected": {},
        "latency_ms": {},
        "output_chars": {},
        "parse_attempts": {},
        "errors": {},
        "status": "RUN",
    }
    with SessionLocal() as db:
        ai_settings = resolve_project_ai_runtime_settings(db, int(args.project_id))
        mode = resolve_understanding_mode(db, int(args.project_id))
        result["variant"] = mode.variant
        system_text = build_understanding_system_prompt(mode.variant)
        user_text = build_understanding_user_prompt()
        max_tokens = max(int(ai_settings["max_tokens"]), UNDERSTANDING_MIN_MAX_TOKENS[mode.variant])
        calls = {"count": 0}

        def counted_analyze(*call_args, **call_kwargs):
            calls["count"] += 1
            return analyze_image(*call_args, **call_kwargs)

        lock = threading.Lock()
        workers = max(1, int(getattr(args, "workers", 1) or 1))

        def process_entry(entry):
            photo_id = int(entry["photo_id"])
            image_path = entry.get("image_path")
            if not image_path:
                with lock:
                    result["errors"][str(photo_id)] = "no image_path"
                return
            call_count = [0]

            def counted_analyze_local(*a, **kw):
                call_count[0] += 1
                return analyze_image(*a, **kw)

            started = time.monotonic()
            try:
                with SessionLocal() as thread_db:
                    photo = thread_db.query(Photo).filter(
                        Photo.project_id == int(args.project_id), Photo.id == photo_id
                    ).first()
                    outcome = understand_photo(
                        analyze_image_fn=counted_analyze_local,
                        image_path=image_path,
                        photo=photo,
                        provider=ai_settings["provider"],
                        endpoint_url=ai_settings["endpoint_url"],
                        model_name=ai_settings["model_name"],
                        system_text=system_text,
                        user_text=user_text,
                        temperature=ai_settings["temperature"],
                        top_p=ai_settings["top_p"],
                        max_tokens=max_tokens,
                        variant=mode.variant,
                    )
                with lock:
                    result["predictions"][str(photo_id)] = outcome.payload.to_storage_payload()
                    result["latency_ms"][str(photo_id)] = outcome.duration_ms
                    result["output_chars"][str(photo_id)] = outcome.output_chars
                    result["parse_attempts"][str(photo_id)] = outcome.parse_attempts
                    result["prompt_version"] = outcome.prompt_version
            except VLMRequestError as exc:
                code = str(exc.code or "vlm_error")
                with lock:
                    if str(code).startswith("understanding_"):
                        result["rejected"][str(photo_id)] = code[len("understanding_"):]
                        result["parse_attempts"][str(photo_id)] = call_count[0]
                        result["latency_ms"][str(photo_id)] = int((time.monotonic() - started) * 1000)
                    else:
                        result["errors"][str(photo_id)] = code
            except FileNotFoundError as exc:
                with lock:
                    result["errors"][str(photo_id)] = f"missing image: {exc}"

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(process_entry, photos))

    if not result["predictions"] and not result["rejected"]:
        result["status"] = "NOT RUN"
    _dump(args.out, result)
    return 0 if result["status"] == "RUN" else 2


def cmd_evaluate(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.dataset)
    predictions: Dict[str, Any] = {}
    if args.predictions and os.path.exists(args.predictions):
        with open(args.predictions, "r", encoding="utf-8") as handle:
            predictions = json.load(handle)
    elif args.predictions:
        raise SystemExit(f"error: predictions file not found: {args.predictions}")

    pred_payloads = {int(key): value for key, value in (predictions.get("predictions") or {}).items()}
    metrics = evaluate_understanding(
        dataset["photos"],
        predictions=pred_payloads or None,
        rejected={int(k): v for k, v in (predictions.get("rejected") or {}).items()},
        latencies_ms={int(k): v for k, v in (predictions.get("latency_ms") or {}).items()},
        output_chars={int(k): v for k, v in (predictions.get("output_chars") or {}).items()},
        parse_attempts={int(k): v for k, v in (predictions.get("parse_attempts") or {}).items()},
    )
    queries = [
        AblationQuery(
            query_id=str(query.get("query_id") or index),
            conditions=list(query.get("conditions") or []),
            relevant_photo_ids=[int(value) for value in query.get("relevant_photo_ids") or []],
            grades={int(k): int(v) for k, v in (query.get("grades") or {}).items()} or None,
        )
        for index, query in enumerate(dataset.get("queries") or [])
    ]
    bindings: Dict[int, Dict[str, List[PersonObject]]] = {}
    for photo_id, mapping in (predictions.get("bindings") or {}).items():
        bindings[int(photo_id)] = {
            condition_id: [
                PersonObject(
                    person_id=int(item["person_id"]),
                    face_detection_id=int(item.get("face_detection_id", 0)),
                    object_id=str(item["object_id"]),
                    binding_status=str(item.get("binding_status", "verified")),
                    assignment_status=str(item.get("assignment_status", "human_confirmed")),
                )
                for item in items
            ]
            for condition_id, items in mapping.items()
        }
    ablation = run_index_ablation(
        dataset["photos"], queries, predictions=pred_payloads or None, bindings=bindings or None, k=args.k
    )
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dataset": os.path.basename(args.dataset),
        "predictions": os.path.basename(args.predictions) if args.predictions else None,
        "targets": TARGETS,
        "understanding": {**metrics.to_dict(), "verdict": metrics.against_targets()},
        "search_ablation": [item.to_dict() for item in ablation],
        "not_covered_here": [
            "A/B (V2 search vs the V3 search engine): owned by the Search V3 benchmark",
            "real embedding similarity: evaluate uses a character-bigram similarity; pass a real embedder via run_index_ablation(similarity=...)",
            "real photo labels and model predictions: run `predict` against the configured vision model first",
        ],
    }
    _dump(args.out, report)
    return 0


def cmd_consistency(args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        report = index_consistency_report(db, project_id=int(args.project_id))
    report["all_zero"] = consistency_all_zero(report)
    _dump(args.out, report)
    return 0 if report["all_zero"] else 2


def cmd_index_cost(args: argparse.Namespace) -> int:
    """Index size and the cost of the last incremental update (read-only)."""
    with SessionLocal() as db:
        size = index_size_report(db, project_id=int(args.project_id))
    _dump(args.out, size)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    predict = sub.add_parser("predict", help="call the configured vision model over the dataset")
    predict.add_argument("--dataset", required=True)
    predict.add_argument("--project-id", type=int, required=True)
    predict.add_argument("--out", default=None)
    predict.add_argument("--limit", type=int, default=None)
    predict.add_argument("--workers", type=int, default=1, help="parallel VLM requests (matches OLLAMA_NUM_PARALLEL)")
    predict.set_defaults(func=cmd_predict)

    evaluate = sub.add_parser("evaluate", help="score predictions and run the C/D/E index ablation")
    evaluate.add_argument("--dataset", required=True)
    evaluate.add_argument("--predictions", default=None)
    evaluate.add_argument("--out", default=None)
    evaluate.add_argument("--k", type=int, default=10)
    evaluate.set_defaults(func=cmd_evaluate)

    consistency = sub.add_parser("consistency", help="index invariants that must stay at zero")
    consistency.add_argument("--project-id", type=int, required=True)
    consistency.add_argument("--out", default=None)
    consistency.set_defaults(func=cmd_consistency)

    cost = sub.add_parser("index-cost", help="measured index size of a project (read-only)")
    cost.add_argument("--project-id", type=int, required=True)
    cost.add_argument("--out", default=None)
    cost.set_defaults(func=cmd_index_cost)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
