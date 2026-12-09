from __future__ import annotations

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.photo_understanding.evidence import (  # noqa: E402
    CONTRADICTED,
    MATCHED,
    UNKNOWN,
    UNCERTAIN,
    AnalysisView,
    EntityClause,
    EvidenceThresholds,
    PlanClauses,
    RelationClause,
    SemanticClause,
    TextClause,
    clauses_from_plan,
    combine_evidence,
    concept_match,
    document_facets_for,
    evaluate_relation,
    evaluate_structured,
    evaluate_text,
    evaluate_vector,
)
from app.photo_understanding.grounding import PersonObject  # noqa: E402

# QueryPlan V3 example from the design document (plain-dict form).
_PLAN = {
    "version": "3.0",
    "original_query": "2019年我和苗苗在海边放风筝",
    "conditions": [
        {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {"kind": "year", "year": 2019}},
        {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "self"},
        {"id": "c3", "kind": "entity", "entity_type": "person", "reference": "苗苗"},
        {
            "id": "c4",
            "kind": "semantic",
            "facet": "scene",
            "concept": "海边",
            "retrieval_queries": ["海滩与海岸线", "海边户外场景"],
        },
        {
            "id": "c5",
            "kind": "semantic",
            "facet": "activity",
            "concept": "放风筝",
            "retrieval_queries": ["人物正在放飞风筝", "人物手持风筝线操控风筝"],
        },
        {
            "id": "c6",
            "kind": "relation",
            "predicate": "participates_together",
            "arguments": {"participants": ["c2", "c3"], "activity": "c5", "context": "c4"},
        },
    ],
}


def _kite_analysis(participants=("o1",), **overrides):
    payload = {
        "caption": "两个人站在开阔的海边沙滩上，一人手持风筝线，另一人在旁边协助，空中有一只彩色风筝。",
        "scenes": [{"concept": "海边", "status": "observed", "confidence": 0.96}],
        "objects": [
            {
                "id": "o1",
                "concept": "人物",
                "kind": "person",
                "attributes": [{"name": "衣服颜色", "value": "红色", "status": "observed", "confidence": 0.93}],
            },
            {"id": "o2", "concept": "人物", "kind": "person", "attributes": []},
            {"id": "o3", "concept": "风筝", "attributes": [{"name": "颜色", "value": "彩色"}]},
        ],
        "activities": [
            {
                "id": "a1",
                "concept": "放风筝",
                "status": "observed",
                "participants": list(participants),
                "objects": ["o3"],
            }
        ],
        "relations": [{"subject": "o1", "predicate": "操控", "object": "o3", "status": "observed"}],
        "visual_attributes": [{"concept": "晴朗", "status": "observed"}],
        "people": {"visible_count": 2, "count_status": "observed"},
        "ocr": {"status": "not_detected", "items": []},
    }
    payload.update(overrides)
    return SimpleNamespace(
        schema_version="3.0",
        semantic_payload=payload,
        caption=payload["caption"],
        scene_tags=[],
        object_tags=[],
        activity_tags=[],
        ocr_text="",
        analysis_status="ready",
    )


def _legacy_analysis(**overrides):
    values = {
        "schema_version": "legacy",
        "semantic_payload": None,
        "caption": "两个人在户外活动",
        "scene_tags": ["户外", "海边"],
        "object_tags": ["人物", "风筝"],
        "activity_tags": ["放风筝"],
        "ocr_text": "",
        "analysis_status": "ready",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _person(person_id: int, object_id: str, level: str = "verified") -> PersonObject:
    return PersonObject(
        person_id=person_id,
        face_detection_id=1,
        object_id=object_id,
        binding_status="verified" if level == "verified" else "probable",
        assignment_status="human_confirmed" if level == "verified" else "auto_assigned",
    )


class PlanClauseExtractionTest(unittest.TestCase):
    def test_plan_conditions_are_grouped_without_mapping_to_v2(self) -> None:
        clauses = clauses_from_plan(_PLAN)

        self.assertEqual([clause.condition_id for clause in clauses.semantic], ["c4", "c5"])
        self.assertEqual(clauses.semantic[0].facet, "scene")
        self.assertEqual(clauses.semantic[0].query_texts, ("海边", "海滩与海岸线", "海边户外场景"))
        self.assertEqual([clause.condition_id for clause in clauses.entity], ["c2", "c3"])
        self.assertEqual(clauses.entity[1].reference, "苗苗")
        self.assertEqual(clauses.unsupported, ["c1"])  # metadata: another retriever
        relation = clauses.relation[0]
        self.assertEqual(relation.participants(), ("c2", "c3"))
        self.assertEqual(relation.argument_ids("activity"), ("c5",))

    def test_model_objects_and_dicts_produce_the_same_clauses(self) -> None:
        conditions = [
            SimpleNamespace(
                id="c4",
                kind="semantic",
                facet="scene",
                concept="海边",
                retrieval_queries=["海滩"],
                source_text="海边",
            ),
            SimpleNamespace(
                id="c6",
                kind="relation",
                predicate="participates_together",
                description="",
                arguments={"participants": "c2", "activity": ["c5"]},
            ),
            SimpleNamespace(id="c7", kind="text", target="ocr", text="OPEN", source_text="OPEN"),
        ]
        clauses = clauses_from_plan(SimpleNamespace(conditions=conditions))

        self.assertEqual(clauses.semantic, [SemanticClause("c4", "scene", "海边", ("海滩",))])
        self.assertEqual(clauses.relation[0].participants(), ("c2",))
        self.assertEqual(clauses.text, [TextClause("c7", "ocr", "OPEN")])
        self.assertEqual(clauses.semantic_by_id()["c4"].concept, "海边")

    def test_query_texts_are_deduped_and_bounded(self) -> None:
        clause = SemanticClause("c", "general", "海边", ("海边", "海滩", "a", "b", "c"))

        self.assertEqual(clause.query_texts, ("海边", "海滩", "a"))


class FacetRoutingTest(unittest.TestCase):
    def test_every_query_facet_has_a_route_with_a_general_fallback(self) -> None:
        routes = {facet: document_facets_for(facet) for facet in ("scene", "activity", "object", "attribute", "appearance", "composition", "style", "emotion", "general")}

        self.assertEqual(routes["scene"], ("scene", "global"))
        self.assertEqual(routes["activity"], ("activity", "global"))
        self.assertEqual(routes["appearance"][0], "attribute")
        self.assertEqual(routes["emotion"], ("global",))
        for facet, route in routes.items():
            self.assertIn("global", route, facet)

    def test_unknown_facet_is_never_refused(self) -> None:
        self.assertEqual(document_facets_for("something-new"), document_facets_for("general"))
        self.assertEqual(document_facets_for(None), document_facets_for("general"))


class ConceptMatchTest(unittest.TestCase):
    def test_exact_and_containment_for_unspaced_scripts_only(self) -> None:
        self.assertEqual(concept_match("海边。", "海边"), "exact")
        self.assertEqual(concept_match("放风筝", "协助放风筝"), "contains")
        self.assertIsNone(concept_match("cat", "catalog"))  # no substring false positive
        self.assertIsNone(concept_match("", "海边"))
        self.assertIsNone(concept_match("海", "上海海边"))  # single char is too weak


class StructuredEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.view = AnalysisView.from_analysis(_kite_analysis())
        self.thresholds = EvidenceThresholds()

    def test_observed_evidence_in_the_right_facet_matches(self) -> None:
        scene = evaluate_structured(SemanticClause("c4", "scene", "海边"), self.view, self.thresholds)
        activity = evaluate_structured(SemanticClause("c5", "activity", "放风筝"), self.view, self.thresholds)
        obj = evaluate_structured(SemanticClause("c8", "object", "风筝"), self.view, self.thresholds)
        attribute = evaluate_structured(SemanticClause("c9", "attribute", "红色"), self.view, self.thresholds)
        weather = evaluate_structured(SemanticClause("c10", "attribute", "晴朗"), self.view, self.thresholds)

        self.assertEqual((scene.status, scene.score, scene.source.type), (MATCHED, 1.0, "scenes"))
        self.assertEqual((activity.status, activity.source.type, activity.source.value), (MATCHED, "activities", "放风筝"))
        self.assertEqual(obj.source.type, "objects")
        self.assertEqual(attribute.source.type, "objects.attributes")
        self.assertEqual(attribute.source.detail["ref_id"], "o1")
        self.assertEqual(weather.source.type, "visual_attributes")

    def test_a_person_name_is_never_structured_evidence(self) -> None:
        self.assertIsNone(evaluate_structured(SemanticClause("c", "object", "苗苗"), self.view, self.thresholds))

    def test_status_and_confidence_decide_between_matched_and_uncertain(self) -> None:
        view = AnalysisView.from_analysis(
            _kite_analysis(
                scenes=[
                    {"concept": "海边", "status": "uncertain"},
                ],
                activities=[
                    {"concept": "放风筝", "status": "inferred", "confidence": 0.5},
                ],
                objects=[
                    {"id": "o1", "concept": "人物", "status": "not_detected"},
                    {"id": "o2", "concept": "风筝", "status": "inferred", "confidence": 0.9},
                ],
            )
        )

        self.assertEqual(evaluate_structured(SemanticClause("a", "scene", "海边"), view, self.thresholds).status, UNCERTAIN)
        self.assertEqual(evaluate_structured(SemanticClause("b", "activity", "放风筝"), view, self.thresholds).status, UNCERTAIN)
        # not_detected is not positive evidence; the inferred high-confidence kite is.
        self.assertIsNone(evaluate_structured(SemanticClause("c", "object", "人物"), view, self.thresholds))
        self.assertEqual(evaluate_structured(SemanticClause("d", "object", "风筝"), view, self.thresholds).status, MATCHED)

    def test_caption_mention_alone_is_only_uncertain(self) -> None:
        view = AnalysisView.from_analysis(_kite_analysis(scenes=[], objects=[]))

        hit = evaluate_structured(SemanticClause("c", "scene", "海边"), view, self.thresholds)

        self.assertEqual((hit.status, hit.source.type), (UNCERTAIN, "caption"))

    def test_legacy_tags_are_strong_evidence_only_for_their_own_facet(self) -> None:
        view = AnalysisView.from_analysis(_legacy_analysis())

        scene = evaluate_structured(SemanticClause("c4", "scene", "海边"), view)
        activity = evaluate_structured(SemanticClause("c5", "activity", "放风筝"), view)
        attribute = evaluate_structured(SemanticClause("c9", "attribute", "活动"), view)

        self.assertEqual((scene.status, scene.source.type), (MATCHED, "scene_tags"))
        self.assertEqual((activity.status, activity.source.type), (MATCHED, "activity_tags"))
        # Legacy rows hold no attribute evidence: a caption mention is uncertain.
        self.assertEqual((attribute.status, attribute.source.type), (UNCERTAIN, "caption"))
        self.assertIsNone(evaluate_structured(SemanticClause("c", "attribute", "红色"), view))

    def test_no_analysis_means_no_structured_evidence(self) -> None:
        self.assertIsNone(evaluate_structured(SemanticClause("c", "scene", "海边"), None))


class VectorEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clause = SemanticClause("c5", "activity", "放风筝")

    def test_thresholds_separate_matched_uncertain_and_unknown(self) -> None:
        self.assertEqual(evaluate_vector(self.clause, {"activity": 0.7}).status, MATCHED)
        self.assertEqual(evaluate_vector(self.clause, {"activity": 0.5}).status, UNCERTAIN)
        self.assertIsNone(evaluate_vector(self.clause, {"activity": 0.3}))  # low similarity is not a contradiction
        self.assertIsNone(evaluate_vector(self.clause, {}))

    def test_primary_facet_has_priority_and_fallback_is_flagged(self) -> None:
        primary = evaluate_vector(self.clause, {"activity": 0.6, "global": 0.9})
        fallback = evaluate_vector(self.clause, {"global": 0.9})

        self.assertEqual((primary.facet, primary.fallback_facet), ("activity", False))
        self.assertEqual((fallback.facet, fallback.fallback_facet), ("global", True))

    def test_thresholds_are_injectable(self) -> None:
        strict = EvidenceThresholds(match_similarity=0.9, uncertain_similarity=0.8)

        self.assertEqual(evaluate_vector(self.clause, {"activity": 0.85}, strict).status, UNCERTAIN)


class CombineEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clause = SemanticClause("c5", "activity", "放风筝")
        self.view = AnalysisView.from_analysis(_kite_analysis())

    def test_structured_and_vector_evidence_are_both_recorded(self) -> None:
        structured = evaluate_structured(self.clause, self.view)
        vector = evaluate_vector(self.clause, {"activity": 0.7})

        evidence = combine_evidence(photo_id=1001, clause=self.clause, structured=structured, vector=vector, model_version="m1")

        self.assertEqual((evidence.status, evidence.score), (MATCHED, 1.0))
        self.assertEqual([source.type for source in evidence.sources], ["activities", "text_embedding"])
        self.assertEqual(evidence.sources[1].raw_score, 0.7)
        self.assertEqual(evidence.to_dict()["photo_id"], 1001)
        self.assertEqual(set(evidence.to_dict()), {"photo_id", "condition_id", "status", "score", "sources", "reason"})

    def test_vector_only_evidence_is_labelled_with_its_limitation(self) -> None:
        vector_only = combine_evidence(
            photo_id=2, clause=self.clause, structured=None,
            vector=evaluate_vector(self.clause, {"global": 0.9}), model_version="m1",
        )
        legacy = combine_evidence(
            photo_id=3, clause=self.clause, structured=None,
            vector=evaluate_vector(self.clause, {"activity": 0.9}), model_version="m1", legacy_fallback=True,
        )
        nothing = combine_evidence(photo_id=4, clause=self.clause, structured=None, vector=None, model_version="m1")

        self.assertEqual(vector_only.status, MATCHED)
        self.assertEqual(vector_only.sources[0].detail["limitation"], "general facet fallback; no dedicated facet vector matched")
        self.assertEqual(legacy.sources[0].type, "legacy_composite_embedding")
        self.assertIn("path, time and GPS", legacy.sources[0].detail["limitation"])
        self.assertEqual((nothing.status, nothing.score), (UNKNOWN, 0.0))

    def test_uncertain_evidence_is_weaker_than_a_match(self) -> None:
        evidence = combine_evidence(
            photo_id=5, clause=self.clause,
            structured=None, vector=evaluate_vector(self.clause, {"activity": 0.5}), model_version="m1",
        )

        self.assertEqual((evidence.status, evidence.score), (UNCERTAIN, 0.5))

    def test_semantic_evidence_is_never_contradicted_by_similarity(self) -> None:
        for similarity in (0.0, 0.01, 0.41):
            evidence = combine_evidence(
                photo_id=6, clause=self.clause, structured=None,
                vector=evaluate_vector(self.clause, {"activity": similarity}), model_version="m1",
            )
            self.assertIn(evidence.status, (UNKNOWN, UNCERTAIN))
            self.assertNotIn(CONTRADICTED, (evidence.status,))


class TextEvidenceTest(unittest.TestCase):
    def test_literal_text_is_looked_up_in_ocr_only(self) -> None:
        view = AnalysisView.from_analysis(_kite_analysis(ocr={"status": "observed", "items": [{"text": "OPEN 09:30"}]}))

        matched = evaluate_text(TextClause("t", "ocr", "open"), view, 7)
        missing = evaluate_text(TextClause("t", "ocr", "CLOSED"), view, 7)
        file_name = evaluate_text(TextClause("t", "file_name", "IMG_1"), view, 7)

        self.assertEqual((matched.status, matched.photo_id, matched.sources[0].type), (MATCHED, 7, "ocr_text"))
        self.assertEqual(missing.status, UNKNOWN)  # absent text is not a contradiction
        self.assertEqual(file_name.status, UNKNOWN)

    def test_legacy_ocr_text_is_used_for_legacy_rows(self) -> None:
        self.assertEqual(evaluate_text(TextClause("t", "any", "门票"), AnalysisView.from_analysis(_legacy_analysis(ocr_text="门票 2020")), 1).status, MATCHED)


class RelationEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clauses = clauses_from_plan(_PLAN)
        self.relation = self.clauses.relation[0]
        self.view = AnalysisView.from_analysis(_kite_analysis())

    def _evaluate(self, view, person_objects, relation=None):
        return evaluate_relation(
            relation or self.relation, photo_id=1001, view=view, clauses=self.clauses, person_objects=person_objects
        )

    def test_co_occurrence_alone_never_proves_a_relation(self) -> None:
        # Person, kite and beach are all present, but nothing is bound.
        evidence = self._evaluate(self.view, {})

        self.assertEqual(evidence.status, UNKNOWN)
        self.assertIn("bound", evidence.reason)

    def test_both_participants_must_take_part_in_the_same_activity(self) -> None:
        one_side = self._evaluate(self.view, {"c2": [_person(15, "o1")], "c3": [_person(28, "o2")]})
        both_sides = self._evaluate(
            AnalysisView.from_analysis(_kite_analysis(participants=("o1", "o2"))),
            {"c2": [_person(15, "o1")], "c3": [_person(28, "o2")]},
        )

        self.assertEqual(one_side.status, UNKNOWN)  # o2 only assists; a1 lists o1
        self.assertEqual((both_sides.status, both_sides.score), (MATCHED, 1.0))
        self.assertEqual([source.type for source in both_sides.sources][:3], ["object_person_binding", "object_person_binding", "activities"])

    def test_automatic_bindings_cap_a_relation_at_uncertain(self) -> None:
        view = AnalysisView.from_analysis(_kite_analysis(participants=("o1", "o2")))

        evidence = self._evaluate(view, {"c2": [_person(15, "o1")], "c3": [_person(28, "o2", level="probable")]})

        self.assertEqual(evidence.status, UNCERTAIN)
        self.assertIn("automatic binding", evidence.reason)

    def test_attribute_is_bound_to_the_participant_object(self) -> None:
        wears = RelationClause("r", "wears", "", (("participants", ("c2",)), ("attribute", ("c9",))))
        self.clauses.semantic.append(SemanticClause("c9", "attribute", "红色"))

        mine = self._evaluate(self.view, {"c2": [_person(15, "o1")]}, wears)
        other = self._evaluate(self.view, {"c2": [_person(28, "o2")]}, wears)

        self.assertEqual((mine.status, mine.sources[1].type), (MATCHED, "objects.attributes"))
        self.assertEqual(other.status, UNKNOWN)  # o2 has no reported attribute: unknown, not contradicted

    def test_copresence_needs_distinct_bound_objects(self) -> None:
        together = RelationClause("r", "together_with", "", (("participants", ("c2", "c3")),))

        same = self._evaluate(self.view, {"c2": [_person(15, "o1")], "c3": [_person(28, "o1")]}, together)
        distinct = self._evaluate(self.view, {"c2": [_person(15, "o1")], "c3": [_person(28, "o2")]}, together)

        self.assertEqual(same.status, UNKNOWN)
        self.assertEqual(distinct.status, MATCHED)

    def test_relation_needs_v3_evidence_and_participants(self) -> None:
        legacy = AnalysisView.from_analysis(_legacy_analysis())
        no_participants = RelationClause("r", "near", "", ())

        self.assertEqual(self._evaluate(legacy, {"c2": [_person(15, "o1")], "c3": [_person(28, "o2")]}).status, UNKNOWN)
        self.assertEqual(self._evaluate(self.view, {}, no_participants).status, UNKNOWN)
        self.assertEqual(self._evaluate(None, {}).status, UNKNOWN)

    def test_missing_activity_condition_is_reported_not_guessed(self) -> None:
        dangling = RelationClause("r", "does", "", (("participants", ("c2",)), ("activity", ("c404",))))

        evidence = self._evaluate(self.view, {"c2": [_person(15, "o1")]}, dangling)

        self.assertEqual(evidence.status, UNKNOWN)


class ClauseDataclassTest(unittest.TestCase):
    def test_empty_plan_and_defaults(self) -> None:
        clauses = clauses_from_plan({"conditions": []})

        self.assertEqual((clauses.semantic, clauses.relation, clauses.unsupported), ([], [], []))
        self.assertEqual(clauses.entity_ids(), ())
        self.assertEqual(PlanClauses().relation_by_id(), {})
        self.assertEqual(EntityClause("c", "person", "self").entity_type, "person")


if __name__ == "__main__":
    unittest.main()
