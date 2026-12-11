from __future__ import annotations

from pydantic import BaseModel
from typing import Literal


class TagCount(BaseModel):
    tag: str
    count: int


class TagsResponse(BaseModel):
    scene_tags: list[TagCount]
    object_tags: list[TagCount]
    activity_tags: list[TagCount]
    quality_tags: list[TagCount]
    search_keywords: list[TagCount]
    location_clues: list[TagCount] = []


TagCategory = Literal[
    "scene_tags",
    "object_tags",
    "activity_tags",
    "quality_tags",
    "search_keywords",
    "location_clues",
]


class TagPageResponse(BaseModel):
    category: TagCategory
    total: int
    page: int
    page_size: int
    items: list[TagCount]
