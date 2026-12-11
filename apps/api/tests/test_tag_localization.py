from __future__ import annotations

from app.services.tag_localization import (  # noqa: E402
    expand_place_aliases,
    expand_term_aliases,
    script_variants,
    to_chinese_tag,
)


def test_to_chinese_tag_prefers_chinese_canonical_value() -> None:
    assert to_chinese_tag("boating") == "划船"
    assert to_chinese_tag("night") == "夜晚"
    assert to_chinese_tag("outdoor") == "户外"


def test_expand_term_aliases_contains_cross_language_aliases() -> None:
    aliases = expand_term_aliases("划船")
    assert "划船" in aliases
    assert "boating" in aliases

    aliases = expand_term_aliases("boating")
    assert "划船" in aliases
    assert "boating" in aliases


def test_expand_term_aliases_supports_family_and_zoo_terms() -> None:
    family_aliases = expand_term_aliases("爸爸")
    assert "爸爸" in family_aliases
    assert "father" in family_aliases
    assert "dad" in family_aliases

    zoo_aliases = expand_term_aliases("动物园")
    assert "动物园" in zoo_aliases
    assert "zoo" in zoo_aliases


def test_expand_term_aliases_includes_place_script_and_language_variants() -> None:
    aliases = expand_term_aliases("台湾")
    assert "台湾" in aliases
    assert "臺灣" in aliases
    assert "Taiwan" in aliases


def test_expand_term_aliases_works_from_traditional_query() -> None:
    aliases = expand_term_aliases("臺灣")
    assert "臺灣" in aliases
    assert "台湾" in aliases


def test_expand_place_aliases_reverse_matches_simplified_query() -> None:
    aliases = expand_place_aliases("台湾")
    assert "臺灣" in aliases
    assert "Taiwan" in aliases

    reverse = expand_place_aliases("臺灣")
    assert "台湾" in reverse


def test_expand_place_aliases_falls_back_to_script_variants_for_unknown_places() -> None:
    aliases = expand_place_aliases("垦丁")
    assert "垦丁" in aliases


def test_script_variants_cover_mixed_script_terms() -> None:
    variants = script_variants("台灣")
    assert "台灣" in variants
    assert "臺灣" in variants
    assert "台湾" in variants


def test_non_location_terms_without_script_difference_are_unchanged() -> None:
    assert expand_term_aliases("夜市") == ["夜市"]


def test_to_chinese_tag_is_not_affected_by_location_groups() -> None:
    # Ingestion canonicalization intentionally stays untouched: query-side
    # expansion handles the script/language variants.
    assert to_chinese_tag("臺灣") == "臺灣"
    assert to_chinese_tag("Taiwan") == "Taiwan"
