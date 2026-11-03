from __future__ import annotations

import os
import unittest
from collections import namedtuple
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Required before importing app.config.Settings at module import time.
os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.services.search.fusion import rrf_merge  # noqa: E402
from app.services.query_understanding_service import SearchQueryPlan  # noqa: E402
from app.services.search.people_query_resolver import (  # noqa: E402
    PeopleQueryResolution,
    ResolvedPersonRef,
)
from app.services.search.people_recall import PeopleRecallResult  # noqa: E402
from app.services.search.result_cache import _SEARCH_RESULT_CACHE  # noqa: E402
from app.services.search.result_hydrator import _sort_candidates  # noqa: E402
from app.services.search.types import (  # noqa: E402
    EffectiveSearchSettings,
    SearchCandidate,
    VectorMatchScores,
)
from app.services.search.settings_resolver import SearchSettingsResolver  # noqa: E402
from app.services.embedding_client import EmbeddingRequestError  # noqa: E402
from app.services.search.app_service import search_photos  # noqa: E402
from app.services.search.app_service import _core_facet_passes  # noqa: E402
from app.services.search.keyword_recall import _score_result  # noqa: E402
from app.services.search.post_fusion_pipeline import apply_post_fusion_pipeline  # noqa: E402


def _default_settings() -> EffectiveSearchSettings:
    return SearchSettingsResolver.defaults()


class RRFMergeTest(unittest.TestCase):
    def test_default_settings_match_project_search_settings_defaults(self) -> None:
        settings = _default_settings()
        self.assertFalse(settings.enable_semantic_tag_boost)
        self.assertEqual(settings.search_result_cache_ttl_seconds, 600)

    def test_deduplicates_photo_ids(self) -> None:
        keyword = [
            SearchCandidate(photo_id=1, keyword_score=0.9),
            SearchCandidate(photo_id=2, keyword_score=0.8),
        ]
        vector = {
            2: VectorMatchScores(total_score=0.95),
            3: VectorMatchScores(total_score=0.75),
        }

        merged = rrf_merge(keyword, vector, _default_settings())
        ids = [item.photo_id for item in merged]

        self.assertEqual(sorted(ids), [1, 2, 3])
        self.assertGreater(merged[0].final_score, 0)

    def test_empty_keyword_returns_vector_only(self) -> None:
        vector = {5: VectorMatchScores(total_score=0.8)}
        merged = rrf_merge([], vector, _default_settings())
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].photo_id, 5)

    def test_empty_vector_returns_keyword_only(self) -> None:
        keyword = [SearchCandidate(photo_id=7, keyword_score=0.6)]
        merged = rrf_merge(keyword, {}, _default_settings())
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].photo_id, 7)

    def test_preserves_auxiliary_keyword_stream_source(self) -> None:
        keyword = [
            SearchCandidate(
                photo_id=7,
                keyword_score=0.6,
                match_source=["concept"],
            )
        ]

        merged = rrf_merge(keyword, {}, _default_settings())

        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].photo_id, 7)
        self.assertEqual(merged[0].match_source, ["concept"])

    def test_both_empty_returns_empty(self) -> None:
        merged = rrf_merge([], {}, _default_settings())
        self.assertEqual(merged, [])

    def test_v2_does_not_apply_legacy_entity_object_vector_thresholds(self) -> None:
        settings = replace(
            _default_settings(),
            enable_evidence_filter=False,
            min_display_evidence_level="F",
            entity_object_vector_only_min_score=0.95,
            entity_object_tag_min_score=0.95,
            entity_object_caption_min_score=0.95,
        )
        plan = SearchQueryPlan(
            original_query="动物",
            normalized_query="动物",
            semantic_query_text="动物",
            intent="semantic_photo_search",
            recommended_profile="entity_object",
            planner_contract_version="2",
            query_constraints={
                "requires_visual_evidence": True,
                "allow_weak_only_match": True,
                "min_evidence_level": "F",
            },
        )
        candidate = SearchCandidate(
            photo_id=1,
            vector_score=0.6,
            final_score=0.6,
            vector_explain={"tag": 0.2, "caption": 0.2},
        )

        result = apply_post_fusion_pipeline(
            MagicMock(),
            [candidate],
            query_plan=plan,
            settings=settings,
            project_id=None,
        )

        self.assertEqual([item.photo_id for item in result.candidates], [1])
        self.assertEqual(result.vector_only_rejected_count, 0)

    def test_people_stream_participates_in_rrf(self) -> None:
        keyword = [SearchCandidate(photo_id=1, keyword_score=0.8)]
        vector = {2: VectorMatchScores(total_score=0.9)}
        people = [
            SearchCandidate(
                photo_id=3,
                people_score=1.0,
                people_explain={"matched_people": [{"person_id": 101}]},
            )
        ]

        merged = rrf_merge(keyword, vector, _default_settings(), people_results=people)
        ids = {item.photo_id for item in merged}
        self.assertEqual(ids, {1, 2, 3})

    def test_person_scene_conjunction_outranks_people_only(self) -> None:
        # "爸爸在海边": photo 2 is dad (people_rank 500, weak face evidence) on a
        # beach (vector_rank 1); photo 1 is a dad close-up (people_rank 1) with
        # no scene evidence. The conjunctive match must win despite the much
        # better people rank of the people-only photo.
        vector = {2: VectorMatchScores(total_score=0.55)}
        people = [SearchCandidate(photo_id=1, people_score=2.8)]
        people.extend(
            SearchCandidate(photo_id=10_000 + i, people_score=0.9)
            for i in range(498)
        )
        people.append(SearchCandidate(photo_id=2, people_score=0.5))

        merged = rrf_merge([], vector, _default_settings(), people_results=people)

        self.assertEqual(merged[0].photo_id, 2)
        self.assertIn("people_scene", merged[0].match_source)

    def test_person_scene_conjunction_orders_by_scene_rank(self) -> None:
        # Within the person∩scene intersection the scene (vector) rank should
        # dominate ordering, even when the people scores are inverted.
        vector = {
            10: VectorMatchScores(total_score=0.60),  # vector rank 2
            11: VectorMatchScores(total_score=0.70),  # vector rank 1
        }
        people = [
            SearchCandidate(photo_id=10, people_score=2.0),
            SearchCandidate(photo_id=11, people_score=0.1),
        ]

        merged = rrf_merge([], vector, _default_settings(), people_results=people)

        self.assertEqual([item.photo_id for item in merged], [11, 10])

    def test_person_scene_conjunction_beats_people_plus_keyword(self) -> None:
        # Strongest possible people+keyword (exact "爸爸" tag) indoor photo must
        # still rank below a conjunction candidate with a deep people rank.
        keyword = [SearchCandidate(photo_id=1, keyword_score=1.0, hit_tiers={"exact"})]
        vector = {2: VectorMatchScores(total_score=0.50)}
        people = [SearchCandidate(photo_id=1, people_score=2.8)]
        people.extend(
            SearchCandidate(photo_id=20_000 + i, people_score=0.9)
            for i in range(999)
        )
        people.append(SearchCandidate(photo_id=2, people_score=0.5))

        merged = rrf_merge(keyword, vector, _default_settings(), people_results=people)

        self.assertEqual(merged[0].photo_id, 2)

    def test_people_only_query_keeps_people_order_without_vector(self) -> None:
        # Pure person query ("爸爸") has no scene stream: no conjunction term
        # is applied and ordering stays driven by the people stream.
        people = [
            SearchCandidate(photo_id=5, people_score=2.0),
            SearchCandidate(photo_id=6, people_score=1.0),
        ]

        merged = rrf_merge([], {}, _default_settings(), people_results=people)

        self.assertEqual([item.photo_id for item in merged], [5, 6])
        self.assertNotIn("people_scene", merged[0].match_source)

    def test_explicit_time_sort_reorders_candidates_before_pagination(self) -> None:
        db = MagicMock()
        query = MagicMock()
        db.query.return_value = query
        query.filter.return_value = query
        query.all.return_value = [
            (1, datetime(2024, 1, 1, tzinfo=timezone.utc), datetime(2024, 1, 2, tzinfo=timezone.utc)),
            (2, datetime(2025, 1, 1, tzinfo=timezone.utc), datetime(2025, 1, 2, tzinfo=timezone.utc)),
            (3, None, datetime(2026, 1, 2, tzinfo=timezone.utc)),
        ]
        candidates = [
            SearchCandidate(photo_id=1, final_score=0.9),
            SearchCandidate(photo_id=2, final_score=0.3),
            SearchCandidate(photo_id=3, final_score=0.8),
        ]

        ordered = _sort_candidates(
            db,
            candidates,
            project_id=7,
            mode="hybrid",
            sort_specs=[{"field": "taken_at", "order": "desc"}],
        )

        self.assertEqual([candidate.photo_id for candidate in ordered], [2, 1, 3])


class VectorRecallServiceTest(unittest.TestCase):
    def _make_db_stub(self, photo_id: int = 11, similarity: float = 0.88):
        Row = namedtuple("Row", ["photo_id", "similarity"])
        rows = [Row(photo_id=photo_id, similarity=similarity)]

        db = MagicMock()
        result = MagicMock()
        result.fetchall.return_value = rows
        result.scalar.return_value = 0
        db.execute.return_value = result
        db.query.return_value.filter.return_value.first.return_value = None
        return db

    def test_uses_project_filter(self) -> None:
        from app.services.search.vector_recall import VectorRecallService

        db = self._make_db_stub()
        settings = _default_settings()
        svc = VectorRecallService(db, settings)

        with patch(
            "app.services.search.vector_recall.resolve_embedding_settings_strict",
            return_value={
                "endpoint_url": "http://127.0.0.1:18083/v1",
                "api_key": "sk-local",
                "model_name": "test-embed",
                "embedding_dimension": 1024,
                "timeout_seconds": 30,
                "input_prefix_query": None,
            },
        ), patch(
            "app.services.search.vector_recall.embed_text",
            return_value=[0.1] * 1024,
        ), patch(
            "app.services.search.vector_recall._vector_field_search",
            return_value=({11: 0.9}, 0),
        ) as field_search:
            scores, _model, _reason, _stale = svc.search(
                query="cloud hiking",
                normalized_query="cloud hiking",
                is_ocr_query=False,
                project_id=7,
                folder_photo_subquery=None,
                limit=5,
            )

        self.assertIsInstance(scores.get(11), VectorMatchScores)

    def test_query_prefix_is_applied_before_embedding(self) -> None:
        from app.services.search.vector_recall import VectorRecallService

        db = self._make_db_stub()
        settings = _default_settings()
        svc = VectorRecallService(db, settings)

        with patch(
            "app.services.search.vector_recall.resolve_embedding_settings_strict",
            return_value={
                "endpoint_url": "http://127.0.0.1:18083/v1",
                "api_key": "sk-local",
                "model_name": "Qwen3-Embedding-0.6B",
                "embedding_dimension": 1024,
                "timeout_seconds": 30,
                "input_prefix_query": "Represent this search query for retrieving relevant photo descriptions",
            },
        ), patch(
            "app.services.search.vector_recall.embed_text",
            return_value=[0.1] * 1024,
        ) as embed_text_mock, patch(
            "app.services.search.vector_recall._vector_field_search",
            return_value=({}, 0),
        ):
            svc.search(
                query="室内",
                normalized_query="室内 家具",
                semantic_query_text="查找与室内场景相关的照片。重点匹配家具和房间。",
                is_ocr_query=False,
                project_id=7,
                folder_photo_subquery=None,
                limit=5,
            )

        embed_input = embed_text_mock.call_args.args[0]
        assert embed_input.startswith(
            "Represent this search query for retrieving relevant photo descriptions\n"
        )
        assert embed_input.endswith("查找与室内场景相关的照片。重点匹配家具和房间。")

    def test_animal_semantic_query_text_is_preferred_for_embedding(self) -> None:
        from app.services.search.vector_recall import VectorRecallService

        db = self._make_db_stub()
        settings = _default_settings()
        svc = VectorRecallService(db, settings)

        with patch(
            "app.services.search.vector_recall.resolve_embedding_settings_strict",
            return_value={
                "endpoint_url": "http://127.0.0.1:18083/v1",
                "api_key": "sk-local",
                "model_name": "test-embed",
                "embedding_dimension": 1024,
                "timeout_seconds": 30,
                "input_prefix_query": None,
            },
        ), patch(
            "app.services.search.vector_recall.embed_text",
            return_value=[0.1] * 1024,
        ) as embed_text_mock, patch(
            "app.services.search.vector_recall._vector_field_search",
            return_value=({}, 0),
        ):
            svc.search(
                query="动物",
                normalized_query="动物 猫 狗 鸟",
                semantic_query_text="查找包含动物主体的照片，包括猫、狗、鸟。重点匹配 object_tags。",
                is_ocr_query=False,
                project_id=7,
                folder_photo_subquery=None,
                limit=5,
            )

        self.assertTrue(
            embed_text_mock.call_args.args[0].endswith(
                "查找包含动物主体的照片，包括猫、狗、鸟。重点匹配 object_tags。"
            )
        )

    def test_filters_low_similarity_results(self) -> None:
        from app.services.search.vector_recall import VectorRecallService

        db = self._make_db_stub()
        settings = _default_settings()
        svc = VectorRecallService(db, settings)

        with patch(
            "app.services.search.vector_recall.resolve_embedding_settings_strict",
            return_value={
                "endpoint_url": "http://127.0.0.1:18083/v1",
                "api_key": "sk-local",
                "model_name": "test-embed",
                "embedding_dimension": 1024,
                "timeout_seconds": 30,
                "input_prefix_query": None,
            },
        ), patch(
            "app.services.search.vector_recall.embed_text",
            return_value=[0.1] * 1024,
        ), patch(
            "app.services.search.vector_recall._vector_field_search",
            return_value=({11: 0.01}, 0),
        ):
            scores, _m, _r, _stale = svc.search(
                query="weak",
                normalized_query="weak",
                is_ocr_query=False,
                project_id=7,
                folder_photo_subquery=None,
                limit=5,
            )

        # 0.01 is well below default vector_min_score; should be filtered out
        self.assertEqual(scores, {})

    def test_entity_object_profile_uses_field_specific_top_k(self) -> None:
        from app.services.search.vector_recall import VectorRecallService

        db = self._make_db_stub()
        settings = _default_settings()
        svc = VectorRecallService(db, settings)

        with patch(
            "app.services.search.vector_recall.resolve_embedding_settings_strict",
            return_value={
                "endpoint_url": "http://127.0.0.1:18083/v1",
                "api_key": "sk-local",
                "model_name": "test-embed",
                "embedding_dimension": 1024,
                "timeout_seconds": 30,
                "input_prefix_query": None,
            },
        ), patch(
            "app.services.search.vector_recall.embed_text",
            return_value=[0.1] * 1024,
        ), patch(
            "app.services.search.vector_recall._vector_field_search",
            return_value=({}, 0),
        ) as field_search:
            svc.search(
                query="动物",
                normalized_query="动物",
                semantic_query_text="查找包含动物主体的照片",
                is_ocr_query=False,
                query_intent="animal_search",
                recommended_profile="entity_object",
                project_id=7,
                folder_photo_subquery=None,
                limit=50,
            )

        limits = [call.kwargs["limit"] for call in field_search.call_args_list]
        self.assertEqual(limits, [15, 25, 30, 5])

    def test_vector_field_search_supports_labeled_similarity_expression(self) -> None:
        from app.services.search.vector_recall import _vector_field_search

        rows = [(11, 0.88)]

        class _QueryStub:
            def __init__(self, rows_data=None, stale_count: int = 0):
                self._rows_data = rows_data or []
                self._stale_count = stale_count

            def filter(self, *args, **kwargs):
                return self

            def with_entities(self, *args, **kwargs):
                return self

            def params(self, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return self

            def limit(self, *args, **kwargs):
                return self

            def all(self):
                return self._rows_data

            def count(self):
                return self._stale_count

        base_query = _QueryStub(rows_data=rows)
        stale_query = _QueryStub(stale_count=2)

        db = MagicMock()
        db.query.side_effect = [base_query, stale_query]

        scores, stale = _vector_field_search(
            db,
            project_id=1,
            query_vector_literal="[0.1,0.2]",
            field_name="content_embedding",
            folder_photo_subquery=None,
            constrained_photo_ids=None,
            limit=5,
            embedding_model="Qwen3-Embedding-0.6B",
            embedding_dimension=1024,
            embedding_input_version="photo_semantic_qwen3_v2",
        )

        self.assertEqual(scores, {11: 0.88})
        self.assertEqual(stale, 2)


class SearchPhotosTest(unittest.TestCase):
    """Integration-style tests for app_service.search_photos fallback/debug."""

    def setUp(self) -> None:
        _SEARCH_RESULT_CACHE.clear_project(1)

    def _settings(self, **overrides) -> EffectiveSearchSettings:
        return replace(
            _default_settings(),
            query_planner_enabled=False,
            query_planner_planner_version="llm_query_planner_v1",
            legacy_concept_recall_enabled=True,
            search_result_cache_ttl_seconds=0,
            **overrides,
        )

    def _db(self) -> MagicMock:
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None
        return db

    def _make_candidate(self, photo_id: int = 9, score: float = 0.7) -> SearchCandidate:
        return SearchCandidate(photo_id=photo_id, keyword_score=score, final_score=score)

    @staticmethod
    def _hydrate_candidate_ids(_db, candidates, **_kwargs):
        return (
            len(candidates),
            [
                {"photo_id": candidate.photo_id, "score": candidate.final_score}
                for candidate in candidates
            ],
        )

    def test_v2_people_location_activity_hard_constraints_rank_fixture_a_first(self) -> None:
        settings = replace(
            _default_settings(),
            search_result_cache_ttl_seconds=0,
            enable_evidence_filter=False,
            min_display_evidence_level="F",
        )
        plan = SearchQueryPlan(
            original_query="去年张家口和老王一起滑雪",
            normalized_query="去年张家口和老王一起滑雪",
            semantic_query_text="滑雪",
            expanded_terms=["滑雪"],
            intent="semantic_photo_search",
            metadata_filters={
                "date_from": "2025-01-01",
                "date_to": "2026-01-01",
                "place_terms": ["张家口"],
                "metadata_only": False,
            },
            query_constraints={
                "requires_visual_evidence": True,
                "allow_weak_only_match": True,
                "min_evidence_level": "F",
            },
            planner_contract_version="2",
            planner_filters={
                "time_ranges": [{"start": "2025-01-01", "end": "2026-01-01"}],
                "locations": [{"name": "张家口", "required": True}],
                "people": [{"name": "老王", "required": True}],
            },
            lexical_plan={"required": [], "preferred": ["滑雪"], "excluded": []},
            semantic_plan={"concepts": ["滑雪"], "queries": ["滑雪"]},
            visual_plan={"objects": [], "scenes": [], "activities": ["滑雪"], "attributes": []},
        )
        resolution = PeopleQueryResolution(
            query=plan.original_query,
            residual_query="滑雪",
            people_filter_mode="any",
            matched_people=[
                ResolvedPersonRef(
                    person_id=101,
                    display_name="老王",
                    normalized_name="老王",
                    matched_term="老王",
                )
            ],
        )
        people_candidates = [
            SearchCandidate(photo_id=1, people_score=1.0),  # A: 老王/张家口/滑雪
            SearchCandidate(photo_id=4, people_score=0.9),  # D: 老王/张家口/吃饭
        ]

        def keyword_recall(_service, _plan, **kwargs):
            self.assertEqual(kwargs["constrained_photo_ids"], {1, 4})
            return [
                SearchCandidate(photo_id=1, keyword_score=0.95, match_source=["keyword"]),
                SearchCandidate(photo_id=4, keyword_score=0.15, match_source=["keyword"]),
            ]

        def vector_recall(_service, **kwargs):
            self.assertEqual(kwargs["constrained_photo_ids"], {1, 4})
            return (
                {
                    1: VectorMatchScores(total_score=0.92, tag_score=0.92),
                    4: VectorMatchScores(total_score=0.30, tag_score=0.30),
                },
                "test-model",
                "",
                0,
            )

        with (
            patch("app.services.search.app_service.SearchSettingsResolver.resolve", return_value=settings),
            patch("app.services.search.app_service.resolve_search_query_plan", return_value=plan),
            patch("app.services.search.app_service.resolve_people_query", return_value=resolution),
            patch("app.services.search.app_service.build_folder_photo_ids_subquery", return_value=None),
            patch("app.services.search.recall_pipeline.MetadataRecallService.resolve_photo_ids", return_value={1, 3, 4}),
            patch(
                "app.services.search.recall_pipeline.PeopleRecallService.recall",
                return_value=PeopleRecallResult(
                    candidates=people_candidates,
                    photo_ids={1, 4},
                    matched_person_ids=[101],
                ),
            ) as people_recall,
            patch("app.services.search.recall_pipeline.KeywordRecallService.search", autospec=True, side_effect=keyword_recall),
            patch("app.services.search.recall_pipeline.VectorRecallService.search", autospec=True, side_effect=vector_recall),
            patch("app.services.search.app_service.build_result_items", side_effect=self._hydrate_candidate_ids),
        ):
            total, items, debug_payload = search_photos(
                db=self._db(),
                query=plan.original_query,
                project_id=1,
                mode="hybrid",
                debug=True,
            )

        self.assertEqual(people_recall.call_args.kwargs["constrained_photo_ids"], {1, 3, 4})
        self.assertEqual(total, 2)
        self.assertEqual([item["photo_id"] for item in items], [1, 4])
        self.assertNotIn(2, [item["photo_id"] for item in items])  # B: wrong location
        self.assertNotIn(3, [item["photo_id"] for item in items])  # C: wrong person
        assert debug_payload is not None
        self.assertEqual(debug_payload["retrieval_queries"]["vector_query_text"], "滑雪")

    def test_v2_shanghai_night_hard_constraint_excludes_beijing(self) -> None:
        settings = replace(
            _default_settings(),
            search_result_cache_ttl_seconds=0,
            enable_evidence_filter=False,
            min_display_evidence_level="F",
        )
        plan = SearchQueryPlan(
            original_query="上海夜景",
            normalized_query="上海夜景",
            semantic_query_text="城市夜景",
            expanded_terms=["夜景"],
            intent="semantic_photo_search",
            metadata_filters={"place_terms": ["上海"], "metadata_only": False},
            query_constraints={
                "requires_visual_evidence": True,
                "allow_weak_only_match": True,
                "min_evidence_level": "F",
            },
            planner_contract_version="2",
            planner_filters={"locations": [{"name": "上海", "required": True}]},
            lexical_plan={"required": [], "preferred": ["夜景"], "excluded": []},
            semantic_plan={"concepts": ["夜景"], "queries": ["城市夜景"]},
            visual_plan={"objects": [], "scenes": ["夜景"], "activities": [], "attributes": []},
        )

        def keyword_recall(_service, _plan, **kwargs):
            self.assertEqual(kwargs["constrained_photo_ids"], {1, 3})
            return [
                SearchCandidate(photo_id=1, keyword_score=0.9, match_source=["keyword"]),
                SearchCandidate(photo_id=3, keyword_score=0.2, match_source=["keyword"]),
            ]

        def vector_recall(_service, **kwargs):
            self.assertEqual(kwargs["constrained_photo_ids"], {1, 3})
            return (
                {
                    1: VectorMatchScores(total_score=0.94, tag_score=0.94),
                    3: VectorMatchScores(total_score=0.35, tag_score=0.35),
                },
                "test-model",
                "",
                0,
            )

        with (
            patch("app.services.search.app_service.SearchSettingsResolver.resolve", return_value=settings),
            patch("app.services.search.app_service.resolve_search_query_plan", return_value=plan),
            patch(
                "app.services.search.app_service.resolve_people_query",
                return_value=PeopleQueryResolution(
                    query=plan.original_query,
                    residual_query="城市夜景",
                    people_filter_mode="none",
                    matched_people=[],
                ),
            ),
            patch("app.services.search.app_service.build_folder_photo_ids_subquery", return_value=None),
            patch("app.services.search.recall_pipeline.MetadataRecallService.resolve_photo_ids", return_value={1, 3}),
            patch("app.services.search.recall_pipeline.KeywordRecallService.search", autospec=True, side_effect=keyword_recall),
            patch("app.services.search.recall_pipeline.VectorRecallService.search", autospec=True, side_effect=vector_recall),
            patch("app.services.search.app_service.build_result_items", side_effect=self._hydrate_candidate_ids),
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query=plan.original_query,
                project_id=1,
                mode="hybrid",
                debug=True,
            )

        self.assertEqual(total, 2)
        self.assertEqual([item["photo_id"] for item in items], [1, 3])
        self.assertNotIn(2, [item["photo_id"] for item in items])  # B: 北京夜景

    def test_hybrid_falls_back_to_keyword_when_vector_fails(self) -> None:
        candidate = self._make_candidate()

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=MagicMock(
                    structured_filters={},
                    expanded_terms=[],
                    support_terms=[],
                    broad_terms=[],
                    dominant_intent="general",
                    query_type="general",
                    is_ocr_query=False,
                    semantic_tag_boost=False,
                ),
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ),
            patch(
                "app.services.search.recall_pipeline.VectorRecallService.search",
                side_effect=EmbeddingRequestError("down"),
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ) as build_items,
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query="hike",
                page=1,
                page_size=20,
                project_id=1,
                mode="hybrid",
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 9)

    def test_face_filters_constrain_recall_candidates(self) -> None:
        candidate = self._make_candidate()

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=SearchQueryPlan(
                    original_query="合照",
                    normalized_query="合照",
                    exact_terms=["合照"],
                    expanded_terms=[],
                    intent="group_photo_search",
                    metadata_filters={},
                ),
            ),
            patch(
                "app.services.search.app_service._resolve_face_filter_photo_ids",
                return_value={9},
            ) as resolve_face_filter,
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ) as keyword_search,
            patch(
                "app.services.search.recall_pipeline.VectorRecallService.search",
                side_effect=EmbeddingRequestError("down"),
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ),
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query="合照",
                page=1,
                page_size=20,
                project_id=1,
                mode="hybrid",
                face_count_min=2,
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 9)
        resolve_face_filter.assert_called_once()
        self.assertEqual(keyword_search.call_args.kwargs["constrained_photo_ids"], {9})

    def test_dynamic_filter_clauses_constrain_all_recall_paths(self) -> None:
        candidate = self._make_candidate(photo_id=9)
        query_plan = SearchQueryPlan(
            original_query="同学合照，人数大于10",
            normalized_query="同学合照",
            semantic_query_text="同学合照",
            exact_terms=["同学", "合照"],
            intent="group_photo_search",
            filter_clauses=[{"field": "people_count", "operator": "gt", "value": 10}],
            sort=[{"field": "taken_at", "order": "desc"}],
        )

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=query_plan,
            ),
            patch(
                "app.services.search.app_service._resolve_structured_filter_photo_ids",
                return_value={9},
            ) as resolve_structured,
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ) as keyword_search,
            patch(
                "app.services.search.recall_pipeline.VectorRecallService.search",
                side_effect=EmbeddingRequestError("down"),
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ) as build_items,
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query=query_plan.original_query,
                project_id=1,
                mode="hybrid",
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 9)
        resolve_structured.assert_called_once()
        self.assertEqual(keyword_search.call_args.kwargs["constrained_photo_ids"], {9})
        self.assertEqual(
            build_items.call_args.kwargs["sort_specs"],
            [{"field": "taken_at", "order": "desc"}],
        )

    def test_vector_fallback_debug_has_error(self) -> None:
        candidate = self._make_candidate()

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=SearchQueryPlan(
                    original_query="合照",
                    normalized_query="合照",
                    exact_terms=["合照"],
                    expanded_terms=["合影", "集体照", "多人"],
                    intent="group_photo_search",
                    core_facets=["people", "group_photo"],
                    concept_terms=["人物", "多人", "合照", "合影", "集体照"],
                    metadata_filters={},
                ),
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ),
            patch(
                "app.services.search.recall_pipeline.VectorRecallService.search",
                side_effect=EmbeddingRequestError("embedding-down"),
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ),
        ):
            _total, _items, debug_payload = search_photos(
                db=self._db(),
                query="合照",
                page=1,
                page_size=20,
                project_id=1,
                mode="hybrid",
                debug=True,
            )

        assert debug_payload is not None
        self.assertIn("embedding-down", debug_payload.get("fallback_reason", ""))
        vector_steps = [step for step in debug_payload.get("trace", []) if step.get("stage") == "vector_recall"]
        self.assertTrue(vector_steps)
        latest = vector_steps[-1]
        self.assertTrue(latest.get("fallback"))
        self.assertIn("embedding-down", str(latest.get("error", "")))
        self.assertIn("embedding_model", latest)
        self.assertIn("stale_embedding_filtered", latest)
        self.assertIn("vector_candidates", latest)

    def test_debug_true_returns_debug_payload(self) -> None:
        candidate = SearchCandidate(
            photo_id=1,
            keyword_score=0.5,
            vector_score=0.6,
            rrf_score=0.07,
            final_score=0.07,
            match_source=["keyword", "vector_tag"],
        )
        item = {
            "photo_id": 1,
            "file_name": "a.jpg",
            "thumbnail_url": "/api/photos/1/thumbnail",
            "updated_at": None,
            "taken_at": None,
            "width": None,
            "height": None,
            "caption": "x",
            "matched_tags": [],
            "score": 0.07,
            "keyword_score": 0.5,
            "vector_score": 0.6,
            "rrf_score": 0.07,
            "match_source": ["keyword", "vector_tag"],
        }
        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=MagicMock(
                    structured_filters={},
                    expanded_terms=[],
                    support_terms=[],
                    broad_terms=[],
                    dominant_intent="general",
                    query_type="general",
                    is_ocr_query=False,
                    semantic_tag_boost=False,
                ),
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ),
            patch(
                "app.services.search.recall_pipeline.VectorRecallService.search",
                return_value=({}, "test-model", "ok", 0),
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [item]),
            ),
        ):
            total, items, debug_payload = search_photos(
                db=self._db(),
                query="cat",
                project_id=1,
                mode="keyword",
                debug=True,
            )

        self.assertEqual(total, 1)
        self.assertIn("keyword_score", items[0])
        self.assertIn("match_source", items[0])
        assert debug_payload is not None
        self.assertIn("query_plan", debug_payload)
        self.assertIn("keyword_candidates", debug_payload)
        self.assertIn("vector_candidates", debug_payload)
        self.assertIn("merged_candidates", debug_payload)
        self.assertIn("filtered_candidates", debug_payload)
        self.assertIn("filtered_out_samples", debug_payload)
        self.assertIn("stale_embedding_filtered", debug_payload)
        self.assertIn("metadata_filter_active", debug_payload)
        self.assertIn("metadata_filter_skipped_reason", debug_payload)
        self.assertIn("metadata_only_allowed", debug_payload)
        self.assertIn("concept_terms", debug_payload)
        self.assertIn("concept_entity_terms", debug_payload)
        self.assertIn("concept_debug", debug_payload)
        self.assertIn("retrieval_queries", debug_payload)
        self.assertIn("timings_ms", debug_payload)
        self.assertEqual(
            set(debug_payload["timings_ms"]),
            {
                "planner_ms",
                "metadata_ms",
                "people_ms",
                "keyword_ms",
                "vector_ms",
                "fusion_ms",
                "evidence_ms",
                "hydration_ms",
                "total_ms",
            },
        )
        result_trace = next(
            event
            for event in reversed(debug_payload["trace"])
            if event.get("stage") == "result"
        )
        self.assertIn("duration_ms", result_trace)
        self.assertIn("total_ms", result_trace)

    def test_keyword_mode_includes_concept_recall_candidates(self) -> None:
        concept_candidate = SearchCandidate(
            photo_id=9,
            keyword_score=0.85,
            final_score=0.85,
            match_source=["concept"],
            keyword_explain={"semantic_concepts": ["动物"]},
            hit_tiers={"strong"},
            term_level_hits={
                "exact": [],
                "strong": ["动物"],
                "support": [],
                "weak": [],
                "negative": [],
            },
        )

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=SearchQueryPlan(
                    original_query="动物",
                    normalized_query="动物 猫 狗",
                    exact_terms=["动物"],
                    expanded_terms=["猫", "狗"],
                    concept_terms=["动物"],
                    metadata_filters={},
                ),
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[],
            ),
            patch(
                "app.services.search.recall_pipeline.ConceptRecallService.search",
                return_value=[concept_candidate],
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.85, "match_source": ["concept"]}]),
            ) as build_items,
        ):
            total, items, debug_payload = search_photos(
                db=self._db(),
                query="动物",
                project_id=1,
                mode="keyword",
                debug=True,
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 9)
        passed_candidates = build_items.call_args.args[1]
        self.assertEqual(len(passed_candidates), 1)
        self.assertEqual(passed_candidates[0].photo_id, 9)
        assert debug_payload is not None
        self.assertEqual(debug_payload.get("concept_candidates"), 1)
        self.assertIn("concept_terms", debug_payload)
        self.assertIn("concept_entity_terms", debug_payload)
        self.assertIn("concept_debug", debug_payload)

    def test_hybrid_people_query_constrains_semantic_and_includes_people_debug(self) -> None:
        people_candidate = SearchCandidate(
            photo_id=2,
            people_score=1.1,
            people_explain={
                "matched_people": [
                    {
                        "person_id": 101,
                        "display_name": "爸爸",
                        "assignment_status": "human_confirmed",
                        "confidence": 0.99,
                        "similarity_score": 0.95,
                        "face_detection_id": 1001,
                    }
                ],
                "people_filter_mode": "any",
            },
        )

        original_plan = SearchQueryPlan(
            original_query="爸爸在海边",
            normalized_query="爸爸在海边",
            exact_terms=["爸爸在海边"],
            metadata_filters={},
        )
        residual_plan = SearchQueryPlan(
            original_query="海边",
            normalized_query="海边",
            exact_terms=["海边"],
            metadata_filters={},
        )

        people_resolution = PeopleQueryResolution(
            query="爸爸在海边",
            residual_query="海边",
            people_filter_mode="any",
            matched_people=[
                ResolvedPersonRef(
                    person_id=101,
                    display_name="爸爸",
                    normalized_name="爸爸",
                    matched_term="爸爸",
                )
            ],
        )

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                side_effect=[original_plan, residual_plan],
            ),
            patch(
                "app.services.search.app_service.resolve_people_query",
                return_value=people_resolution,
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.PeopleRecallService.recall",
                return_value=PeopleRecallResult(
                    candidates=[people_candidate],
                    photo_ids={2},
                    matched_person_ids=[101],
                ),
            ),
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[SearchCandidate(photo_id=2, keyword_score=0.8, final_score=0.8)],
            ) as kw_search_mock,
            patch(
                "app.services.search.recall_pipeline.VectorRecallService.search",
                return_value=({2: VectorMatchScores(total_score=0.7)}, "test-model", "", 0),
            ),
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 2, "score": 0.1}]),
            ),
        ):
            total, items, debug_payload = search_photos(
                db=self._db(),
                query="爸爸在海边",
                page=1,
                page_size=20,
                project_id=1,
                mode="hybrid",
                debug=True,
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 2)
        kw_kwargs = kw_search_mock.call_args.kwargs
        self.assertEqual(kw_kwargs["constrained_photo_ids"], {2})
        self.assertIsNotNone(debug_payload)
        assert debug_payload is not None
        self.assertIn("people_query_plan", debug_payload)
        self.assertIn("people_candidates", debug_payload)
        self.assertIn("people_filter_mode", debug_payload)
        self.assertEqual(debug_payload.get("matched_person_ids"), [101])

    def test_structured_filters_disabled_skips_metadata_filter_path(self) -> None:
        candidate = self._make_candidate(photo_id=9, score=0.7)
        query_plan = SearchQueryPlan(
            original_query="动物",
            normalized_query="动物 猫 狗",
            exact_terms=["动物"],
            expanded_terms=["猫", "狗"],
            intent="animal_search",
            metadata_filters={
                "place_terms": ["动物"],
                "metadata_only": True,
                "matched_metadata_terms": ["动物"],
            },
        )

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(enable_structured_filters=False),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=query_plan,
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.MetadataRecallService",
            ) as metadata_service_cls,
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ) as keyword_search_mock,
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ),
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query="动物",
                page=1,
                page_size=20,
                project_id=1,
                mode="keyword",
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 9)
        metadata_service_cls.assert_not_called()
        self.assertIsNone(keyword_search_mock.call_args.kwargs.get("constrained_photo_ids"))

    def test_temporal_metadata_still_applies_when_structured_filters_disabled(self) -> None:
        candidate = self._make_candidate(photo_id=9, score=0.7)
        query_plan = SearchQueryPlan(
            original_query="去年的照片",
            normalized_query="去年",
            exact_terms=["去年"],
            intent="semantic_photo_search",
            metadata_filters={
                "year": 2025,
                "date_from": "2025-01-01",
                "date_to": "2026-01-01",
                "metadata_only": True,
                "matched_metadata_terms": ["去年"],
            },
        )

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(enable_structured_filters=False),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=query_plan,
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.MetadataRecallService.search",
                return_value=[candidate],
            ) as metadata_only_search_mock,
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ) as keyword_search_mock,
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ),
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query="去年的照片",
                page=1,
                page_size=20,
                project_id=1,
                mode="keyword",
            )

        self.assertEqual(total, 1)
        self.assertIsInstance(items, list)
        metadata_only_search_mock.assert_called_once()
        keyword_search_mock.assert_not_called()

    def test_metadata_only_is_blocked_for_animal_intent(self) -> None:
        candidate = self._make_candidate(photo_id=9, score=0.7)
        query_plan = SearchQueryPlan(
            original_query="动物",
            normalized_query="动物 猫 狗",
            exact_terms=["动物"],
            expanded_terms=["猫", "狗"],
            intent="animal_search",
            metadata_filters={
                "place_terms": ["动物"],
                "metadata_only": True,
                "matched_metadata_terms": ["动物"],
            },
        )

        with (
            patch(
                "app.services.search.app_service.SearchSettingsResolver.resolve",
                return_value=self._settings(enable_structured_filters=True),
            ),
            patch(
                "app.services.search.app_service.understand_query",
                return_value=query_plan,
            ),
            patch(
                "app.services.search.app_service.build_folder_photo_ids_subquery",
                return_value=None,
            ),
            patch(
                "app.services.search.recall_pipeline.MetadataRecallService.search",
                return_value=[],
            ) as metadata_only_search_mock,
            patch(
                "app.services.search.recall_pipeline.MetadataRecallService.resolve_photo_ids",
                return_value={9},
            ) as metadata_resolve_ids_mock,
            patch(
                "app.services.search.recall_pipeline.KeywordRecallService.search",
                return_value=[candidate],
            ) as keyword_search_mock,
            patch(
                "app.services.search.app_service.build_result_items",
                return_value=(1, [{"photo_id": 9, "score": 0.7}]),
            ),
        ):
            total, items, _debug = search_photos(
                db=self._db(),
                query="动物",
                page=1,
                page_size=20,
                project_id=1,
                mode="keyword",
            )

        self.assertEqual(total, 1)
        self.assertEqual(items[0]["photo_id"], 9)
        metadata_only_search_mock.assert_not_called()
        metadata_resolve_ids_mock.assert_called_once()
        self.assertEqual(keyword_search_mock.call_args.kwargs.get("constrained_photo_ids"), {9})


class CoreFacetIndoorTest(unittest.TestCase):
    def test_indoor_query_filters_weak_location_only_match(self) -> None:
        candidate = SearchCandidate(
            photo_id=6,
            keyword_score=0.0414,
            final_score=0.0414,
            evidence_level="A",
            hit_tiers={"exact"},
            keyword_explain={
                "search_keywords": ["室内"],
                "location_clues": ["室内"],
            },
        )
        ai = SimpleNamespace(
            caption="老旧建筑中的窗户和窗幔",
            ocr_text="",
            scene_tags=[],
            object_tags=["窗户", "窗幔"],
            activity_tags=[],
            search_keywords=["室内"],
            location_clues=["室内"],
        )
        plan = SimpleNamespace(
            core_facets=["scene"],
            matched_keys=["室内"],
            exact_terms=["室内"],
            filters={"indoor_outdoor": "indoor"},
        )

        passes, reason = _core_facet_passes(candidate, ai, plan, _default_settings())

        self.assertFalse(passes)
        self.assertEqual(reason, "indoor_weak_tag_only")

    def test_indoor_query_keeps_rich_visual_match(self) -> None:
        candidate = SearchCandidate(
            photo_id=13,
            keyword_score=0.1924,
            final_score=0.1924,
            evidence_level="A",
            hit_tiers={"exact", "strong"},
            keyword_explain={
                "caption": ["室内"],
                "object_tags": ["家具"],
                "search_keywords": ["室内"],
            },
        )
        ai = SimpleNamespace(
            caption="一只猫坐在家具上，看起来像是在室内",
            ocr_text="",
            scene_tags=[],
            object_tags=["家具"],
            activity_tags=[],
            search_keywords=["室内", "家庭生活"],
            location_clues=["室内"],
        )
        plan = SimpleNamespace(
            core_facets=["scene"],
            matched_keys=["室内"],
            exact_terms=["室内"],
            filters={"indoor_outdoor": "indoor"},
        )

        passes, reason = _core_facet_passes(candidate, ai, plan, _default_settings())

        self.assertTrue(passes)
        self.assertEqual(reason, "indoor_positive_visual_evidence")


class AnimalSearchHeuristicsTest(unittest.TestCase):
    def test_animal_category_query_gets_strong_keyword_floor_for_entity_hit(self) -> None:
        photo = SimpleNamespace(file_name="cat-photo.jpg")
        ai = SimpleNamespace(
            caption="一只猫坐在沙发上",
            ocr_text="",
            scene_tags=["家庭生活"],
            object_tags=["猫", "沙发"],
            activity_tags=[],
            quality_tags=[],
            location_clues=["室内"],
            search_keywords=["猫", "动物", "宠物"],
        )
        plan = SearchQueryPlan(
            original_query="动物",
            normalized_query="动物 猫 狗 鸟 马 鹿 兔子 鱼 宠物 野生动物 动物园",
            semantic_query_text="查找包含动物主体的照片，包括猫、狗、鸟、马、鹿、兔子、鱼，以及宠物、野生动物。重点匹配 object_tags、search_keywords、caption 中出现动物实体的照片。",
            exact_terms=["动物"],
            expanded_terms=["猫", "狗", "鸟", "马", "鹿", "兔子", "鱼"],
            broad_terms=["宠物", "野生动物", "动物园"],
            intent="animal_search",
        )

        score, _matched, _explain, hit_tiers, term_level_hits = _score_result(
            photo,
            ai,
            plan,
            _default_settings().keyword_field_weights,
        )

        self.assertGreaterEqual(score, 0.65)
        self.assertIn("strong", hit_tiers)
        self.assertIn("猫", term_level_hits["strong"])

    def test_animal_query_requires_entity_evidence(self) -> None:
        candidate = SearchCandidate(
            photo_id=21,
            keyword_score=0.11,
            final_score=0.11,
            evidence_level="A",
            hit_tiers={"exact"},
            keyword_explain={
                "caption": ["动物园"],
                "search_keywords": ["动物园"],
            },
        )
        ai = SimpleNamespace(
            caption="动物园门口的招牌",
            ocr_text="",
            scene_tags=["动物园"],
            object_tags=[],
            activity_tags=[],
            search_keywords=["动物园"],
            location_clues=["户外"],
            raw_result={},
        )
        plan = SimpleNamespace(
            intent="animal_search",
            core_facets=["object"],
            matched_keys=["动物园"],
            exact_terms=["动物园"],
            expanded_terms=["动物", "野生动物"],
            filters={},
        )

        passes, reason = _core_facet_passes(candidate, ai, plan, _default_settings())

        self.assertFalse(passes)
        self.assertEqual(reason, "animal_scene_without_entity")

    def test_animal_query_passes_with_raw_animals_evidence(self) -> None:
        candidate = SearchCandidate(
            photo_id=22,
            keyword_score=0.65,
            final_score=0.65,
            evidence_level="B",
            hit_tiers={"strong"},
            keyword_explain={
                "search_keywords": ["猫", "动物", "宠物"],
            },
        )
        ai = SimpleNamespace(
            caption="一只猫趴在窗台上",
            ocr_text="",
            scene_tags=["家庭生活"],
            object_tags=[],
            activity_tags=[],
            search_keywords=["动物", "宠物"],
            location_clues=["室内"],
            raw_result={"animals": ["猫"]},
        )
        plan = SimpleNamespace(
            intent="animal_search",
            core_facets=["object"],
            matched_keys=["动物"],
            exact_terms=["动物"],
            expanded_terms=["猫", "狗", "鸟"],
            filters={},
        )

        passes, reason = _core_facet_passes(candidate, ai, plan, _default_settings())

        self.assertTrue(passes)
        self.assertEqual(reason, "animal_entity_evidence")


if __name__ == "__main__":
    unittest.main()
