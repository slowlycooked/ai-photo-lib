"""Execution engine on in-memory SQLite: real index, real rows, a deterministic embedder."""
from __future__ import annotations

import dataclasses
import zlib
from datetime import datetime
from typing import List

import pytest
from sqlalchemy.orm import Session, sessionmaker

import v3_test_db
from app.models.ai import PhotoAIAnalysis
from app.models.face import FaceDetection, Person, PersonFaceAssignment
from app.photo_understanding.contract import normalize_concept
from app.photo_understanding.evidence import CONTRADICTED, MATCHED, UNKNOWN, EvidenceThresholds
from app.photo_understanding.retrieval import SemanticEvidenceService
from app.services.search.v3.evidence import GROUP_EXCLUDED, GROUP_MATCHED, GROUP_PARTIAL, evaluate_candidates
from app.services.search.v3.execution import V3Executor, compile_plan
from app.services.search.v3.grounding import GroundingService
from app.services.search.v3.plan_validator import parse_query_plan
from app.services.search.v3.settings import V3SearchSettings
from app.services.semantic_index_service import SemanticIndexService

DIM = 1024
NOW = datetime(2026, 12, 9, 14, 0)
CFG = {
    "endpoint_url": "http://127.0.0.1:9999/v1",
    "api_key": "test",
    "model_name": "text-embed-test",
    "embedding_dimension": DIM,
    "timeout_seconds": 5,
    "input_prefix_document": None,
    "input_prefix_query": None,
    "batch_size": 8,
}


class HashEmbedder:
    """Deterministic character-bigram hashing; only good enough to rank near-identical text."""

    def __init__(self) -> None:
        self.calls: List[List[str]] = []

    def __call__(self, texts, **kwargs):
        self.calls.append(list(texts))
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text: str) -> List[float]:
        values = [0.0] * DIM
        normalized = normalize_concept(text)
        tokens = {normalized[index : index + 2] for index in range(max(1, len(normalized) - 1))}
        for token in tokens:
            values[zlib.crc32(token.encode("utf-8")) % DIM] += 1.0
        return values


def _analysis(photo_id: int, caption: str, scene: List[str], activity: List[str]) -> PhotoAIAnalysis:
    return PhotoAIAnalysis(
        id=photo_id,
        project_id=1,
        photo_id=photo_id,
        caption=caption,
        scene_tags=scene,
        object_tags=[],
        activity_tags=activity,
        ocr_text="",
        analysis_status="ready",
    )


def _face(photo_id: int, offset: int) -> FaceDetection:
    return FaceDetection(id=photo_id * 10 + offset, project_id=1, photo_id=photo_id, bbox_x=100 * offset,
                         bbox_y=100, bbox_w=150, bbox_h=150, status="embedded")


@pytest.fixture()
def world():
    db = v3_test_db.make_session()
    v3_test_db.add_project(db, 1)
    v3_test_db.add_project(db, 2)
    v3_test_db.add_photo(db, 201, taken_at=datetime(2019, 5, 2, 10, 15))
    v3_test_db.add_photo(db, 202, taken_at=datetime(2019, 6, 1, 11, 0))
    v3_test_db.add_photo(db, 203, taken_at=datetime(2023, 8, 1, 9, 30))
    v3_test_db.add_photo(db, 204)
    v3_test_db.add_photo(db, 205, taken_at=datetime(2019, 4, 14, 16, 20))
    v3_test_db.add_photo(db, 206, project_id=2, taken_at=datetime(2019, 5, 2, 10, 15))
    v3_test_db.add_photo(db, 207, taken_at=datetime(2019, 7, 1, 8, 0))
    for row in (
        _analysis(201, "两个人在海边放风筝", ["海边"], ["放风筝"]),
        _analysis(202, "两人在海边合影", ["海边"], []),
        _analysis(203, "两个人在海边放风筝", ["海边"], ["放风筝"]),
        _analysis(204, "人物在海边放风筝", ["海边"], ["放风筝"]),
        _analysis(205, "两个人在公园的草地上放风筝", ["公园"], ["放风筝"]),
        _analysis(206, "两个人在海边放风筝", ["海边"], ["放风筝"]),
    ):
        db.merge(row)
    db.flush()
    embedder = HashEmbedder()
    indexer = SemanticIndexService(db, embed_fn=embedder)
    for project_id in (1, 2):
        indexer.index_batch(project_id=project_id, pairs=indexer.list_analysis_pairs(project_id=project_id), embed_cfg=CFG)
    db.add(Person(id=15, project_id=1, display_name="我", is_named=True))
    db.add(Person(id=28, project_id=1, display_name="苗苗", normalized_name="苗苗", is_named=True))
    for photo_id in (201, 202, 203, 204, 205, 207):
        people = [15, 28] if photo_id != 204 and photo_id != 207 else [15]
        for offset, person_id in enumerate(people, start=1):
            db.add(_face(photo_id, offset))
            db.flush()
            db.add(PersonFaceAssignment(project_id=1, person_id=person_id, face_detection_id=photo_id * 10 + offset,
                                        assignment_status="human_confirmed", assignment_source="test"))
    db.flush()
    try:
        yield {"db": db, "embedder": embedder, "factory": sessionmaker(bind=db.get_bind(), autoflush=False)}
    finally:
        db.close()


def _plan(*conditions, expression=None):
    return parse_query_plan(
        {
            "version": "3.0",
            "original_query": "x",
            "conditions": list(conditions),
            "expression": expression or {"op": "AND", "children": [{"ref": item["id"]} for item in conditions]},
        }
    ).plan


TIME_2019 = {"id": "time", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "year", "year": 2019}}
ME = {"id": "me", "kind": "entity", "entity_type": "person", "reference": "self"}
FRIEND = {"id": "friend", "kind": "entity", "entity_type": "person", "reference": "苗苗"}
SCENE = {"id": "scene", "kind": "semantic", "facet": "scene", "concept": "海边"}
ACTIVITY = {"id": "activity", "kind": "semantic", "facet": "activity", "concept": "放风筝"}
RELATION = {
    "id": "relation",
    "kind": "relation",
    "predicate": "participates_together",
    "description": "both people take part",
    "arguments": {"participants": ["me", "friend"], "activity": "activity"},
}


def _service_factory(world, failing: bool = False):
    def factory(session: Session) -> SemanticEvidenceService:
        if failing:
            raise RuntimeError("embedding service is down")
        return SemanticEvidenceService(
            session,
            project_id=1,
            embed_cfg=CFG,
            thresholds=EvidenceThresholds(),
            embed_fn=world["embedder"],
        )

    return factory


def _run(world, plan, self_person_id=15, settings=None, failing=False, parallel=False, page_window=None):
    db = world["db"]
    grounded = GroundingService(db, project_id=1, self_person_resolver=(lambda project_id: self_person_id)).ground(plan, now=NOW)
    executor = V3Executor(
        db,
        project_id=1,
        plan=plan,
        grounded=grounded,
        settings=settings or V3SearchSettings(),
        service_factory=_service_factory(world, failing),
        session_factory=world["factory"] if parallel else None,
    )
    result = executor.run(page_window=page_window)
    evaluations = evaluate_candidates(plan, result.evidence_by_photo)
    return result, evaluations


def _groups(evaluations):
    return {
        group: sorted(item.photo_id for item in evaluations if item.group == group)
        for group in (GROUP_MATCHED, GROUP_PARTIAL, GROUP_EXCLUDED)
    }


def test_executor_separates_complete_partial_and_conflicting_photos(world) -> None:
    result, evaluations = _run(world, _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY))
    assert _groups(evaluations) == {
        GROUP_MATCHED: [201],
        GROUP_PARTIAL: [202, 204, 205, 207],
        GROUP_EXCLUDED: [203],
    }
    evidence = result.evidence_by_photo
    assert evidence[204]["time"].status == UNKNOWN and "no capture time" in evidence[204]["time"].reason
    assert evidence[203]["time"].status == CONTRADICTED
    assert evidence[202]["activity"].status == UNKNOWN
    assert evidence[205]["scene"].status == UNKNOWN  # a different scene is not proof against the requested one
    assert evidence[207]["friend"].status == UNKNOWN
    assert 206 not in evidence  # another project is never reached


def test_scope_is_evaluated_exactly_and_relaxed_scopes_keep_partial_photos_reachable(world) -> None:
    result, _ = _run(world, _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY))
    assert result.scope_ids == [201, 202, 205]
    assert result.stats.exact_evaluation is True
    assert result.stats.scope_applied is True and result.stats.scope_size == 3
    # 207 carries no semantic vector at all: only the relaxed scope finds it.
    assert result.stats.relaxed_scopes == {"time": 4, "me": 3, "friend": 4}
    assert 207 in result.candidate_ids
    assert result.counts_exact is True  # every complete match was examined
    assert result.partial_count_exact is False  # partial candidates are a bounded sample
    assert "time" not in result.compiled.not_pushed and result.compiled.not_pushed.keys() == {"scene", "activity"}


def test_relation_conditions_are_never_fabricated_from_co_presence(world) -> None:
    _, evaluations = _run(world, _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY, RELATION))
    groups = _groups(evaluations)
    assert groups[GROUP_MATCHED] == [] and 201 in groups[GROUP_PARTIAL]
    by_photo = {item.photo_id: item for item in evaluations}
    assert by_photo[201].evidence["relation"].status == UNKNOWN


def test_or_is_never_pushed_as_a_global_filter(world) -> None:
    plan = _plan(TIME_2019, ME, expression={"op": "OR", "children": [{"ref": "time"}, {"ref": "me"}]})
    result, evaluations = _run(world, plan, settings=dataclasses.replace(V3SearchSettings(), candidate_budget=2000))
    assert result.compiled.pushable_ids == []
    assert all(reason.startswith("condition sits under OR") for reason in result.compiled.not_pushed.values())
    assert result.scope_ids is not None
    assert result.stats.exact_evaluation is True and result.counts_exact is True
    # every photo of 2019 or with "me" is a complete match, decided by SQL + evidence
    assert _groups(evaluations)[GROUP_MATCHED] == [201, 202, 203, 204, 205, 207]


def test_negated_person_is_not_a_pushdown_and_missing_faces_do_not_prove_absence(world) -> None:
    plan = _plan(
        SCENE,
        FRIEND,
        expression={"op": "AND", "children": [{"ref": "scene"}, {"op": "NOT", "child": {"ref": "friend"}}]},
    )
    result, evaluations = _run(world, plan)
    assert result.compiled.pushable_ids == []
    assert result.compiled.not_pushed["friend"].startswith("condition is negated")
    groups = _groups(evaluations)
    assert groups[GROUP_MATCHED] == []  # nobody can prove that the person is absent
    assert groups[GROUP_EXCLUDED] == [201, 202, 203]  # the person is positively there
    assert 204 in groups[GROUP_PARTIAL]  # scene matches, the person's absence is unknown
    assert 205 not in result.candidate_ids  # its scene is too far from the request to be retrieved


def test_fact_only_query_is_answered_by_the_strict_scope(world) -> None:
    result, evaluations = _run(world, _plan(TIME_2019, ME, FRIEND))
    assert result.fact_only is True and result.candidate_ids == [202, 201, 205]  # newest first
    assert result.counts_exact is True
    assert all(item.group == GROUP_MATCHED for item in evaluations)


def test_a_fact_only_scope_that_does_not_fit_is_cut_and_reported_as_a_lower_bound(world) -> None:
    plan = _plan(TIME_2019)  # four photos; nothing is evaluated photo by photo
    tight, evaluations = _run(world, plan, settings=dataclasses.replace(V3SearchSettings(), candidate_budget=2))
    assert tight.fact_only and tight.candidate_ids == [207, 202]  # the newest are kept
    assert tight.stats.budget_exhausted is True
    assert tight.counts_exact is False and tight.stats.retrieval_truncated is True  # 2 is not the total
    assert "candidate budget of 2 reached: 2 candidates were not evaluated" in tight.warnings
    assert all(item.group == GROUP_MATCHED for item in evaluations)

    # Above the scope limit the scope is not thrown away: what was read is kept
    # and the count is reported as a lower bound.
    settings = dataclasses.replace(V3SearchSettings(), scope_limit=3, candidate_budget=1)
    overflowing, _ = _run(world, plan, settings=settings)
    assert overflowing.fact_only and overflowing.candidate_ids == [207]
    assert overflowing.stats.scope_overflow is True
    assert overflowing.counts_exact is False and overflowing.stats.retrieval_truncated is True
    assert any("lower bound" in item for item in overflowing.warnings)
    assert "candidate budget of 1 reached: at least 2 candidates were not evaluated" in overflowing.warnings


def test_a_paged_fact_only_answer_has_an_exact_total_and_reads_one_page(world) -> None:
    """R11: no cut at the scope limit or the candidate budget; every page is reachable."""
    plan = _plan(TIME_2019)  # 201, 202, 205, 207
    settings = dataclasses.replace(V3SearchSettings(), scope_limit=100, candidate_budget=100)
    pages = [_run(world, plan, settings=settings, page_window=(offset, 2))[0] for offset in (0, 2, 4)]
    assert [page.candidate_ids for page in pages] == [[207, 205], [202, 201], []]  # relevance: id descending
    for page in pages:
        assert page.stats.exact_total == 4 and page.counts_exact is True
        assert page.stats.scope_overflow is False and page.stats.budget_exhausted is False
        assert not any("lower bound" in item for item in page.warnings)
        assert not any("no condition that can be executed" in item for item in page.warnings)
    assert all(item.group == GROUP_MATCHED for item in _run(world, plan, page_window=(0, 2))[1])


def test_a_paged_fact_tree_with_or_is_counted_exactly(world) -> None:
    plan = _plan(TIME_2019, ME, expression={"op": "OR", "children": [{"ref": "time"}, {"ref": "me"}]})
    result, evaluations = _run(world, plan, page_window=(0, 4))
    assert result.stats.exact_total == 6 and result.counts_exact is True
    assert result.candidate_ids == [207, 205, 204, 203]
    assert all(item.group == GROUP_MATCHED for item in evaluations)


def test_plans_that_are_not_pure_facts_are_never_paged(world) -> None:
    for plan, person in ((_plan(TIME_2019, ME, FRIEND, SCENE), 15), (_plan(TIME_2019, ME, FRIEND, RELATION), None)):
        result, _ = _run(world, plan, self_person_id=person, page_window=(0, 2))
        assert result.stats.exact_total is None


def test_recurring_month_is_pushed_by_expanding_the_library_years(world) -> None:
    may = {"id": "m", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "month", "month": 5}}
    result, _ = _run(world, _plan(may, ME, FRIEND))
    assert result.fact_only is True and result.candidate_ids == [201]
    assert "m" in result.compiled.pushable_ids


def test_unbound_self_is_reported_not_guessed(world) -> None:
    result, evaluations = _run(world, _plan(TIME_2019, ME, SCENE), self_person_id=None)
    assert result.scope_ids == [201, 202, 205, 207]  # the time fact is still pushed
    assert result.compiled.not_pushed["me"] == "entity is not bound to a person"
    assert _groups(evaluations)[GROUP_MATCHED] == []
    assert all(item.evidence["me"].status == UNKNOWN and item.evidence["me"].reason == "self_person_not_configured" for item in evaluations)


def test_bound_facts_still_give_candidates_when_another_person_is_not_bound(world) -> None:
    # “我和苗苗的合照”: time and 苗苗 are checked facts, “me” and the relation
    # are evaluated per photo. Nothing can be recalled for such a plan, so the
    # scope must not be dismissed as "nothing to execute".
    plan = _plan(TIME_2019, ME, FRIEND, RELATION)
    result, evaluations = _run(world, plan, self_person_id=None)
    assert result.compiled.pushable_ids == ["time", "friend"]
    assert sorted(result.candidate_ids) == [201, 202, 205]
    groups = _groups(evaluations)
    assert groups[GROUP_MATCHED] == []  # “me” is unknown for every photo
    assert groups[GROUP_PARTIAL] == [201, 202, 205]
    assert all(item.evidence["me"].status == UNKNOWN for item in evaluations)
    assert not any("no condition that can be executed" in item for item in result.warnings)


def test_a_scope_nothing_will_recall_is_cut_instead_of_dropped(world) -> None:
    plan = _plan(TIME_2019, ME, FRIEND, RELATION)
    settings = dataclasses.replace(V3SearchSettings(), scope_limit=2)
    cut, evaluations = _run(world, plan, self_person_id=None, settings=settings)
    assert cut.stats.scope_overflow is True and cut.scope_ids is not None
    assert sorted(cut.candidate_ids) == [201, 202]  # the newest two of three
    assert _groups(evaluations)[GROUP_PARTIAL] == [201, 202]
    assert any("lower bound" in item for item in cut.warnings)
    assert not any("retrieval is not scoped" in item for item in cut.warnings)

    # A plan with something to recall still gives up the scope instead of
    # narrowing the retrieval to a cut set of photos.
    narrowed, _ = _run(world, _plan(TIME_2019, ME, FRIEND, SCENE), settings=settings)
    assert narrowed.scope_ids is None and narrowed.stats.scope_overflow is True
    assert any("retrieval is not scoped" in item for item in narrowed.warnings)


def test_or_with_an_unbound_person_still_returns_the_bound_branch(world) -> None:
    # “苗苗或者小明的照片”: 小明 is not in the library. Photos of 苗苗 are a
    # complete match whatever 小明 turns out to be; nobody else is a candidate.
    other = {"id": "other", "kind": "entity", "entity_type": "person", "reference": "小明"}
    plan = _plan(FRIEND, other, expression={"op": "OR", "children": [{"ref": "friend"}, {"ref": "other"}]})
    result, evaluations = _run(world, plan)
    assert result.compiled.not_pushed["other"].startswith("condition sits under OR")  # the OR reason is recorded first
    assert sorted(result.candidate_ids) == [201, 202, 203, 205]  # every photo with 苗苗
    groups = _groups(evaluations)
    assert groups[GROUP_MATCHED] == [201, 202, 203, 205] and groups[GROUP_PARTIAL] == []
    assert result.counts_exact is True

    # With nobody bound the tree is unknown for every photo: nothing is claimed.
    another = {"id": "another", "kind": "entity", "entity_type": "person", "reference": "小红"}
    nobody = _plan(other, another, expression={"op": "OR", "children": [{"ref": "other"}, {"ref": "another"}]})
    empty, no_evaluations = _run(world, nobody)
    assert empty.candidate_ids == [] and no_evaluations == []
    assert any("no condition that can be executed" in item for item in empty.warnings)


def test_embedding_failure_degrades_explicitly_and_keeps_fact_evidence(world) -> None:
    result, evaluations = _run(world, _plan(TIME_2019, ME, FRIEND, SCENE), failing=True)
    assert result.semantic_available is False
    assert any("semantic retrieval unavailable" in item for item in result.warnings)
    groups = _groups(evaluations)
    assert groups[GROUP_MATCHED] == []
    assert 201 in groups[GROUP_PARTIAL]
    assert result.evidence_by_photo[201]["scene"].status == UNKNOWN
    assert result.evidence_by_photo[201]["time"].status == MATCHED


def test_parallel_retrieval_gives_the_same_candidates_and_groups(world) -> None:
    plan = _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY)
    sequential, sequential_evaluations = _run(world, plan)
    parallel, parallel_evaluations = _run(
        world,
        plan,
        settings=dataclasses.replace(V3SearchSettings(), retrieval_concurrency=4),
        parallel=True,
    )
    assert parallel.candidate_ids == sequential.candidate_ids
    assert _groups(parallel_evaluations) == _groups(sequential_evaluations)
    assert parallel.warnings == []


def test_candidate_budget_is_reported_when_reached(world) -> None:
    plan = _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY)
    comfortable, _ = _run(world, plan)
    assert comfortable.stats.budget_exhausted is False
    # The public setting starts at 100; a tight budget is emulated directly.
    grounded = GroundingService(world["db"], project_id=1, self_person_resolver=lambda project_id: 15).ground(plan, now=NOW)
    tight = V3Executor(
        world["db"], project_id=1, plan=plan, grounded=grounded,
        settings=dataclasses.replace(V3SearchSettings(), candidate_budget=2),
        service_factory=_service_factory(world),
    ).run()
    assert tight.stats.budget_exhausted is True
    assert len(tight.candidate_ids) == 2
    assert tight.stats.merged_candidates > 2
    assert any("candidate budget" in item for item in tight.warnings)


def test_boolean_fact_trees_become_exact_sql(world) -> None:
    shanghai = {"id": "sh", "kind": "entity", "entity_type": "place", "reference": "上海"}
    # two photos are geocoded, one is somewhere else, one has no location at all
    db = world["db"]
    db.query(v3_test_db.photo_models.Photo).filter(v3_test_db.photo_models.Photo.id.in_([201, 202])).update(
        {v3_test_db.photo_models.Photo.city: "上海"}  # default: keep the session's objects in sync
    )
    db.query(v3_test_db.photo_models.Photo).filter(v3_test_db.photo_models.Photo.id.in_([203])).update(
        {v3_test_db.photo_models.Photo.city: "北京"}
    )
    db.flush()
    either = _plan(shanghai, TIME_2019, expression={"op": "OR", "children": [{"ref": "sh"}, {"ref": "time"}]})
    result, evaluations = _run(world, either)
    assert result.counts_exact is True
    assert _groups(evaluations)[GROUP_MATCHED] == [201, 202, 205, 207]  # 203 is neither
    assert 203 not in result.candidate_ids  # both facts refuted: not even a candidate

    not_shanghai = _plan(shanghai, expression={"op": "NOT", "child": {"ref": "sh"}})
    result, evaluations = _run(world, not_shanghai)
    groups = _groups(evaluations)
    # The SQL scope holds complete matches only: the Shanghai photos are not
    # candidates at all, and photos without a location stay out of every group.
    assert result.candidate_ids == [203]
    assert groups[GROUP_MATCHED] == [203]  # known to be somewhere else
    assert groups[GROUP_PARTIAL] == [] and groups[GROUP_EXCLUDED] == []


def test_compile_plan_explains_every_not_pushed_condition(world) -> None:
    plan = _plan(TIME_2019, ME, SCENE, RELATION)
    grounded = GroundingService(world["db"], project_id=1, self_person_resolver=lambda project_id: 15).ground(plan, now=NOW)
    compiled = compile_plan(plan, grounded)
    assert compiled.pushable_ids == ["time", "me"]
    assert set(compiled.not_pushed) == {"scene", "relation"}
    assert compiled.needs_semantic_recall and compiled.relation_ids == ["relation"]
    assert compiled.fact_only is False


def test_a_spent_deadline_is_reported_and_the_photos_are_still_evaluated(world) -> None:
    plan = _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY)
    db = world["db"]
    grounded = GroundingService(db, project_id=1, self_person_resolver=lambda project_id: 15).ground(plan, now=NOW)
    executor = V3Executor(
        db, project_id=1, plan=plan, grounded=grounded, settings=V3SearchSettings(),
        service_factory=_service_factory(world), clock=lambda: 100.0
    )
    result = executor.run(deadline=99.0)
    assert result.stats.deadline_exceeded is True
    assert "execution time budget exhausted before evidence collection" in result.warnings
    # Nothing is dropped silently: the photos that were found are still evaluated.
    assert result.candidate_ids and set(result.evidence_by_photo) == set(result.candidate_ids)


def test_sql_statement_count_does_not_grow_with_the_number_of_candidates(world) -> None:
    from sqlalchemy import event

    db = world["db"]
    bind = db.get_bind()
    plan = _plan(TIME_2019, ME, FRIEND, SCENE, ACTIVITY)

    def measure():
        statements: List[int] = []

        def capture(conn, cursor, statement, parameters, context, executemany) -> None:
            statements.append(1)

        grounded = GroundingService(db, project_id=1, self_person_resolver=lambda project_id: 15).ground(plan, now=NOW)
        executor = V3Executor(db, project_id=1, plan=plan, grounded=grounded, settings=V3SearchSettings(), service_factory=_service_factory(world))
        event.listen(bind, "before_cursor_execute", capture)
        try:
            result = executor.run()
        finally:
            event.remove(bind, "before_cursor_execute", capture)
        return len(statements), result

    few_statements, few = measure()
    # forty more photos that all satisfy the semantic conditions
    indexer = SemanticIndexService(db, embed_fn=world["embedder"])
    for offset in range(40):
        photo_id = 301 + offset
        v3_test_db.add_photo(db, photo_id, taken_at=datetime(2019, 3, 1, 9, 0))
        db.merge(_analysis(photo_id, "两个人在海边放风筝", ["海边"], ["放风筝"]))
    db.flush()
    indexer.index_batch(project_id=1, pairs=indexer.list_analysis_pairs(project_id=1), embed_cfg=CFG)
    many_statements, many = measure()

    assert len(set(many.candidate_ids) - set(few.candidate_ids)) >= 35  # the candidate set really grew
    assert many_statements == few_statements
