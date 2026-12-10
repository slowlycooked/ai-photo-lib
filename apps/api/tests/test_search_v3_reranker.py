"""Optional reranker: a text model may only refine relations that are still unknown."""
from __future__ import annotations

import dataclasses
import json
from typing import List

import pytest

import test_search_v3_engine as eng
import test_search_v3_execution as base
from app.photo_understanding.evidence import CONTRADICTED, MATCHED, UNKNOWN
from app.services.search.v3 import planner as pl
from app.services.search.v3.evidence import GROUP_MATCHED, GROUP_PARTIAL, PartialMatchPolicy, evaluate_candidates
from app.services.search.v3.engine import V3SearchEngine
from app.services.search.v3.plan_validator import parse_query_plan
from app.services.search.v3.reranking import LLMTextVerifier, VisionVerifier
import test_search_v3_execution  # noqa: F401 - shared ``world`` fixture

world = base.world

PLANNER_SETTINGS = {"endpoint_url": "http://127.0.0.1:9/v1", "api_key": "", "model_name": "planner-test"}


class FakeTransport:
    def __init__(self, plan: dict) -> None:
        self.plan = plan

    def __call__(self, **kwargs):
        return pl.PlannerTransportResult(
            text=json.dumps(self.plan, ensure_ascii=False), latency_ms=4, prompt_tokens=80, completion_tokens=30, finish_reason="stop"
        )


class VerdictTransport:
    """Returns queued verdict payloads and records every prompt it was given."""

    def __init__(self, *payloads) -> None:
        self.payloads = list(payloads)
        self.prompts: List[str] = []

    def __call__(self, **kwargs):
        self.prompts.append(str(kwargs["user_prompt"]))
        item = self.payloads.pop(0)
        if isinstance(item, Exception):
            raise item
        return pl.PlannerTransportResult(text=json.dumps(item, ensure_ascii=False), latency_ms=3, finish_reason="stop")


RELATION_PLAN = {
    "version": "3.0",
    "original_query": "q",
    "conditions": [base.ME, base.FRIEND, base.ACTIVITY, base.RELATION],
    "expression": {"op": "AND", "children": [{"ref": "me"}, {"ref": "friend"}, {"ref": "activity"}, {"ref": "relation"}]},
}
SUPPORTED = {"verdicts": [{"condition_id": "relation", "status": "supported", "confidence": 0.9, "evidence_description": "caption: 两个人在海边放风筝"}]}


def _evaluations(world, plan):
    from app.services.search.v3.grounding import GroundingService
    from app.services.search.v3.execution import V3Executor
    from app.services.search.v3.settings import V3SearchSettings

    parsed = parse_query_plan(plan).plan
    grounded = GroundingService(world["db"], project_id=1, self_person_resolver=lambda project_id: 15).ground(parsed, now=base.NOW)
    execution = V3Executor(
        world["db"], project_id=1, plan=parsed, grounded=grounded, settings=V3SearchSettings(),
        service_factory=base._service_factory(world),
    ).run()
    return parsed, grounded, evaluate_candidates(parsed, execution.evidence_by_photo)

def _refine(world, plan, transport, **options):
    parsed, grounded, evaluations = _evaluations(world, plan)
    verifier = LLMTextVerifier(transport=transport, planner_settings=PLANNER_SETTINGS, **options)
    texts = {item.photo_id: "caption: 两个人在海边放风筝" for item in evaluations}
    return verifier.refine(plan=parsed, grounded=grounded, evaluations=evaluations, policy=PartialMatchPolicy(), texts_by_photo=texts)


def test_supported_relation_becomes_uncertain_but_never_a_complete_match_by_default(world) -> None:
    outcome = _refine(world, RELATION_PLAN, VerdictTransport(*[SUPPORTED] * 10))
    relation = next(item for item in outcome.evaluations if item.photo_id == 201).evidence["relation"]
    assert relation.status == "uncertain" and relation.score == 0.5
    assert relation.sources[-1].type == "llm_text_verifier" and relation.sources[-1].detail["confidence"] == 0.9
    assert "not visually verified" in relation.reason
    assert outcome.info["upgraded"] >= 1 and outcome.info["errors"] == 0
    assert all(item.group != GROUP_MATCHED for item in outcome.evaluations)  # still not a complete match


def test_a_confident_verdict_can_be_allowed_to_match_but_only_when_enabled(world) -> None:
    outcome = _refine(world, RELATION_PLAN, VerdictTransport(*[SUPPORTED] * 10), allow_relation_match=True)
    first = next(item for item in outcome.evaluations if item.photo_id == 201)
    assert first.evidence["relation"].status == MATCHED
    assert first.group == GROUP_MATCHED  # time is not part of this plan


def test_insufficient_verdicts_and_failures_leave_the_relation_unknown(world) -> None:
    insufficient = {"verdicts": [{"condition_id": "relation", "status": "insufficient", "confidence": 0.2, "evidence_description": "text says nothing"}]}
    outcome = _refine(world, RELATION_PLAN, VerdictTransport(insufficient, pl.PlannerTransportError("down"), *[insufficient] * 10))
    first = next(item for item in outcome.evaluations if item.photo_id == 201)
    assert first.evidence["relation"].status == UNKNOWN
    assert "text verifier: insufficient" in first.evidence["relation"].reason
    assert outcome.info["errors"] == 1 and outcome.info["upgraded"] == 0


def test_the_verifier_never_touches_evidence_that_is_not_unknown(world) -> None:
    import dataclasses

    parsed, grounded, evaluations = _evaluations(world, RELATION_PLAN)
    target = next(item for item in evaluations if item.photo_id == 201)
    settled = dict(target.evidence)
    settled["relation"] = dataclasses.replace(settled["relation"], status=CONTRADICTED, score=0.0, reason="human confirmed otherwise")
    settled["me"] = dataclasses.replace(settled["me"], status=MATCHED, score=1.0)
    replaced = [dataclasses.replace(target, evidence=settled)]
    verifier = LLMTextVerifier(transport=VerdictTransport(SUPPORTED), planner_settings=PLANNER_SETTINGS)
    outcome = verifier.refine(plan=parsed, grounded=grounded, evaluations=replaced, policy=PartialMatchPolicy(), texts_by_photo={201: "caption"})
    after = outcome.evaluations[0].evidence
    assert after["relation"].status == CONTRADICTED and after["me"].status == MATCHED
    assert outcome.info["calls"] == 0


def test_the_prompt_states_the_relations_and_never_asks_for_identities(world) -> None:
    transport = VerdictTransport(SUPPORTED)
    _refine(world, RELATION_PLAN, transport)
    prompt = transport.prompts[0]
    assert "Relations to verify:" in prompt and "relation:" in prompt
    assert "self (person)" in prompt and "放风筝" in prompt
    assert "Stored text about the photo:" in prompt


def test_photos_without_stored_text_are_not_sent(world) -> None:
    parsed, grounded, evaluations = _evaluations(world, RELATION_PLAN)
    verifier = LLMTextVerifier(transport=VerdictTransport(), planner_settings=PLANNER_SETTINGS)
    outcome = verifier.refine(plan=parsed, grounded=grounded, evaluations=evaluations, policy=PartialMatchPolicy(), texts_by_photo={})
    assert outcome.info == {"mode": "llm_text_verifier", "prompt_version": "v3_rerank_text_v1", "model": "planner-test", "candidates": 0, "calls": 0, "upgraded": 0, "errors": 0, "latency_ms": 0}


def test_vision_verification_is_declared_but_not_faked(world) -> None:
    outcome = VisionVerifier().refine(plan=None, grounded=None, evaluations=[], policy=PartialMatchPolicy(), texts_by_photo={})
    assert outcome.info == {"mode": "vision_verifier", "status": "not_implemented", "candidates": 0, "upgraded": 0}


def test_engine_only_sends_the_best_candidates_and_reports_the_calls(world) -> None:
    plan = {
        "version": "3.0",
        "original_query": "q",
        "conditions": [base.ME, base.FRIEND, base.ACTIVITY, base.RELATION],
        "expression": {"op": "AND", "children": [{"ref": "me"}, {"ref": "friend"}, {"ref": "activity"}, {"ref": "relation"}]},
    }
    import dataclasses

    settings = base.V3SearchSettings()
    transport = VerdictTransport(*[SUPPORTED] * 10)
    engine = V3SearchEngine(
        world["db"], project_id=1, settings=dataclasses.replace(settings, reranker_mode="llm_text_verifier", reranker_top_k=2),
        planner=pl.V3QueryPlanner(transport=FakeTransport(plan)), planner_settings=PLANNER_SETTINGS, embed_cfg=base.CFG,
        now=base.NOW, self_person_resolver=lambda project_id: 15, embed_fn=world["embedder"], legacy_fallback=False,
        reranker=LLMTextVerifier(transport=transport, planner_settings=PLANNER_SETTINGS),
    )
    outcome = engine.search("q")
    assert outcome.reranking["mode"] == "llm_text_verifier"
    assert outcome.reranking["calls"] == outcome.reranking["candidates"] == 2
    assert outcome.matched_ids == []  # uncertain relations do not make a complete match
    assert 201 in outcome.partial_ids


class TimedVerdictTransport:
    """Answers a supported verdict after ``seconds`` and records what each call was allowed."""

    def __init__(self, clock: eng.ManualClock, seconds: float = 1.0) -> None:
        self._clock = clock
        self._seconds = seconds
        self.calls: List[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(dict(kwargs))
        self._clock.advance(self._seconds)
        return pl.PlannerTransportResult(
            text=json.dumps(SUPPORTED, ensure_ascii=False), latency_ms=int(self._seconds * 1000), finish_reason="stop"
        )


def _verifier(clock, transport, **options):
    return LLMTextVerifier(transport=transport, planner_settings=PLANNER_SETTINGS, clock=clock, **options)


def test_the_verifier_stops_at_the_deadline_and_caps_every_call_to_the_time_left(world) -> None:
    parsed, grounded, evaluations = _evaluations(world, RELATION_PLAN)
    clock = eng.ManualClock()
    transport = TimedVerdictTransport(clock)
    texts = {item.photo_id: "caption: 两个人在海边放风筝" for item in evaluations}
    outcome = _verifier(clock, transport, timeout_seconds=8).refine(
        plan=parsed, grounded=grounded, evaluations=evaluations, policy=PartialMatchPolicy(), texts_by_photo=texts,
        deadline=clock.now + 2.5,
    )
    assert outcome.info["candidates"] >= 4
    assert [call["timeout_seconds"] for call in transport.calls] == pytest.approx([2.5, 1.5, 0.5])
    assert len(transport.calls) == 3  # a call costs one second: a fourth would end after the deadline
    assert outcome.info["stopped"] == "deadline" and outcome.info["upgraded"] == 3
    assert len(outcome.evaluations) == len(evaluations)  # the unverified photos are handed back as they were


def test_no_model_call_is_started_once_the_deadline_has_passed(world) -> None:
    parsed, grounded, evaluations = _evaluations(world, RELATION_PLAN)
    clock = eng.ManualClock()
    transport = TimedVerdictTransport(clock)
    texts = {item.photo_id: "caption: 两个人在海边放风筝" for item in evaluations}
    outcome = _verifier(clock, transport).refine(
        plan=parsed, grounded=grounded, evaluations=evaluations, policy=PartialMatchPolicy(), texts_by_photo=texts,
        deadline=clock.now,
    )
    assert transport.calls == [] and outcome.info["stopped"] == "deadline"
    assert outcome.info["upgraded"] == 0 and outcome.evaluations == evaluations


@pytest.mark.parametrize("planner_seconds, expected_calls", [(0.1, 2), (16.0, 0)])
def test_the_engine_only_reranks_with_time_left_in_the_budget(world, planner_seconds, expected_calls) -> None:
    clock = eng.ManualClock()
    transport = TimedVerdictTransport(clock)
    engine = V3SearchEngine(
        world["db"], project_id=1,
        settings=dataclasses.replace(base.V3SearchSettings(), reranker_mode="llm_text_verifier", reranker_top_k=2),
        planner=pl.V3QueryPlanner(transport=eng.TimedTransport(clock, RELATION_PLAN, seconds=planner_seconds)),
        planner_settings=PLANNER_SETTINGS, embed_cfg=base.CFG, now=base.NOW, self_person_resolver=lambda project_id: 15,
        embed_fn=world["embedder"], legacy_fallback=False, clock=clock, reranker=_verifier(clock, transport),
    )
    outcome = engine.search("q")
    assert outcome.reranking["candidates"] == 2
    assert outcome.reranking["calls"] == len(transport.calls) == expected_calls
    # A planner that used up the budget leaves the guaranteed window to retrieval, not to reranking.
    assert outcome.reranking.get("stopped") == ("deadline" if expected_calls == 0 else None)
