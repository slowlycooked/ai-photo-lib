"""Named prompt presets for the LLM query planner.

A preset bundles the system prompt and the user prompt template used with the
V2 planner contract. ``full`` is the default prompt set and lives next to the
planner itself (``llm_query_planner``); the presets defined here are named
alternatives a planner route can ask for.

``compact`` exists for large local models: its static part is short enough to
stay inside the prompt-cache prefix such a model can reuse between requests, so
a new query only evaluates its own tokens. The project's own prompts, when
configured, always win over a preset.
"""
from __future__ import annotations

PLANNER_PROMPT_PRESET_FULL = "full"
PLANNER_PROMPT_PRESET_COMPACT = "compact"
DEFAULT_PLANNER_PROMPT_PRESET = PLANNER_PROMPT_PRESET_FULL

PLANNER_PROMPT_PRESET_PARAM = "planner_prompt_preset"
"""Key inside an AI service profile's ``model_params_json`` that selects a preset."""

_COMPACT_SYSTEM_PROMPT = (
    "你是照片搜索 Query Planner。把用户查询转成 QueryPlan V2 JSON。"
    "时间、地点、人物、相机是事实约束，放 filters；物体、场景、活动、视觉属性放 lexical/semantic/visual。"
    "纯事实查询的 semantic 留空。相对日期按 current_date 换算成 YYYY-MM-DD 的半开区间。"
    "只输出非空字段，一行 JSON，不输出解释。"
    "查询中出现的地名（城市、地区、国家）必须写入 filters.locations。"
)

# The query goes last so that everything before it is a reusable prompt prefix.
_COMPACT_USER_PROMPT_TEMPLATE = (
    "current_date: {{today}}\ntimezone: {{timezone}}\n\nquery: {{query}}\n"
)

_NAMED_PRESETS: dict[str, dict[str, str]] = {
    PLANNER_PROMPT_PRESET_COMPACT: {
        "system_prompt": _COMPACT_SYSTEM_PROMPT,
        "prompt_template": _COMPACT_USER_PROMPT_TEMPLATE,
    },
}


def normalise_planner_prompt_preset(value: object) -> str:
    """Return a known preset name; blank values mean the default preset."""
    name = str(value or "").strip().lower()
    return name or DEFAULT_PLANNER_PROMPT_PRESET


def get_planner_prompt_preset(name: object) -> dict[str, str] | None:
    """Return the prompts of a named preset.

    ``None`` means "no named preset": either the default ``full`` preset or a
    name this build does not know, in which case the caller falls back to the
    default prompts.
    """
    return _NAMED_PRESETS.get(normalise_planner_prompt_preset(name))


def is_known_planner_prompt_preset(name: object) -> bool:
    normalised = normalise_planner_prompt_preset(name)
    return normalised == DEFAULT_PLANNER_PROMPT_PRESET or normalised in _NAMED_PRESETS
