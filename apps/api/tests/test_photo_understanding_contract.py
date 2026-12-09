from __future__ import annotations

import os
import unittest

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from pydantic import ValidationError  # noqa: E402

from app.photo_understanding import contract  # noqa: E402
from app.photo_understanding.contract import (  # noqa: E402
    PHOTO_UNDERSTANDING_SCHEMA_VERSION,
    ContractViolation,
    PhotoUnderstandingV3,
    contract_json_schema,
    is_person_object,
    normalize_concept,
    person_objects,
    reject_non_visual_claims,
)


def _kite_payload() -> dict:
    """The target example from the V3 design document."""
    return {
        "schema_version": "3.0",
        "caption": "两个人站在开阔的海边沙滩上，一人手持风筝线，另一人在旁边协助，空中有一只彩色风筝。",
        "scenes": [{"concept": "海边", "description": "开阔的沙滩与海岸线，背景可见海水", "confidence": 0.96}],
        "objects": [
            {
                "id": "o1",
                "concept": "人物",
                "kind": "person",
                "attributes": [{"name": "衣服颜色", "value": "红色", "confidence": 0.93}],
            },
            {"id": "o2", "concept": "人物", "kind": "person", "attributes": []},
            {
                "id": "o3",
                "concept": "风筝",
                "attributes": [{"name": "颜色", "value": "彩色", "confidence": 0.91}],
            },
        ],
        "activities": [
            {
                "id": "a1",
                "concept": "放风筝",
                "description": "人物牵引风筝线控制空中的风筝",
                "participants": ["o1"],
                "objects": ["o3"],
                "confidence": 0.94,
            },
            {
                "id": "a2",
                "concept": "协助放风筝",
                "description": "另一人在旁边协助放飞风筝",
                "participants": ["o2"],
                "confidence": 0.83,
            },
        ],
        "relations": [
            {
                "subject": "o1",
                "predicate": "操控",
                "object": "o3",
                "evidence": "人物手持连接风筝的线",
                "confidence": 0.92,
            }
        ],
        "visual_attributes": [{"concept": "晴朗", "description": "天空明亮，光照充足", "confidence": 0.89}],
        "atmosphere": [{"concept": "轻松休闲", "confidence": 0.78}],
        "composition": {"description": "户外远景，包含人物及开阔海岸背景"},
        "people": {"visible_count": 2, "count_status": "observed"},
        "ocr": {"status": "not_detected", "items": []},
        "location_clues": [{"concept": "海岸环境", "evidence": "可见沙滩与海水", "confidence": 0.96}],
        "quality": {"description": "画面清晰，光照充足"},
    }


class PhotoUnderstandingContractTest(unittest.TestCase):
    def test_design_example_validates(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(_kite_payload())

        self.assertEqual(payload.schema_version, PHOTO_UNDERSTANDING_SCHEMA_VERSION)
        self.assertEqual([obj.id for obj in payload.objects], ["o1", "o2", "o3"])
        self.assertEqual(payload.activities[0].participants, ["o1"])
        self.assertEqual(payload.objects[0].attributes[0].value, "红色")

    def test_storage_payload_only_contains_contract_fields(self) -> None:
        raw = _kite_payload()
        raw["objects"][0]["harmless_extra_key"] = "dropped"
        raw["debug_note"] = "dropped"

        stored = PhotoUnderstandingV3.model_validate(raw).to_storage_payload()

        self.assertNotIn("debug_note", stored)
        self.assertNotIn("harmless_extra_key", stored["objects"][0])
        self.assertEqual(
            set(stored),
            {
                "schema_version",
                "caption",
                "scenes",
                "objects",
                "activities",
                "relations",
                "visual_attributes",
                "atmosphere",
                "composition",
                "people",
                "ocr",
                "location_clues",
                "quality",
            },
        )

    def test_completeness_is_computed_not_reported(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(_kite_payload())

        completeness = payload.completeness()

        self.assertEqual(completeness["people"], {"count": 2, "status": "observed"})
        self.assertEqual(completeness["ocr"], {"count": 0, "status": "not_detected"})
        self.assertEqual(completeness["relations"]["status"], "observed")
        self.assertEqual(completeness["scenes"]["count"], 1)

    def test_empty_dimension_is_unknown_not_absent(self) -> None:
        payload = PhotoUnderstandingV3.model_validate({"caption": "一片安静的湖面"})

        completeness = payload.completeness()

        self.assertEqual(completeness["activities"], {"count": 0, "status": "not_analyzed"})
        self.assertEqual(completeness["people"]["status"], "not_analyzed")
        self.assertIsNone(completeness["people"]["count"])

    def test_explicit_not_detected_is_distinct_from_unknown(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(
            {
                "caption": "室内会议",
                "activities": [{"concept": "游泳", "status": "not_detected"}],
            }
        )

        completeness = payload.completeness()

        self.assertEqual(completeness["activities"]["status"], "not_detected")

    # ── people count: unknown is null, never 0 ───────────────────────────────

    def test_unknown_people_count_stays_null(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(
            {
                "caption": "远处模糊的人群",
                "people": {"visible_count": "unknown", "count_status": "uncertain"},
            }
        )

        self.assertIsNone(payload.people.visible_count)
        self.assertEqual(payload.people.count_status, "uncertain")

    def test_observed_status_requires_a_count(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {"caption": "x", "people": {"visible_count": None, "count_status": "observed"}}
            )

    def test_count_without_status_is_downgraded_to_uncertain(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(
            {"caption": "x", "people": {"visible_count": "3"}}
        )

        self.assertEqual(payload.people.visible_count, 3)
        self.assertEqual(payload.people.count_status, "uncertain")

    def test_negative_people_count_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate({"caption": "x", "people": {"visible_count": -1}})

    def test_zero_is_only_accepted_as_an_explicit_observation(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(
            {"caption": "x", "people": {"visible_count": 0, "count_status": "observed"}}
        )

        self.assertEqual(payload.people.visible_count, 0)
        self.assertEqual(payload.people.count_status, "observed")

    # ── ids and references ───────────────────────────────────────────────────

    def test_numeric_local_ids_are_normalized_with_their_references(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(
            {
                "caption": "x",
                "objects": [{"id": 1, "concept": "人物"}, {"id": 2, "concept": "风筝"}],
                "activities": [{"id": 1, "concept": "放风筝", "participants": [1], "objects": "2"}],
                "relations": [{"subject": 1, "predicate": "操控", "object": 2}],
            }
        )

        self.assertEqual([obj.id for obj in payload.objects], ["o1", "o2"])
        self.assertEqual(payload.activities[0].id, "a1")
        self.assertEqual(payload.activities[0].participants, ["o1"])
        self.assertEqual(payload.activities[0].objects, ["o2"])
        self.assertEqual(payload.relations[0].subject, "o1")

    def test_duplicate_object_ids_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {"caption": "x", "objects": [{"id": "o1", "concept": "人"}, {"id": "o1", "concept": "狗"}]}
            )

    def test_activity_reference_to_unknown_object_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {"caption": "x", "activities": [{"concept": "放风筝", "participants": ["o9"]}]}
            )

    def test_relation_reference_to_unknown_object_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {"caption": "x", "relations": [{"subject": "o1", "predicate": "操控", "object": "o2"}]}
            )

    # ── no identity, time or GPS guesses ─────────────────────────────────────

    def test_identity_guess_is_rejected_with_code(self) -> None:
        raw = _kite_payload()
        raw["objects"][0]["name"] = "苗苗"

        with self.assertRaises(ContractViolation) as raised:
            reject_non_visual_claims(raw)

        self.assertEqual(raised.exception.code, "identity_guess")
        self.assertEqual(raised.exception.path, "objects[0].name")

    def test_non_visual_fact_is_rejected(self) -> None:
        raw = _kite_payload()
        raw["scenes"][0]["gps_latitude"] = 30.1

        with self.assertRaises(ContractViolation) as raised:
            reject_non_visual_claims(raw)

        self.assertEqual(raised.exception.code, "non_visual_fact")

    def test_attribute_names_are_not_identity_guesses(self) -> None:
        reject_non_visual_claims(_kite_payload())  # must not raise

    # ── version, limits, regions, confidence ──────────────────────────────────

    def test_other_schema_version_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate({"schema_version": "2.0", "caption": "x"})

    def test_empty_caption_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate({"caption": "   "})

    def test_resource_limits_are_enforced(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {
                    "caption": "x",
                    "objects": [{"id": f"o{index}", "concept": "人"} for index in range(1, 26)],
                }
            )

    def test_region_must_stay_inside_the_image(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {"caption": "x", "objects": [{"id": "o1", "concept": "人", "region": {"x": 0.9, "y": 0, "width": 0.5, "height": 0.5}}]}
            )

    def test_confidence_is_coerced_but_never_invented(self) -> None:
        payload = PhotoUnderstandingV3.model_validate(
            {
                "caption": "x",
                "scenes": [{"concept": "a", "confidence": "93%"}, {"concept": "b", "confidence": 93}],
                "atmosphere": [{"concept": "c"}],
            }
        )

        self.assertEqual(payload.scenes[0].confidence, 0.93)
        self.assertEqual(payload.scenes[1].confidence, 0.93)
        self.assertIsNone(payload.atmosphere[0].confidence)
        self.assertEqual(payload.atmosphere[0].status, "observed")

    def test_non_numeric_confidence_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhotoUnderstandingV3.model_validate(
                {"caption": "x", "scenes": [{"concept": "a", "confidence": "high"}]}
            )

    def test_json_schema_is_published_for_prompt_injection(self) -> None:
        schema = contract_json_schema()

        self.assertEqual(schema["title"], "PhotoUnderstandingV3")
        self.assertIn("caption", schema["required"])
        # The same status vocabulary is published for every evidence type.
        for definition in (
            "SceneEvidence",
            "ObjectEvidence",
            "ActivityEvidence",
            "RelationEvidence",
            "ObjectAttribute",
        ):
            self.assertEqual(
                schema["$defs"][definition]["properties"]["status"]["enum"],
                ["observed", "inferred", "uncertain", "not_detected", "not_analyzed"],
            )
        self.assertEqual(
            schema["$defs"]["PeopleInfo"]["properties"]["visible_count"]["anyOf"],
            [{"type": "integer", "minimum": 0, "maximum": 10000}, {"type": "null"}],
        )

    def test_person_object_detection(self) -> None:
        self.assertTrue(is_person_object({"concept": "人物"}))
        self.assertTrue(is_person_object({"concept": "children", "kind": "person"}))
        self.assertFalse(is_person_object({"concept": "children", "kind": "animal"}))
        self.assertFalse(is_person_object({"concept": "风筝"}))
        payload = PhotoUnderstandingV3.model_validate(_kite_payload())
        self.assertEqual([obj.id for obj in person_objects(payload)], ["o1", "o2"])
        self.assertEqual(len(person_objects(payload.to_storage_payload())), 2)

    def test_concept_normalization_is_punctuation_and_case_insensitive(self) -> None:
        self.assertEqual(normalize_concept("  放风筝。"), "放风筝")
        self.assertEqual(normalize_concept("Ｂｅａｃｈ Day!"), "beachday")
        self.assertEqual(normalize_concept(""), "")
        self.assertGreater(len(contract._PERSON_CONCEPTS), 0)


if __name__ == "__main__":
    unittest.main()
