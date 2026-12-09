"""Full-mode benchmark runner with a fake planner transport and a toy embedder."""
from __future__ import annotations

import json
from typing import List

import test_search_v3_execution as base
from app.services.search.v3 import planner as pl
from app.services.search.v3.benchmark import (
    FullRunConfig,
    load_query_set,
    render_full_markdown,
    run_engine_benchmark,
    run_full_benchmark,
    summarize_engine_runs,
)
from app.services.search.v3.benchmark.engine_runner import EngineQueryRun, TimedEmbed
from app.services.search.v3.settings import V3SearchSettings
import test_search_v3_execution  # noqa: F401 - shared ``world`` fixture

world = base.world

PLAN = {
    "version": "3.0",
    "original_query": "q",
    "conditions": [base.SCENE, base.ACTIVITY],
    "expression": {"op": "AND", "children": [{"ref": "scene"}, {"ref": "activity"}]},
}
PLANNER_SETTINGS = {"enabled": True, "endpoint_url": "http://127.0.0.1:9/v1", "api_key": "", "model_name": "planner-test", "timeout_seconds": 10}


class FakeTransport:
    def __init__(self) -> None:
        self.calls: List[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return pl.PlannerTransportResult(
            text=json.dumps(PLAN, ensure_ascii=False), latency_ms=3, prompt_tokens=80, completion_tokens=30, finish_reason="stop"
        )


def test_full_run_uses_a_fresh_planner_per_query_and_reports_every_stage(world) -> None:
    transport = FakeTransport()
    query_set = load_query_set()
    query_set.queries = query_set.queries[:3]
    baseline_calls: List[str] = []

    def baseline(query: str):
        baseline_calls.append(query)
        return {"total": 3, "top_ids": [201, 203, 204], "latency_ms": 7}

    report = run_full_benchmark(
        FullRunConfig(
            project_id=1,
            planner_settings=PLANNER_SETTINGS,
            v3_settings=V3SearchSettings(),
            embed_cfg=base.CFG,
            session=world["db"],
            embed_fn=world["embedder"],
            baseline=baseline,
            legacy_fallback=False,
            planner_transport=transport,
        ),
        query_set,
    )
    summary = report["summary"]
    assert summary["queries"] == summary["ok"] == 3 and summary["errors"] == 0
    assert len(transport.calls) == 3  # no plan is reused between queries
    assert summary["planner_calls_total"] == 3 and summary["single_invocation_rate"] == 1.0
    assert summary["complete_match_queries"] == 3
    assert summary["exact_count_share"] == 0.0  # this plan has no pushable fact: retrieval is bounded by top-k
    assert set(summary["latency_ms"]) >= {"planner", "embedding", "evaluation", "total"}
    # the toy embedder is sub-millisecond; what matters is that the stage is measured per query
    assert all("embedding" in run["latencies_ms"] for run in report["per_query"])
    assert summary["non_model_ms"]["p50"] is not None
    assert baseline_calls == [query.query for query in query_set.queries]
    assert summary["baseline"]["overlap_at_10_mean"] == 1.0
    assert "Precision@10" in summary["not_run"][0]
    assert set(report["by_split"]) <= {"dev", "holdout"}

    markdown = render_full_markdown(report)
    assert "Precision@10 | NOT RUN | NOT RUN | NOT RUN" in markdown
    assert "Queries | 3 | 3 | Measured" in markdown
    assert "NOT RUN" not in markdown.split("Cold search latency P50")[1].split("\n")[0]


def test_a_failing_query_is_reported_and_does_not_stop_the_run(world) -> None:
    from types import SimpleNamespace

    from app.services.search.v3.benchmark import build_engine_factory

    query_set = load_query_set()
    query_set.queries = query_set.queries[:3]
    holder = {}
    factory = build_engine_factory(
        FullRunConfig(
            project_id=1, planner_settings=PLANNER_SETTINGS, v3_settings=V3SearchSettings(), embed_cfg=base.CFG,
            session=world["db"], embed_fn=world["embedder"], legacy_fallback=False, planner_transport=FakeTransport(),
        ),
        holder,
    )
    state = {"calls": 0}

    def flaky():
        inner = factory()

        def search(query):
            state["calls"] += 1
            if state["calls"] == 2:
                raise RuntimeError("boom")
            return inner.search(query)

        return SimpleNamespace(search=search)

    runs = run_engine_benchmark(flaky, query_set)
    assert [run.ok for run in runs] == [True, False, True]
    assert "RuntimeError: boom" in runs[1].error
    summary = summarize_engine_runs(runs)
    assert summary["ok"] == 2 and summary["errors"] == 1 and summary["planner_calls_total"] == 2


def test_timed_embed_adds_up_model_time():
    clock = {"now": 0.0}

    def advance():
        clock["now"] += 0.25
        return clock["now"]

    def inner(texts, **kwargs):
        advance()
        return [[0.0] for _ in texts]

    timed = TimedEmbed(inner, clock=lambda: clock["now"])
    timed(["a", "b"])
    timed(["c"])
    assert timed.elapsed_ms == 500  # two calls, a quarter of a second each


def test_engine_query_run_keeps_only_the_top_of_each_group_in_its_dict():
    run = EngineQueryRun("Q01", "dev", "time", "q", matched_ids=list(range(50)), partial_ids=[99])
    data = run.to_dict()
    assert len(data["matched_top_ids"]) == 20 and data["partial_top_ids"] == [99]
    assert (data["matched_count"], data["partial_count"]) == (50, 1)  # the real sizes survive without the lists
    assert "matched_ids" not in data
