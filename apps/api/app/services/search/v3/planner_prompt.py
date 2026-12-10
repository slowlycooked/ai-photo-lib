"""Planner prompt templates.

The system prompt is a static prefix (prompt-cache friendly); the current date
and the user's request go last. Examples illustrate structure only, with
entities, activities and places unrelated to the benchmark query sets.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Dict, Tuple
from zoneinfo import ZoneInfo

from . import limits

PROMPT_VERSION = "3.0.2"
PRESETS = ("full", "compact")

_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

_OUTPUT_SHAPE = """{
  "version": "3.0",
  "original_query": "<the request, unchanged>",
  "conditions": [
    {"id": "c1", "kind": "...", "source_text": "<words of the request that justify it>"},
    {"id": "c2", "kind": "...", "source_text": "..."}
  ],
  "expression": {"op": "AND", "children": [{"ref": "c1"}, {"ref": "c2"}]},
  "preferences": [],
  "scope": "photo",
  "sort": {"field": "relevance", "direction": "desc"}
}"""

_EXAMPLE_1: Dict[str, Any] = {
    "version": "3.0",
    "original_query": "去年冬天奶奶在厨房做蛋糕，最好有蜡烛",
    "conditions": [
        {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in",
         "value": {"kind": "season", "season": "winter", "years_back": 1}, "source_text": "去年冬天"},
        {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "奶奶", "source_text": "奶奶"},
        {"id": "c3", "kind": "semantic", "facet": "scene", "concept": "厨房",
         "retrieval_queries": ["室内厨房环境", "厨房台面和厨具"], "source_text": "在厨房"},
        {"id": "c4", "kind": "semantic", "facet": "activity", "concept": "做蛋糕",
         "retrieval_queries": ["人物在制作或装饰蛋糕", "烤箱和蛋糕胚"], "source_text": "做蛋糕"},
        {"id": "c5", "kind": "relation", "predicate": "performs_activity",
         "description": "奶奶是做蛋糕的人", "arguments": {"actor": "c2", "activity": "c4"},
         "source_text": "奶奶在厨房做蛋糕"},
        {"id": "c6", "kind": "semantic", "facet": "object", "concept": "蜡烛",
         "retrieval_queries": ["蛋糕上插着蜡烛", "点燃的蜡烛"], "source_text": "有蜡烛"},
    ],
    "expression": {"op": "AND", "children": [
        {"ref": "c1"}, {"ref": "c2"}, {"ref": "c3"}, {"ref": "c4"}, {"ref": "c5"}]},
    "preferences": [{"ref": "c6"}],
    "scope": "photo",
    "sort": {"field": "relevance", "direction": "desc"},
}

_EXAMPLE_2: Dict[str, Any] = {
    "version": "3.0",
    "original_query": "在公园要么野餐要么骑车，不要下雨",
    "conditions": [
        {"id": "c1", "kind": "semantic", "facet": "scene", "concept": "公园",
         "retrieval_queries": ["公园的绿地和树木", "公园步道"], "source_text": "在公园"},
        {"id": "c2", "kind": "semantic", "facet": "activity", "concept": "野餐",
         "retrieval_queries": ["草地上铺着餐垫野餐", "野餐篮和食物"], "source_text": "野餐"},
        {"id": "c3", "kind": "semantic", "facet": "activity", "concept": "骑车",
         "retrieval_queries": ["人物在骑自行车", "骑着自行车前行"], "source_text": "骑车"},
        {"id": "c4", "kind": "semantic", "facet": "scene", "concept": "下雨",
         "retrieval_queries": ["画面中正在下雨", "雨中撑伞和湿漉漉的地面"], "source_text": "不要下雨"},
    ],
    "expression": {"op": "AND", "children": [
        {"ref": "c1"},
        {"op": "OR", "children": [{"ref": "c2"}, {"ref": "c3"}]},
        {"op": "NOT", "child": {"ref": "c4"}}]},
    "preferences": [],
    "scope": "photo",
    "sort": {"field": "relevance", "direction": "desc"},
}

_EXAMPLE_3: Dict[str, Any] = {
    "version": "3.0",
    "original_query": "没有游客的古镇",
    "conditions": [
        {"id": "c1", "kind": "semantic", "facet": "scene", "concept": "古镇",
         "retrieval_queries": ["古镇的老街和建筑", "青石板路和老房子"], "source_text": "古镇"},
        {"id": "c2", "kind": "semantic", "facet": "object", "concept": "游客",
         "retrieval_queries": ["画面中有游客", "成群的参观者"], "source_text": "没有游客"},
    ],
    "expression": {"op": "AND", "children": [{"ref": "c1"}, {"op": "NOT", "child": {"ref": "c2"}}]},
    "preferences": [],
    "scope": "photo",
    "sort": {"field": "relevance", "direction": "desc"},
}

_EXAMPLE_4: Dict[str, Any] = {
    "version": "3.0",
    "original_query": "表哥戴着蓝色围巾",
    "conditions": [
        {"id": "c1", "kind": "entity", "entity_type": "person", "reference": "表哥", "source_text": "表哥"},
        {"id": "c2", "kind": "semantic", "facet": "attribute", "concept": "蓝色围巾",
         "retrieval_queries": ["人物脖子上围着蓝色围巾", "蓝色针织围巾"], "source_text": "蓝色围巾"},
        {"id": "c3", "kind": "relation", "predicate": "wears",
         "description": "围巾戴在表哥身上", "arguments": {"actor": "c1", "attribute": "c2"},
         "source_text": "表哥戴着蓝色围巾"},
    ],
    "expression": {"op": "AND", "children": [{"ref": "c1"}, {"ref": "c2"}, {"ref": "c3"}]},
    "preferences": [],
    "scope": "photo",
    "sort": {"field": "relevance", "direction": "desc"},
}

_ROLE = "You are the query planner of a photo search engine."

_TASK = """Translate the user's natural-language photo search request into a structured compositional query plan (one JSON object).

Identify independent factual, semantic, textual, entity and relational conditions. One condition = one independent requirement.
Preserve the logical meaning of the original request.
The `expression` tree defines which conditions are NECESSARY, using AND, OR and NOT. The default is AND over the necessary conditions. Use OR only for alternatives the user accepts. Use NOT for explicit exclusion.
Represent preferences separately: wishes such as "preferably" / "最好" go into `preferences` (a list of `{"ref": "<id>"}`) and must not appear in `expression`.
Every condition must be referenced by `expression` or by `preferences`, and by nothing else."""

_STRUCTURE = """Decompose the request: each person, object, place, scene and activity that the user named gets its own condition. Never merge two named things into one concept (write 东京 and 雪景 as two conditions, not 东京雪景; write 马, 小车 and a relation, not 马拉小车).
Absence: 没有 / 无 / 不要 / 别 / 不是 means exclusion. Create the positive condition and put its reference inside NOT. Never write a concept such as 无人 or 没有汽车.
Relationships: when the request says who does what, who wears what, or who is with whom, add a relation condition whose arguments reference those conditions.
Places: 在<地名>拍的照片 and <地名>的… are place entities. A date or time range must come from the user's own words: never add one to a request that has none.
Time of day (早上 / 中午 / 傍晚 / 晚上) is not a calendar date: express it as a semantic condition with facet attribute.
Vague quantity or quality words (很多, 一些, 好看) are not conditions.
A clause introduced by 最好 / 最好是 / 优先 is a wish: define its condition and list it in `preferences` only.
Seasons (春天 / 夏天 / 秋天 / 冬天) stated as when the photo was taken are calendar time (kind season), not a visual scene."""

_KINDS = """Condition kinds:
- "metadata": structured facts the user stated. `field` is one of: capture_time, camera_make, camera_model, media_type, has_gps, iso, width, height, people_count, face_count. Use people_count when counting recognisable people in the scene (requires V3 analysis); use face_count when counting detected faces (always available from face scanning). capture_time takes `operator` ("in", "before", "after") and a time description object in `value`. has_gps takes `operator` "eq" and a boolean `value` (true = has GPS, false = no GPS, so "没有GPS" means value false). Put field, operator and value directly on the condition, not in a nested object. A camera is a metadata condition (camera_make or camera_model with operator "contains"), never an entity.
- "entity": something that must be bound to a real record. `entity_type` "person" for a named person or for the user (reference "self" when the user says 我/我自己). `entity_type` "place" for a real-world geographic place (city, region, country, address, named venue). `reference` is the name exactly as the user wrote it. Never output database ids.
- "semantic": what the photo shows or feels like: scenes, activities, objects, appearance, composition, style, emotion. `facet` is one of: scene, activity, object, attribute, appearance, composition, style, emotion, general (use general when unsure). `concept` is a short phrase. `retrieval_queries` holds 1-3 short concrete descriptions of what the photo would look like for THIS condition alone.
- "text": literal visible text (signs, documents, logos) or a file name; put the exact wording in `text`.
- "relation": how other conditions relate, e.g. who performs an activity, who wears an attribute, who chases whom. `arguments` maps role names to condition ids. `description` restates the relationship in one sentence. Create it whenever the user expressed a relationship.

Geographic place versus visual scene: 苏州 and 洱海 are places (entity). 湖畔 and 沙漠 are visual scenes (semantic). If a word could be both, use place when the user means "taken at <name>" and semantic when describing what is visible."""

_TIME = """Time: describe the time, never compute date ranges yourself. Value kinds:
- {"kind":"year","year":2019} or {"kind":"year","years_back":1} for a relative year (0 = current year, 1 = last year).
- {"kind":"month","month":1,"year":2019}; use "years_back" instead of "year" for a relative year; omit both when the month applies to any year.
- {"kind":"month","months_back":1} for a month counted back from today (1 = the month before today); use it without "month".
- {"kind":"day","year":2019,"month":6,"day":3} for an exact date.
- {"kind":"season","season":"summer","year":2018}; use "years_back" for a relative year; omit both when the season applies to any year. season is spring, summer, autumn or winter.
- {"kind":"recent","months":3} or {"kind":"recent","days":14} for "recent" / "last N".
- {"kind":"absolute","start":"2018-01-01","end_exclusive":"2021-01-01"} only for explicit dates or ranges; the end is exclusive.
A season together with its year (2018年夏天) is one condition: {"kind":"season","season":"summer","year":2018}."""

_RULES = """Rules:
- Do not invent dates, people, locations or constraints that the user did not state.
- Do not introduce unnecessary mandatory conditions: words such as 照片, 图片, 好看 are not conditions.
- Do not classify the request into a predefined category or intent; use open-ended concepts, not a fixed vocabulary.
- Do not combine independent semantic conditions into one retrieval query.
- Never generate SQL or code.
- Set `source_text` to the exact words of the request that justify the condition.
- Limits: at most 16 conditions, expression nesting depth at most 5, at most 3 retrieval queries per condition, at most 24 retrieval queries in total.
Return exactly one valid JSON object, without markdown fences or explanation, with this shape:"""

_COMPACT_RULES = """Rules:
- One condition per named thing; never merge two named things into one concept. Keep the user's meaning; do not invent facts, dates or constraints.
- `expression` = necessary conditions (AND by default, OR for alternatives, NOT for exclusions). 没有 / 不要 / 别: create the positive condition and wrap it in NOT; never a concept like 无人.
- Who does what / wears what / is with whom: add a relation condition. 在<地名>拍 / <地名>的: a place entity.
- Wishes introduced by 最好 / 最好是 / 优先 go to `preferences` only. Time of day (早上 / 晚上) is a semantic condition with facet attribute; a season (春 / 夏 / 秋 / 冬) is calendar time.
- Cameras are metadata (camera_make or camera_model, operator "contains"). Places that exist on a map are entities; visible scenes are semantic. Never output database ids, SQL or code.
- Describe time, never compute ranges: {"kind":"year","year":2019} | {"kind":"year","years_back":1} | {"kind":"month","month":1,"year":2019} | {"kind":"month","months_back":1} | {"kind":"season","season":"summer","year":2018} (year optional) | {"kind":"day","year":2019,"month":6,"day":3} | {"kind":"recent","months":3} | {"kind":"absolute","start":"2018-01-01","end_exclusive":"2021-01-01"}.
- At most 16 conditions, nesting depth at most 5, at most 3 retrieval queries per condition.
Return exactly one JSON object, no fences, shaped like:"""


def _dump(example: Dict[str, Any]) -> str:
    return json.dumps(example, ensure_ascii=False, separators=(",", ":"))


def build_system_prompt(preset: str = "full") -> str:
    """Static system prompt for the given preset."""
    if preset not in PRESETS:
        raise ValueError(f"unknown planner prompt preset {preset!r}")
    if preset == "compact":
        return "\n\n".join(
            [
                _ROLE,
                _TASK,
                _STRUCTURE,
                _KINDS,
                _COMPACT_RULES,
                _OUTPUT_SHAPE,
                _dump(_EXAMPLE_4),
                _dump(_EXAMPLE_2),
                _dump(_EXAMPLE_3),
            ]
        )
    return "\n\n".join(
        [
            _ROLE,
            _TASK,
            _STRUCTURE,
            _KINDS,
            _TIME,
            _RULES,
            _OUTPUT_SHAPE,
            "Example (structure only):\n" + _dump(_EXAMPLE_1),
            "Example with OR and NOT (structure only):\n" + _dump(_EXAMPLE_2),
            "Example with absence as NOT (structure only):\n" + _dump(_EXAMPLE_3),
            "Example with a relationship between conditions (structure only):\n" + _dump(_EXAMPLE_4),
        ]
    )


def build_user_prompt(query: str, *, now: datetime, timezone: str) -> str:
    """Dynamic part: the date and the request, appended after the static prefix."""
    local = now.astimezone(ZoneInfo(timezone))
    return (
        f"Today is {local:%Y-%m-%d} ({_WEEKDAYS[local.weekday()]}). Timezone: {timezone}.\n\n"
        f"Search request: {query}"
    )


def build_repair_prompts(query: str, raw_output: str, issues: list) -> Tuple[str, str]:
    """Prompts for the single allowed repair attempt."""
    problem = (
        "The output is not a valid plan. "
        + (
            "It is not valid JSON."
            if not issues
            else "It has these problems:\n- " + "\n- ".join(str(item) for item in issues)
        )
    )
    system = (
        "You repair the output of a photo search query planner. "
        "Return exactly one corrected JSON plan with the same schema, fixing only the listed problems. "
        "Keep every condition the request supports; do not add or drop requirements. "
        "No markdown fences, no explanation."
    )
    user = f"Search request: {query}\n\nPrevious output:\n{raw_output[:4000]}\n\n{problem}"
    return system, user


def prompt_fingerprint(preset: str) -> str:
    """Stable identifier of the rendered prompt (for cache keys and debug)."""
    return hashlib.sha256(build_system_prompt(preset).encode("utf-8")).hexdigest()[:16]


__all__ = [
    "PRESETS",
    "PROMPT_VERSION",
    "build_repair_prompts",
    "build_system_prompt",
    "build_user_prompt",
    "prompt_fingerprint",
]
