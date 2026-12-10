"""Credential hygiene of the read-only AI model snapshot."""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

import pytest  # noqa: E402

from app.services.ai_model_snapshot_service import (  # noqa: E402
    SOURCE_FALLBACK,
    SOURCE_PROJECT_OVERRIDE,
    SOURCE_SYSTEM_DEFAULT,
    _inherited,
    is_secret_setting_key,
    redact_url,
)


@pytest.mark.parametrize(
    "url, expected",
    [
        ("http://127.0.0.1:8082/v1/chat/completions", "http://127.0.0.1:8082/v1/chat/completions"),
        # user-info, query and fragment are the three places a key travels in
        ("http://user:secret@host/v1", "http://***@host/v1"),
        ("https://host/v1?api_key=abc", "https://host/v1"),
        ("https://host/v1#token=abc", "https://host/v1"),
        ("", None),
        (None, None),
        ("llama-server", "llama-server"),
        ("not a url with api_key=inside", "***"),
    ],
)
def test_redact_url(url, expected) -> None:
    assert redact_url(url) == expected


def test_redact_url_is_idempotent() -> None:
    once = redact_url("http://user:secret@host/v1?key=value")
    assert redact_url(once) == once


@pytest.mark.parametrize(
    "key, secret",
    [
        ("query_planner_api_key", True),
        ("embedding_api_key", True),
        ("Authorization", True),
        ("access_token", True),
        ("max_tokens", False),
        ("keyword_top_k", False),
    ],
)
def test_is_secret_setting_key(key, secret) -> None:
    assert is_secret_setting_key(key) is secret


def test_inherited_keeps_real_zero_and_false_as_project_values() -> None:
    # 0 equal to the default is inherited, 0 different from the default is an
    # override, and neither is mistaken for "not provided".
    assert _inherited(stored=0, default=0) == (0, SOURCE_SYSTEM_DEFAULT, "与全局默认一致")
    assert _inherited(stored=0, default=0.1)[:2] == (0, SOURCE_PROJECT_OVERRIDE)
    assert _inherited(stored=False, default=True)[:2] == (False, SOURCE_PROJECT_OVERRIDE)
    assert _inherited(stored=False, default=False)[:2] == (False, SOURCE_SYSTEM_DEFAULT)


def test_inherited_reports_fallback_and_missing_values() -> None:
    value, source, detail = _inherited(stored="   ", default="env-model")
    assert (value, source) == ("env-model", SOURCE_FALLBACK)
    assert "回退" in detail

    assert _inherited(stored="", default="") == (None, None, "项目和全局默认值都未提供")
    # A stored value with no default behind it is still the project's value.
    assert _inherited(stored="mine", default=None)[:2] == ("mine", SOURCE_PROJECT_OVERRIDE)
