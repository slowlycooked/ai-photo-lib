"""Adaptive V3 output budgets must stay bounded and schema-compatible."""

from __future__ import annotations

import json

from app.photo_understanding.pipeline import understand_photo
from app.photo_understanding.prompts import resolve_understanding_token_budget

_PAYLOAD = {
    "schema_version": "3.0",
    "caption": "海边放风筝",
    "scenes": [{"concept": "海边", "confidence": 0.9}],
    "objects": [{"id": "o1", "concept": "人物", "kind": "person"}, {"id": "o2", "concept": "风筝"}],
    "activities": [{"id": "a1", "concept": "放风筝", "participants": ["o1"], "objects": ["o2"], "confidence": 0.9}],
    "relations": [{"subject": "o1", "predicate": "操控", "object": "o2"}],
    "people": {"visible_count": None, "count_status": "uncertain"},
    "ocr": {"status": "not_detected", "items": []},
}


class FakeVLM:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, image_path, **kwargs):
        self.calls.append(kwargs)
        return self.outputs.pop(0)


def test_token_budget_uses_the_project_value_when_already_higher() -> None:
    assert resolve_understanding_token_budget("standard", max_tokens=8192) == (8192, 8192)
    assert resolve_understanding_token_budget("compact", max_tokens=1024) == (1024, 4096)


def test_truncated_json_gets_one_higher_budget_retry(tmp_path) -> None:
    image = tmp_path / "input.jpg"
    image.write_bytes(b"jpeg")
    photo = type("Photo", (), {"file_hash": "hash", "file_size": 4, "file_mtime_ns": 1})
    vlm = FakeVLM([f'{_PAYLOAD["caption"]}{{', json.dumps(_PAYLOAD, ensure_ascii=False)])

    outcome = understand_photo(
        analyze_image_fn=vlm,
        image_path=str(image),
        photo=photo,
        provider="test",
        endpoint_url="http://127.0.0.1:9/v1",
        model_name="test",
        system_text="schema",
        user_text="analyze",
        temperature=0,
        top_p=0.8,
        max_tokens=4096,
        max_retry_tokens=6144,
        variant="standard",
    )

    assert outcome.parse_attempts == 2
    assert [call["max_tokens"] for call in vlm.calls] == [4096, 6144]
    assert [item["max_tokens"] for item in outcome.vlm_attempt_metrics] == [4096, 6144]
    assert outcome.parse_attempt_codes == ("json_truncated",)


def test_schema_error_repairs_without_raising_the_budget(tmp_path) -> None:
    image = tmp_path / "input.jpg"
    image.write_bytes(b"jpeg")
    photo = type("Photo", (), {"file_hash": "hash", "file_size": 4, "file_mtime_ns": 1})
    invalid = json.dumps({**_PAYLOAD, "people": {"visible_count": None, "count_status": "observed"}})
    vlm = FakeVLM([invalid, json.dumps(_PAYLOAD, ensure_ascii=False)])

    outcome = understand_photo(
        analyze_image_fn=vlm,
        image_path=str(image),
        photo=photo,
        provider="test",
        endpoint_url="http://127.0.0.1:9/v1",
        model_name="test",
        system_text="schema",
        user_text="analyze",
        temperature=0,
        top_p=0.8,
        max_tokens=4096,
        max_retry_tokens=6144,
        variant="standard",
    )

    assert outcome.parse_attempts == 2
    assert [call["max_tokens"] for call in vlm.calls] == [4096, 4096]
    assert outcome.parse_attempt_codes == ("schema_invalid",)


def test_total_model_attempts_are_hard_capped(tmp_path) -> None:
    image = tmp_path / "input.jpg"
    image.write_bytes(b"jpeg")
    photo = type("Photo", (), {"file_hash": "hash", "file_size": 4, "file_mtime_ns": 1})
    vlm = FakeVLM(["bad", "bad", "bad"])

    from app.services.vlm_client import VLMRequestError

    try:
        understand_photo(
            analyze_image_fn=vlm,
            image_path=str(image),
            photo=photo,
            provider="test",
            endpoint_url="http://127.0.0.1:9/v1",
            model_name="test",
            system_text="schema",
            user_text="analyze",
            temperature=0,
            top_p=0.8,
            max_tokens=4096,
            max_retry_tokens=6144,
            max_parse_retries=1,
            max_total_vlm_attempts=99,
            variant="standard",
        )
    except VLMRequestError:
        pass
    else:
        raise AssertionError("expected the bounded parse retry to fail")

    assert len(vlm.calls) == 2
