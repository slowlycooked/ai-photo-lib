from __future__ import annotations

import json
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

from app.photo_understanding import prompts  # noqa: E402
from app.photo_understanding.contract import (  # noqa: E402
    PhotoUnderstandingV3,
    contract_json_schema,
)
from app.photo_understanding.parsing import (  # noqa: E402
    UnderstandingParseError,
    parse_photo_understanding,
)
from app.photo_understanding.prompts import (  # noqa: E402
    PROMPT_VARIANT_COMPACT,
    PROMPT_VARIANT_STANDARD,
    TASK_PHOTO_UNDERSTANDING_V3,
    UNDERSTANDING_PROMPT_VARIANTS,
    UNDERSTANDING_PROMPT_VERSION,
    UnknownPromptVariantError,
    build_understanding_retry_user_prompt,
    build_understanding_system_prompt,
    build_understanding_user_prompt,
    contract_schema_text,
    contract_shape_text,
    resolve_prompt_variant,
    resolve_understanding_prompt_version,
)

_VALID = json.dumps(
    {
        "schema_version": "3.0",
        "caption": "两人在海边沙滩上放风筝。",
        "scenes": [{"concept": "海边", "confidence": 0.96}],
        "objects": [{"id": "o1", "concept": "人物", "kind": "person"}, {"id": "o2", "concept": "风筝"}],
        "activities": [
            {"id": "a1", "concept": "放风筝", "participants": ["o1"], "objects": ["o2"], "confidence": 0.9}
        ],
        "relations": [{"subject": "o1", "predicate": "操控", "object": "o2"}],
        "people": {"visible_count": 1, "count_status": "observed"},
        "ocr": {"status": "not_detected", "items": []},
    },
    ensure_ascii=False,
)


# ── Prompt V3 ────────────────────────────────────────────────────────────────


class VisionPromptV3Test(unittest.TestCase):
    def test_both_variants_exist_and_share_one_contract(self) -> None:
        self.assertEqual(UNDERSTANDING_PROMPT_VARIANTS, (PROMPT_VARIANT_STANDARD, PROMPT_VARIANT_COMPACT))
        standard = build_understanding_system_prompt(PROMPT_VARIANT_STANDARD)
        compact = build_understanding_system_prompt(PROMPT_VARIANT_COMPACT)

        # Standard injects the real JSON Schema; Compact a generated skeleton.
        self.assertIn(contract_schema_text(), standard)
        self.assertIn(contract_shape_text(), compact)
        self.assertNotIn(contract_schema_text(), compact)

        # Both carry the same contract rules.
        for text in (standard, compact):
            self.assertIn("observed", text)
            self.assertIn("inferred", text)
            self.assertIn("uncertain", text)
            self.assertIn("not_detected", text)
            self.assertIn("not_analyzed", text)
            self.assertIn("null", text)
            self.assertIn("不要根据人物外貌猜测真实姓名或身份", text)
            self.assertIn("relations.subject", text)
            self.assertIn("participants", text)
            self.assertIn("第一个字符必须是 {", text)

    def test_compact_prompt_is_substantially_shorter_than_standard(self) -> None:
        standard = build_understanding_system_prompt(PROMPT_VARIANT_STANDARD)
        compact = build_understanding_system_prompt(PROMPT_VARIANT_COMPACT)

        self.assertLess(len(compact), len(standard) * 0.45)

    def test_compact_shape_covers_the_contract_fields(self) -> None:
        """The Compact skeleton must name every field of the real contract."""
        schema = contract_json_schema()
        model_fields = set(schema["properties"])
        shape = json.loads(contract_shape_text())

        self.assertEqual(set(shape), model_fields)
        # Nested evidence shapes mention the contract's nested properties.
        for definition in ("SceneEvidence", "ObjectEvidence", "ActivityEvidence", "RelationEvidence", "PeopleInfo", "OCRInfo"):
            self.assertIn(definition, schema["$defs"])
        self.assertEqual(
            set(shape["objects"][0]) - {"confidence", "status"},
            {"id", "concept", "kind", "description", "attributes", "region"},
        )
        self.assertEqual(
            set(schema["$defs"]["ObjectEvidence"]["properties"]),
            set(shape["objects"][0]),
        )
        self.assertEqual(
            set(schema["$defs"]["ActivityEvidence"]["properties"]),
            set(shape["activities"][0]),
        )
        self.assertEqual(
            set(schema["$defs"]["RelationEvidence"]["properties"]),
            set(shape["relations"][0]),
        )
        self.assertEqual(
            set(schema["$defs"]["PeopleInfo"]["properties"]),
            set(shape["people"]),
        )
        self.assertEqual(
            set(schema["$defs"]["OCRInfo"]["properties"]),
            set(shape["ocr"]),
        )
        self.assertEqual(
            set(schema["$defs"]["Region"]["properties"]),
            set(shape["objects"][0]["region"]),
        )

    def test_prompts_never_leak_non_visual_facts(self) -> None:
        for variant in UNDERSTANDING_PROMPT_VARIANTS:
            system_text = build_understanding_system_prompt(variant)
            user_text = build_understanding_user_prompt()
            self.assertNotIn("{{filename}}", system_text + user_text)
            self.assertNotIn("{{taken_at}}", system_text + user_text)
            self.assertNotIn("{{gps_text}}", system_text + user_text)
            self.assertNotIn("{{exif_json}}", system_text + user_text)

    def test_custom_instructions_cannot_reintroduce_template_variables(self) -> None:
        system_text = build_understanding_system_prompt(
            custom_instructions="文件名 {{filename}} 拍摄于 {{taken_at}}，位置 {{gps_text}}。"
        )

        self.assertIn("项目补充要求", system_text)
        self.assertNotIn("{{", system_text)
        self.assertNotIn("taken_at", system_text)

    def test_unknown_variant_is_rejected(self) -> None:
        self.assertEqual(resolve_prompt_variant(None), PROMPT_VARIANT_STANDARD)
        self.assertEqual(resolve_prompt_variant(" Compact "), PROMPT_VARIANT_COMPACT)
        with self.assertRaises(UnknownPromptVariantError):
            build_understanding_system_prompt("turbo")

    def test_prompt_version_tracks_variant_schema_and_template(self) -> None:
        base = resolve_understanding_prompt_version(PROMPT_VARIANT_STANDARD)
        self.assertTrue(base.startswith(UNDERSTANDING_PROMPT_VERSION))
        self.assertIn(PROMPT_VARIANT_STANDARD, base)
        self.assertNotEqual(base, resolve_understanding_prompt_version(PROMPT_VARIANT_COMPACT))
        self.assertNotEqual(base, resolve_understanding_prompt_version(PROMPT_VARIANT_STANDARD, template_id=7, template_version=2))
        self.assertEqual(base, resolve_understanding_prompt_version(PROMPT_VARIANT_STANDARD))
        self.assertEqual(TASK_PHOTO_UNDERSTANDING_V3, "photo_understanding_v3")

    def test_min_output_budget_is_explicit_per_variant(self) -> None:
        self.assertGreaterEqual(prompts.UNDERSTANDING_MIN_MAX_TOKENS[PROMPT_VARIANT_STANDARD], 2048)
        self.assertGreaterEqual(prompts.UNDERSTANDING_MIN_MAX_TOKENS[PROMPT_VARIANT_COMPACT], 1024)

    def test_retry_prompt_explains_the_failure(self) -> None:
        text = build_understanding_retry_user_prompt(error_summary="people.visible_count: Field required")

        self.assertIn("people.visible_count: Field required", text)
        self.assertIn("null", text)


# ── Strict parsing ───────────────────────────────────────────────────────────


class StrictUnderstandingParsingTest(unittest.TestCase):
    def test_direct_json_is_accepted(self) -> None:
        payload = parse_photo_understanding(_VALID)

        self.assertEqual(payload.caption, "两人在海边沙滩上放风筝。")
        self.assertEqual(payload.activities[0].participants, ["o1"])

    def test_fenced_complete_json_is_accepted(self) -> None:
        fenced = "```json\n" + _VALID + "\n```"
        self.assertEqual(parse_photo_understanding(fenced).caption, parse_photo_understanding(_VALID).caption)

    def test_complete_json_inside_prose_is_extracted(self) -> None:
        wrapped = "好的，以下是分析结果：\n" + _VALID + "\n以上。"
        self.assertEqual(parse_photo_understanding(wrapped).scenes[0].concept, "海边")

    def test_truncated_json_is_rejected_never_recovered(self) -> None:
        truncated = _VALID[:-40]  # cuts inside the payload, no closing brace
        with self.assertRaises(UnderstandingParseError) as raised:
            parse_photo_understanding(truncated)
        self.assertEqual(raised.exception.code, "json_truncated")

    def test_plain_text_is_rejected_never_turned_into_defaults(self) -> None:
        with self.assertRaises(UnderstandingParseError) as raised:
            parse_photo_understanding("两个人在户外活动，夜晚，划船。人数：2")
        self.assertEqual(raised.exception.code, "json_not_found")

    def test_empty_output_is_rejected(self) -> None:
        with self.assertRaises(UnderstandingParseError) as raised:
            parse_photo_understanding("   ")
        self.assertEqual(raised.exception.code, "empty_output")

    def test_schema_violation_is_rejected_with_summary(self) -> None:
        raw = json.dumps({"caption": "x", "activities": [{"concept": "放风筝", "participants": ["o7"]}]})
        with self.assertRaises(UnderstandingParseError) as raised:
            parse_photo_understanding(raw)
        self.assertEqual(raised.exception.code, "schema_invalid")
        self.assertIn("participants", str(raised.exception))

    def test_unknown_people_count_written_as_string_zero_is_not_silently_accepted(self) -> None:
        # A count of 0 is valid only as an explicit observation; "unknown" → null.
        raw = json.dumps({"caption": "x", "people": {"visible_count": "unknown", "count_status": "uncertain"}})
        self.assertIsNone(parse_photo_understanding(raw).people.visible_count)
        raw_zero = json.dumps({"caption": "x", "people": {"visible_count": 0, "count_status": "observed"}})
        self.assertEqual(parse_photo_understanding(raw_zero).people.visible_count, 0)

    def test_identity_guess_is_a_parse_error(self) -> None:
        raw = json.dumps({"caption": "x", "objects": [{"id": "o1", "concept": "人物", "name": "爸爸"}]})
        with self.assertRaises(UnderstandingParseError) as raised:
            parse_photo_understanding(raw)
        self.assertEqual(raised.exception.code, "identity_guess")

    def test_multiple_json_objects_are_rejected(self) -> None:
        with self.assertRaises(UnderstandingParseError) as raised:
            parse_photo_understanding(_VALID + "\n" + _VALID)
        self.assertEqual(raised.exception.code, "multiple_json_objects")

    def test_parse_error_is_a_value_error_for_existing_retry_handling(self) -> None:
        self.assertTrue(issubclass(UnderstandingParseError, ValueError))
        self.assertTrue(issubclass(ValidationError, ValueError))


if __name__ == "__main__":
    unittest.main()
