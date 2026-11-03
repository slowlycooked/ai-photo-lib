from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.services.embedding_client import EmbeddingRequestError  # noqa: E402
from app.services.query_understanding_service import SearchQueryPlan  # noqa: E402
from app.services.search.execution_context import SearchExecutionContext  # noqa: E402
from app.services.search.people_query_resolver import (  # noqa: E402
    PeopleQueryResolution,
    ResolvedPersonRef,
)
from app.services.search.keyword_recall import effective_recall_terms  # noqa: E402
from app.services.search.recall_pipeline import (  # noqa: E402
    merge_keyword_with_aux_candidates,
    run_keyword_auxiliary_stage,
    run_metadata_stage,
    run_people_stage,
    run_vector_stage,
)
from app.services.search.recall import recall_auxiliary_candidates  # noqa: E402
from app.services.search.settings_resolver import SearchSettingsResolver  # noqa: E402
from app.services.search.trace_writer import SearchDebugTraceWriter  # noqa: E402
from app.services.search.types import SearchCandidate  # noqa: E402


class EffectiveRecallTermsTest(unittest.TestCase):
    def _plan(self, **overrides) -> SearchQueryPlan:
        defaults = dict(
            original_query="爸爸在海边",
            normalized_query="爸爸在海边",
            exact_terms=["爸爸"],
            support_terms=["海边"],
            intent="semantic_photo_search",
        )
        defaults.update(overrides)
        return SearchQueryPlan(**defaults)

    def test_default_excludes_support_terms(self) -> None:
        self.assertEqual(effective_recall_terms(self._plan()), ["爸爸"])

    def test_include_support_appends_deduped(self) -> None:
        plan = self._plan(exact_terms=["海边"], support_terms=["海边", "沙滩"])
        self.assertEqual(
            effective_recall_terms(plan, include_support=True),
            ["海边", "沙滩"],
        )


class KeywordAuxiliaryStageTest(unittest.TestCase):
    def _build_context(self, resolution: PeopleQueryResolution) -> SearchExecutionContext:
        query_plan = SearchQueryPlan(
            original_query="爸爸在海边",
            normalized_query="爸爸在海边",
            exact_terms=["爸爸"],
            support_terms=["海边"],
            semantic_query_text="海边",
            intent="semantic_photo_search",
        )
        return SearchExecutionContext(
            project_id=1,
            effective_settings=SearchSettingsResolver.defaults(),
            query_plan=query_plan,
            search_query_plan=query_plan,
            people_resolution=resolution,
            people_query_plan={},
            effective_mode="hybrid",
            metadata_filters={},
            metadata_only_requested=False,
            metadata_only_allowed=True,
            metadata_filter_skipped_reason="not_skipped",
            metadata_filter_active=False,
            trace=[],
            folder_photo_subquery=None,
            constrained_photo_ids=None,
        )

    def _run_stage(self, resolution: PeopleQueryResolution):
        context = self._build_context(resolution)
        trace: list[dict] = []
        aux_result = MagicMock(
            concept_results=[],
            people_visual_results=[],
            concept_candidates_count=0,
            people_visual_candidates_count=0,
            concept_debug={"enabled": False},
            trace_events=[],
        )
        with patch(
            "app.services.search.recall_pipeline.KeywordRecallService.search",
            return_value=[],
        ) as search_mock, patch(
            "app.services.search.recall_pipeline.recall_auxiliary_candidates",
            return_value=aux_result,
        ):
            run_keyword_auxiliary_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=SearchDebugTraceWriter(trace),
            )
        return search_mock, trace

    def test_person_scene_query_includes_support_terms_in_recall(self) -> None:
        resolution = PeopleQueryResolution(
            query="爸爸在海边",
            residual_query="在海边",
            people_filter_mode="any",
            matched_people=[
                ResolvedPersonRef(
                    person_id=18112,
                    display_name="爸爸",
                    normalized_name="爸爸",
                    matched_term="爸爸",
                )
            ],
        )

        search_mock, trace = self._run_stage(resolution)

        self.assertTrue(
            search_mock.call_args.kwargs["include_support_terms_in_recall"]
        )
        keyword_stage = next(item for item in trace if item["stage"] == "keyword_recall")
        self.assertTrue(keyword_stage["keyword_recall_included_support_terms"])
        self.assertIn("海边", keyword_stage["keyword_query_terms"])

    def test_people_only_query_excludes_support_terms_from_recall(self) -> None:
        resolution = PeopleQueryResolution(
            query="爸爸",
            residual_query="",
            people_filter_mode="any",
            matched_people=[
                ResolvedPersonRef(
                    person_id=18112,
                    display_name="爸爸",
                    normalized_name="爸爸",
                    matched_term="爸爸",
                )
            ],
        )

        search_mock, trace = self._run_stage(resolution)

        self.assertFalse(
            search_mock.call_args.kwargs["include_support_terms_in_recall"]
        )
        keyword_stage = next(item for item in trace if item["stage"] == "keyword_recall")
        self.assertFalse(keyword_stage["keyword_recall_included_support_terms"])
        self.assertEqual(keyword_stage["keyword_query_terms"], ["爸爸"])


class RecallPipelineStageTest(unittest.TestCase):
    def _build_context(
        self,
        *,
        project_id: int = 1,
        metadata_filters: dict | None = None,
        metadata_filter_active: bool = False,
        metadata_only_requested: bool = False,
        metadata_only_allowed: bool = True,
        constrained_photo_ids: set[int] | None = None,
        people_resolution: PeopleQueryResolution | None = None,
    ) -> SearchExecutionContext:
        query_plan = SearchQueryPlan(
            original_query="测试",
            normalized_query="测试",
            exact_terms=["测试"],
            intent="semantic_photo_search",
        )
        resolution = people_resolution or PeopleQueryResolution(
            query="测试",
            residual_query="测试",
            people_filter_mode="none",
            matched_people=[],
        )
        return SearchExecutionContext(
            project_id=project_id,
            effective_settings=SearchSettingsResolver.defaults(),
            query_plan=query_plan,
            search_query_plan=query_plan,
            people_resolution=resolution,
            people_query_plan={},
            effective_mode="hybrid",
            metadata_filters=metadata_filters or {},
            metadata_only_requested=metadata_only_requested,
            metadata_only_allowed=metadata_only_allowed,
            metadata_filter_skipped_reason="not_skipped",
            metadata_filter_active=metadata_filter_active,
            trace=[],
            folder_photo_subquery=None,
            constrained_photo_ids=constrained_photo_ids,
        )

    def test_metadata_only_stage_returns_terminal_candidates(self) -> None:
        trace: list[dict] = []
        writer = SearchDebugTraceWriter(trace)
        context = self._build_context(
            metadata_filters={"metadata_only": True, "year": 2024},
            metadata_filter_active=True,
            metadata_only_requested=True,
            metadata_only_allowed=True,
        )

        with patch(
            "app.services.search.recall_pipeline.MetadataRecallService.search",
            return_value=[SearchCandidate(photo_id=7, final_score=0.8)],
        ):
            result = run_metadata_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=writer,
            )

        self.assertIsNotNone(result.metadata_only_candidates)
        assert result.metadata_only_candidates is not None
        self.assertEqual(result.metadata_only_candidates[0].photo_id, 7)
        self.assertEqual(trace[-1]["stage"], "metadata_filter")
        self.assertEqual(trace[-1]["path"], "metadata-only")

    def test_metadata_only_stage_preserves_dynamic_candidate_constraints(self) -> None:
        trace: list[dict] = []
        context = self._build_context(
            metadata_filters={"metadata_only": True, "year": 2024},
            metadata_filter_active=True,
            metadata_only_requested=True,
            metadata_only_allowed=True,
            constrained_photo_ids={7},
        )

        with patch(
            "app.services.search.recall_pipeline.MetadataRecallService.search",
            return_value=[
                SearchCandidate(photo_id=7, final_score=0.8),
                SearchCandidate(photo_id=8, final_score=0.9),
            ],
        ):
            result = run_metadata_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=SearchDebugTraceWriter(trace),
            )

        assert result.metadata_only_candidates is not None
        self.assertEqual(
            [candidate.photo_id for candidate in result.metadata_only_candidates],
            [7],
        )

    def test_metadata_mixed_stage_intersects_existing_constraints(self) -> None:
        trace: list[dict] = []
        writer = SearchDebugTraceWriter(trace)
        context = self._build_context(
            metadata_filters={"year": 2024},
            metadata_filter_active=True,
            constrained_photo_ids={1, 2, 3},
        )

        with patch(
            "app.services.search.recall_pipeline.MetadataRecallService.resolve_photo_ids",
            return_value={2, 3, 4},
        ):
            result = run_metadata_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=writer,
            )

        self.assertEqual(result.constrained_photo_ids, {2, 3})
        self.assertIsNone(result.metadata_only_candidates)
        self.assertEqual(trace[-1]["stage"], "metadata_filter")
        self.assertEqual(trace[-1]["path"], "mixed")
        self.assertEqual(trace[-1]["matched_count"], 3)
        self.assertEqual(trace[-1]["constrained_count"], 2)

    def test_people_stage_people_only_returns_candidates(self) -> None:
        trace: list[dict] = []
        writer = SearchDebugTraceWriter(trace)
        people_resolution = PeopleQueryResolution(
            query="小明",
            residual_query="",
            people_filter_mode="any",
            matched_people=[
                ResolvedPersonRef(
                    person_id=1,
                    display_name="小明",
                    normalized_name="xiaoming",
                    matched_term="小明",
                )
            ],
        )
        context = self._build_context(people_resolution=people_resolution)
        people_candidates = [
            SearchCandidate(
                photo_id=9,
                people_score=1.0,
                people_rank=1,
                people_explain={"matched_people": [{"person_id": 1}]},
            )
        ]
        fake_recall_result = SimpleNamespace(
            candidates=people_candidates,
            matched_person_ids=[1],
            photo_ids=[9],
        )

        with patch(
            "app.services.search.recall_pipeline.PeopleRecallService.recall",
            return_value=fake_recall_result,
        ):
            result = run_people_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=writer,
            )

        self.assertIsNotNone(result.people_only_candidates)
        assert result.people_only_candidates is not None
        self.assertEqual(result.people_only_candidates[0].photo_id, 9)
        self.assertEqual(result.matched_person_ids, [1])
        self.assertEqual(trace[-1]["stage"], "people_recall")

    def test_people_stage_boost_mode_does_not_constrain_followup_recall(self) -> None:
        trace: list[dict] = []
        writer = SearchDebugTraceWriter(trace)
        people_resolution = PeopleQueryResolution(
            query="爸爸",
            residual_query="",
            people_filter_mode="boost",
            matched_people=[
                ResolvedPersonRef(
                    person_id=1,
                    display_name="爸爸",
                    normalized_name="爸爸",
                    matched_term="爸爸",
                )
            ],
        )
        context = self._build_context(people_resolution=people_resolution)
        people_candidates = [
            SearchCandidate(
                photo_id=9,
                people_score=1.0,
                people_rank=1,
                people_explain={"matched_people": [{"person_id": 1}]},
            )
        ]
        fake_recall_result = SimpleNamespace(
            candidates=people_candidates,
            matched_person_ids=[1],
            photo_ids=[9],
        )

        with patch(
            "app.services.search.recall_pipeline.PeopleRecallService.recall",
            return_value=fake_recall_result,
        ):
            result = run_people_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=writer,
            )

        self.assertIsNone(result.constrained_photo_ids)
        self.assertIsNone(result.people_only_candidates)
        self.assertEqual(result.people_results[0].photo_id, 9)
        self.assertEqual(trace[-1]["people_filter_mode"], "boost")

    def test_unresolved_required_person_produces_empty_constraint(self) -> None:
        trace: list[dict] = []
        resolution = PeopleQueryResolution(
            query="不存在的人滑雪",
            residual_query="滑雪",
            people_filter_mode="any",
            matched_people=[],
            unresolved_people=["不存在的人"],
        )
        context = self._build_context(people_resolution=resolution)

        result = run_people_stage(
            db=MagicMock(),
            execution_context=context,
            trace_writer=SearchDebugTraceWriter(trace),
        )

        self.assertEqual(result.constrained_photo_ids, set())
        self.assertEqual(result.people_results, [])
        self.assertEqual(trace[-1]["unresolved_people"], ["不存在的人"])

    def test_v2_disables_legacy_concept_recall_but_keeps_people_visual(self) -> None:
        plan = SearchQueryPlan(
            original_query="动物",
            normalized_query="动物",
            planner_contract_version="2",
            concept_terms=["动物"],
        )
        concept_service_cls = MagicMock()
        people_visual_service_cls = MagicMock()
        people_visual_service_cls.return_value.search.return_value = []

        result = recall_auxiliary_candidates(
            MagicMock(),
            plan,
            project_id=1,
            settings=SearchSettingsResolver.defaults(),
            folder_photo_subquery=None,
            constrained_photo_ids=None,
            concept_terms=["动物"],
            concept_facets=[],
            concept_entity_terms=[],
            concept_recall_service_cls=concept_service_cls,
            people_visual_recall_service_cls=people_visual_service_cls,
        )

        concept_service_cls.assert_not_called()
        people_visual_service_cls.assert_called_once()
        self.assertEqual(result.concept_results, [])
        self.assertFalse(result.concept_debug["enabled"])
        self.assertEqual(result.concept_debug["reason"], "disabled_for_query_plan_v2")

    def test_vector_stage_reports_fallback_on_embedding_error(self) -> None:
        trace: list[dict] = []
        writer = SearchDebugTraceWriter(trace)
        context = self._build_context()
        context.search_query_plan = SearchQueryPlan(
            original_query="海边",
            normalized_query="海边",
            exact_terms=["海边"],
            intent="semantic_photo_search",
        )

        with patch(
            "app.services.search.recall_pipeline.VectorRecallService.search",
            side_effect=EmbeddingRequestError("embedding down"),
        ):
            result = run_vector_stage(
                db=MagicMock(),
                execution_context=context,
                trace_writer=writer,
            )

        self.assertEqual(result.vector_scores, {})
        self.assertIsNotNone(result.error)
        self.assertIn("embedding down", result.fallback_reason)
        self.assertTrue(trace[-1]["fallback"])

    def test_merge_keyword_with_aux_candidates_accepts_scalar_keyword_explain_values(self) -> None:
        keyword_results = [
            SearchCandidate(
                photo_id=11,
                keyword_score=0.2,
                matched_tags=["动物"],
                match_source=["keyword"],
                keyword_explain={"semantic_concepts": ["动物"]},
                term_level_hits={"exact": ["猫"]},
            )
        ]
        aux_results = [
            SearchCandidate(
                photo_id=11,
                keyword_score=0.6,
                matched_tags=["猫"],
                match_source=["concept"],
                keyword_explain={
                    "semantic_entities": ["猫"],
                    "concept_term_coverage": 0.5,
                },
                term_level_hits={"strong": ["猫"]},
            )
        ]

        merged = merge_keyword_with_aux_candidates(
            keyword_results,
            aux_results,
            aux_source="concept",
        )

        self.assertEqual(len(merged), 1)
        merged_candidate = merged[0]
        self.assertEqual(merged_candidate.photo_id, 11)
        self.assertEqual(merged_candidate.keyword_score, 0.6)
        self.assertIn("concept", merged_candidate.match_source)
        self.assertEqual(
            merged_candidate.keyword_explain.get("concept_term_coverage"),
            [0.5],
        )


if __name__ == "__main__":
    unittest.main()
