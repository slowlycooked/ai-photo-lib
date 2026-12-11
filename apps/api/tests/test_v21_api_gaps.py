from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import create_engine

import app.routers.project_tags as project_tags_router
from app.routers.project_faces import list_project_faces
import app.routers.project_people as project_people_router
from app.services.project_faces_query_service import ProjectFacesQueryService
from app.models.tag_counts import ProjectTagCount
from app.services.project_tag_counts_service import load_tag_counts_page
from app.schemas.tags import TagCount


class FakeTagQuery:
    def __init__(self, rows):
        self.rows = rows
        self.filters = []
        self.orders = []
        self.offset_value = 0
        self.limit_value = 0

    def filter(self, *criteria):
        self.filters.extend(criteria)
        return self

    def count(self):
        return len(self.rows)

    def order_by(self, *criteria):
        self.orders.extend(criteria)
        return self

    def offset(self, value):
        self.offset_value = value
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def all(self):
        return self.rows[self.offset_value : self.offset_value + self.limit_value]


class FakeTagDb:
    def __init__(self, rows):
        self.query_value = FakeTagQuery(rows)

    def query(self, _model):
        return self.query_value


class FakeFaceQuery:
    def __init__(self):
        self.criteria = []
        self.offset_value = 0
        self.limit_value = 0

    def filter(self, *criteria):
        self.criteria.extend(criteria)
        return self

    def count(self):
        return 3

    def order_by(self, *_criteria):
        return self

    def offset(self, value):
        self.offset_value = value
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def exists(self):
        return object()

    def all(self):
        return [SimpleNamespace(id=1)]


class FakeFaceDb:
    def __init__(self):
        self.queries = []

    def query(self, _model):
        query = FakeFaceQuery()
        self.queries.append(query)
        return query


def test_tag_page_service_filters_paginates_and_sorts_by_name():
    engine = create_engine("sqlite://", future=True)
    ProjectTagCount.__table__.create(engine)
    with engine.begin() as connection:
        connection.execute(
            ProjectTagCount.__table__.insert(),
            [
                {"project_id": 4, "category": "object_tags", "tag": "cats", "cnt": 2},
                {"project_id": 4, "category": "object_tags", "tag": "dogs", "cnt": 9},
                {"project_id": 4, "category": "object_tags", "tag": "other", "cnt": 3},
            ],
        )
    from sqlalchemy.orm import Session

    with Session(engine, future=True) as db:
        total, items = load_tag_counts_page(
            db,
            4,
            category="object_tags",
            page=1,
            page_size=10,
            query="o",
            sort="tag_asc",
        )

    assert total == 2
    assert items == [
        TagCount(tag="dogs", count=9),
        TagCount(tag="other", count=3),
    ]

    with Session(engine, future=True) as db:
        total, items = load_tag_counts_page(
            db,
            4,
            category="object_tags",
            page=2,
            page_size=1,
            query="o",
            sort="tag_asc",
        )

    assert total == 2
    assert items == [TagCount(tag="other", count=3)]


def test_tag_page_route_preserves_state_refresh_contract(monkeypatch):
    calls = []

    def fake_load(_db, project_id, **kwargs):
        calls.append((project_id, kwargs))
        return 1, [TagCount(tag="camera", count=7)]

    monkeypatch.setattr(project_tags_router, "get_tag_count_state", lambda *_: None)
    monkeypatch.setattr(
        project_tags_router,
        "rebuild_project_tag_counts",
        lambda _db, project_id: calls.append(("rebuild", project_id)) or SimpleNamespace(),
    )
    monkeypatch.setattr(project_tags_router, "load_tag_counts_page", fake_load)

    response = project_tags_router.project_tags_page(
        project_id=9,
        category="object_tags",
        page=2,
        page_size=10,
        q="cam",
        sort="tag_asc",
        project=object(),
        db=object(),
    )

    assert response.category == "object_tags"
    assert response.total == 1
    assert response.items[0].tag == "camera"
    assert calls == [("rebuild", 9), (9, {
        "category": "object_tags",
        "page": 2,
        "page_size": 10,
        "query": "cam",
        "sort": "tag_asc",
    })]


def test_face_list_supports_quality_and_similarity_without_duplicate_rows():
    db = FakeFaceDb()

    total, items = ProjectFacesQueryService(db).list_faces(
        project_id=2,
        page=1,
        page_size=50,
        photo_id=None,
        status="auto_assigned",
        min_quality=0.7,
        max_quality=0.95,
        min_similarity=0.8,
    )

    criteria = "\n".join(str(criterion) for criterion in db.queries[0].criteria)
    similarity_criteria = "\n".join(
        str(criterion) for criterion in db.queries[1].criteria
    )
    assert total == 3
    assert items[0].id == 1
    assert "face_quality_score >=" in criteria
    assert "face_quality_score <=" in criteria
    assert "similarity_score >=" in similarity_criteria
    assert "assignment_status !=" in similarity_criteria


def test_face_list_route_accepts_the_new_filter_contract(monkeypatch):
    captured = {}

    class FakeService:
        def __init__(self, _db):
            pass

        def list_faces(self, **kwargs):
            captured.update(kwargs)
            return 0, []

        def get_active_assignments_for_faces(self, **_kwargs):
            return {}

    monkeypatch.setattr(
        "app.routers.project_faces.ProjectFacesQueryService",
        FakeService,
    )

    response = list_project_faces(
        project_id=2,
        page=1,
        page_size=10,
        photo_id=None,
        status=None,
        min_quality=0.6,
        max_quality=0.9,
        min_similarity=0.7,
        project=object(),
        db=object(),
    )

    assert response.total == 0
    assert captured["min_quality"] == 0.6
    assert captured["max_quality"] == 0.9
    assert captured["min_similarity"] == 0.7


def test_review_pending_route_accepts_workbench_filters(monkeypatch):
    captured = {}

    class FakeQueryService:
        def __init__(self, _db):
            pass

        def list_review_pending(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(total=0, items=[])

    monkeypatch.setattr(project_people_router, "PeopleQueryService", FakeQueryService)

    response = project_people_router.list_project_review_pending(
        project_id=2,
        person_id=7,
        limit=40,
        offset=0,
        min_quality=0.65,
        max_quality=0.98,
        min_similarity=0.8,
        project=object(),
        db=object(),
    )

    assert response.total == 0
    assert captured["min_quality"] == 0.65
    assert captured["max_quality"] == 0.98
    assert captured["min_similarity"] == 0.8
