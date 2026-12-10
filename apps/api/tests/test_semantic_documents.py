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

from app.photo_understanding.constants import (  # noqa: E402
    ALL_DOCUMENT_FACETS,
    EMBEDDED_FACETS,
    SOURCE_KIND_LEGACY,
    SOURCE_KIND_V3,
    TEXT_ONLY_FACETS,
)
from app.photo_understanding.contract import PhotoUnderstandingV3  # noqa: E402
from app.photo_understanding.documents import (  # noqa: E402
    SemanticDocument,
    build_documents_for_analysis,
    build_documents_from_legacy_analysis,
    build_documents_from_payload,
    missing_facets,
    object_labels,
)


def _kite_payload() -> dict:
    return {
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
            {"id": "o3", "concept": "风筝", "attributes": [{"name": "颜色", "value": "彩色"}]},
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
            {"subject": "o1", "predicate": "操控", "object": "o3", "evidence": "人物手持连接风筝的线"}
        ],
        "visual_attributes": [{"concept": "晴朗", "description": "天空明亮，光照充足"}],
        "atmosphere": [{"concept": "轻松休闲"}],
        "composition": {"description": "户外远景"},
        "people": {"visible_count": 2, "count_status": "observed"},
        "ocr": {"status": "not_detected", "items": []},
        "location_clues": [{"concept": "海岸环境"}],
        "quality": {"description": "画面清晰"},
    }


def _by_facet(documents):
    return {doc.facet: doc for doc in documents}


class SemanticDocumentBuilderV3Test(unittest.TestCase):
    def test_one_document_per_facet_with_evidence_refs(self) -> None:
        docs = build_documents_from_payload(_kite_payload())
        by_facet = _by_facet(docs)

        self.assertEqual(
            sorted(by_facet), ["activity", "attribute", "composition", "emotion", "global", "object", "relation", "scene"]
        )
        self.assertTrue(all(doc.source_kind == SOURCE_KIND_V3 for doc in docs))
        self.assertTrue(all(doc.evidence_refs for doc in docs))

    def test_activity_document_says_who_does_what(self) -> None:
        by_facet = _by_facet(build_documents_from_payload(_kite_payload()))

        self.assertEqual(
            by_facet["activity"].content,
            "放风筝（人物牵引风筝线控制空中的风筝），参与者：人物1，涉及：风筝；"
            "协助放风筝（另一人在旁边协助放飞风筝），参与者：人物2",
        )
        self.assertEqual(by_facet["relation"].content, "人物1操控风筝")
        self.assertEqual(by_facet["object"].content, "人物1（衣服颜色：红色）、人物2、风筝（颜色：彩色）")
        self.assertEqual(by_facet["attribute"].content, "人物1的衣服颜色是红色；风筝的颜色是彩色；晴朗（天空明亮，光照充足）")
        self.assertEqual(by_facet["scene"].content, "海边（开阔的沙滩与海岸线，背景可见海水）")
        self.assertTrue(by_facet["global"].content.startswith("两个人站在开阔的海边沙滩上"))
        self.assertIn("氛围：轻松休闲", by_facet["global"].content)

    def test_emotion_and_composition_documents(self) -> None:
        by_facet = _by_facet(build_documents_from_payload(_kite_payload()))

        self.assertEqual(by_facet["emotion"].content, "轻松休闲")
        self.assertEqual(by_facet["emotion"].document_key, "emotion")
        self.assertEqual(by_facet["composition"].content, "户外远景")
        self.assertEqual(by_facet["composition"].evidence_refs, ({"type": "composition"},))

        # No atmosphere / no composition data → no documents.
        payload = _kite_payload()
        payload["atmosphere"] = []
        payload["composition"] = {"description": "", "shot_type": None}
        self.assertNotIn("emotion", _by_facet(build_documents_from_payload(payload)))
        self.assertNotIn("composition", _by_facet(build_documents_from_payload(payload)))

    def test_attribute_is_bound_to_its_object(self) -> None:
        by_facet = _by_facet(build_documents_from_payload(_kite_payload()))
        refs = by_facet["attribute"].evidence_refs

        self.assertEqual(refs[0], {"type": "objects.attributes", "ref_id": "o1", "name": "衣服颜色", "value": "红色"})
        # 人物2 carries no attribute, so nothing is attributed to it.
        self.assertNotIn("人物2", by_facet["attribute"].content)

    def test_people_are_labelled_never_named(self) -> None:
        docs = build_documents_from_payload(_kite_payload())
        joined = "\n".join(doc.content for doc in docs)

        self.assertIn("人物1", joined)
        self.assertIn("人物2", joined)
        for forbidden in ("苗苗", "爸爸", "妈妈"):
            self.assertNotIn(forbidden, joined)
        self.assertEqual(object_labels([{"id": "o1", "concept": "风筝"}]), {"o1": "风筝"})

    def test_documents_never_contain_structured_facts(self) -> None:
        payload = _kite_payload()
        # Even if a caller hands over unrelated columns, the V3 builder only
        # reads the visual payload.
        docs = build_documents_from_payload(payload)
        joined = "\n".join(doc.content for doc in docs)

        for non_visual in ("file_path", "taken_at", "gps", "相机", "上海", "2019"):
            self.assertNotIn(non_visual, joined)

    def test_uncertain_and_negative_evidence_is_not_embedded(self) -> None:
        payload = _kite_payload()
        payload["activities"].append({"id": "a9", "concept": "游泳", "status": "not_detected"})
        payload["activities"].append({"id": "a8", "concept": "烧烤", "status": "uncertain"})
        payload["scenes"].append({"concept": "雪山", "status": "uncertain"})

        docs = build_documents_from_payload(payload)
        joined = "\n".join(doc.content for doc in docs)

        self.assertNotIn("游泳", joined)
        self.assertNotIn("烧烤", joined)
        self.assertNotIn("雪山", joined)

    def test_ocr_document_only_when_text_was_observed(self) -> None:
        payload = _kite_payload()
        self.assertNotIn("ocr", _by_facet(build_documents_from_payload(payload)))

        payload["ocr"] = {"status": "observed", "items": [{"text": "OPEN"}, {"text": "  "}, {"text": "09:30"}]}
        docs = _by_facet(build_documents_from_payload(payload))

        self.assertEqual(docs["ocr"].content, "OPEN\n09:30")
        self.assertEqual(docs["ocr"].evidence_refs[0], {"type": "ocr", "index": 0})

    def test_builder_is_deterministic_and_idempotent_for_model_or_dict(self) -> None:
        first = build_documents_from_payload(_kite_payload())
        second = build_documents_from_payload(PhotoUnderstandingV3.model_validate(_kite_payload()))

        self.assertEqual(
            [(doc.facet, doc.document_key, doc.content, doc.content_hash) for doc in first],
            [(doc.facet, doc.document_key, doc.content, doc.content_hash) for doc in second],
        )
        self.assertNotEqual(first[0].content_hash, first[1].content_hash)

    def test_invalid_stored_payload_yields_no_documents_instead_of_crashing(self) -> None:
        self.assertEqual(build_documents_from_payload({"caption": "x", "activities": [{"participants": ["zz"]}]}), [])
        self.assertEqual(build_documents_from_payload("not a payload"), [])
        self.assertEqual(build_documents_from_payload(None), [])

    def test_missing_relation_evidence_means_no_relation_document(self) -> None:
        payload = _kite_payload()
        payload["relations"] = []

        docs = build_documents_from_payload(payload)

        self.assertNotIn("relation", _by_facet(docs))
        self.assertEqual(
            missing_facets(docs),
            [facet for facet in ALL_DOCUMENT_FACETS if facet not in {doc.facet for doc in docs}],
        )
        self.assertIn("relation", missing_facets(docs))


class SemanticDocumentBuilderLegacyTest(unittest.TestCase):
    def test_stage_a_projection_uses_only_evidence_the_legacy_row_holds(self) -> None:
        docs = build_documents_from_legacy_analysis(
            caption="两个人在户外活动",
            scene_tags=["户外", "海边", "海边", " "],
            object_tags=["人物", "风筝"],
            activity_tags=["放风筝"],
            ocr_text="门票\n\n2020-01-01",
        )
        by_facet = _by_facet(docs)

        self.assertEqual(by_facet["global"].content, "两个人在户外活动")
        self.assertEqual(by_facet["scene"].content, "户外、海边")
        self.assertEqual(by_facet["object"].content, "人物、风筝")
        self.assertEqual(by_facet["activity"].content, "放风筝")
        self.assertEqual(by_facet["ocr"].content, "门票\n2020-01-01")
        self.assertEqual(by_facet["scene"].evidence_refs[0], {"type": "scene_tags", "value": "户外"})
        self.assertTrue(all(doc.source_kind == SOURCE_KIND_LEGACY for doc in docs))

    def test_legacy_projection_does_not_invent_attributes_or_relations(self) -> None:
        docs = build_documents_from_legacy_analysis(
            caption="x",
            scene_tags=["夜市"],
            object_tags=[],
            activity_tags=None,
            ocr_text=None,
        )

        self.assertEqual(sorted(doc.facet for doc in docs), ["global", "scene"])
        # object_tags was empty too, so the object facet is unknown as well.
        self.assertEqual(missing_facets(docs), ["activity", "object", "attribute", "relation", "emotion", "composition", "ocr"])

    def test_legacy_projection_ignores_non_visual_and_merged_keyword_columns(self) -> None:
        docs = build_documents_from_legacy_analysis(
            caption="老城区街景",
            scene_tags=["街道"],
            object_tags=["路灯"],
            activity_tags=["散步"],
            ocr_text=None,
        )
        joined = "\n".join(doc.content for doc in docs)

        self.assertNotIn("上海", joined)
        self.assertNotIn("2020", joined)

    def test_dispatch_follows_the_analysis_schema(self) -> None:
        v3 = SimpleNamespace(
            schema_version="3.0",
            semantic_payload=_kite_payload(),
            caption="legacy caption",
            scene_tags=["旧标签"],
            object_tags=[],
            activity_tags=[],
            ocr_text=None,
        )
        legacy = SimpleNamespace(
            schema_version="legacy",
            semantic_payload=_kite_payload(),  # stale payload of an older schema is ignored
            caption="legacy caption",
            scene_tags=["旧标签"],
            object_tags=[],
            activity_tags=[],
            ocr_text=None,
        )
        unversioned = SimpleNamespace(
            caption="unversioned",
            scene_tags=[],
            object_tags=[],
            activity_tags=[],
            ocr_text=None,
        )

        v3_docs = _by_facet(build_documents_for_analysis(v3))
        legacy_docs = _by_facet(build_documents_for_analysis(legacy))

        self.assertIn("relation", v3_docs)
        self.assertEqual(v3_docs["scene"].content, "海边（开阔的沙滩与海岸线，背景可见海水）")
        self.assertEqual(sorted(legacy_docs), ["global", "scene"])
        self.assertEqual(legacy_docs["scene"].content, "旧标签")
        self.assertEqual(legacy_docs["scene"].source_kind, SOURCE_KIND_LEGACY)
        self.assertEqual([doc.content for doc in build_documents_for_analysis(unversioned)], ["unversioned"])

    def test_facet_vocabulary_is_closed_and_small(self) -> None:
        self.assertEqual(len(EMBEDDED_FACETS), 8)
        self.assertEqual(TEXT_ONLY_FACETS, ("ocr",))
        self.assertEqual(len(ALL_DOCUMENT_FACETS), 9)
        document = SemanticDocument(facet="scene", document_key="k", content="海边")
        self.assertEqual(len(document.content_hash), 64)


if __name__ == "__main__":
    unittest.main()
