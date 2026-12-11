"""Vision Prompt V3 — Standard and Compact prompts over one data contract.

Both variants are built programmatically from :mod:`app.photo_understanding.contract`:
the Standard prompt injects the full JSON Schema, the Compact prompt injects a
generated skeleton of the *same* contract for models with a small output
budget. Neither variant is a tag prompt, and neither receives non-visual
facts (file name, path, capture time, GPS) that the model must not guess.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Optional

from .contract import PHOTO_UNDERSTANDING_SCHEMA_VERSION, contract_json_schema

#: Bumped whenever prompt wording changes in a way that invalidates analyses.
UNDERSTANDING_PROMPT_VERSION = "pu_v3.0.0"

PROMPT_VARIANT_STANDARD = "standard"
PROMPT_VARIANT_COMPACT = "compact"
UNDERSTANDING_PROMPT_VARIANTS = (PROMPT_VARIANT_STANDARD, PROMPT_VARIANT_COMPACT)

#: A V3 payload is larger than the legacy tag JSON; a smaller output budget
#: would truncate the JSON. The project setting is raised to this floor.
UNDERSTANDING_MIN_MAX_TOKENS: Dict[str, int] = {
    PROMPT_VARIANT_STANDARD: 2048,
    PROMPT_VARIANT_COMPACT: 1024,
}

# A complete V3 payload occasionally reaches the project budget. One adaptive
# retry is enough; this stays a retry ceiling, not an invitation to unbounded
# generation.
UNDERSTANDING_RETRY_MAX_TOKENS: Dict[str, int] = {
    PROMPT_VARIANT_STANDARD: 6144,
    PROMPT_VARIANT_COMPACT: 4096,
}


def resolve_understanding_token_budget(
    variant: str,
    *,
    max_tokens: int,
) -> tuple[int, int]:
    """Return ``(initial_tokens, retry_tokens)`` for one V3 analysis.

    The caller's project budget is never lowered below the contract floor. If
    it is already higher than the retry ceiling, it is retained unchanged.
    """
    resolved = resolve_prompt_variant(variant)
    initial = max(int(max_tokens or 0), UNDERSTANDING_MIN_MAX_TOKENS[resolved])
    retry = max(initial, UNDERSTANDING_RETRY_MAX_TOKENS[resolved])
    return initial, retry

#: Task type used when a project wants to override the V3 instruction text.
#: The JSON Schema is always injected by the program and never taken from the
#: template, so a template cannot weaken the data contract.
TASK_PHOTO_UNDERSTANDING_V3 = "photo_understanding_v3"

_DIMENSION_INSTRUCTIONS = """请独立分析以下维度：

1. 整体描述（caption）：使用具体、自然的中文描述图片内容，重点说明场景、人物、物体以及正在发生的事情。
2. 场景（scenes）：识别自然环境、室内外环境、建筑环境、背景及空间特征。
3. 对象（objects）：识别可辨认的人物、动物、物体、建筑、交通工具及其他视觉实体。为需要表达属性或关系的主要对象分配独立 id。
4. 活动（activities）：识别正在发生的动作、行为及事件。尽可能描述参与者、涉及对象和具体行为，而不是仅使用宽泛的活动名称。
5. 属性（objects[].attributes）：识别对象的颜色、外观、服装、状态及其他可见特征。对象属性必须绑定至对应对象，不能错误归属于其他对象。
6. 关系（relations）：识别对象之间可观察的空间关系、动作关系、参与关系及交互关系。区分主语、谓语和宾语。
7. 视觉属性（visual_attributes）：识别天气表现、光照、季节线索、环境状态和色彩特征，但不要将视觉线索视为已经确认的时间事实。
8. 氛围与构图（atmosphere、composition）：描述图片的视觉氛围、摄影风格、构图及景别。不得将氛围描述解释为人物真实的心理状态。
9. OCR（ocr）：准确记录图片中可以辨认的文字。不要补全无法识别的文字。
10. 地点线索（location_clues）：提取可见的地标、路牌、建筑及环境线索。不要猜测无法确认的真实地理位置。
11. 人物数量（people）：记录可见人物数量及判断状态。无法判断时使用 null，不要使用 0 代替未知。
12. 图片质量（quality）：描述清晰度、曝光、遮挡及影响识别可靠性的因素。"""

_CONSTRAINTS = """重要约束：

- 所有语义概念使用自然语言自由表达，不使用固定领域分类词典。
- 保留具体且有区分度的信息，不要用大量宽泛词汇替代真实视觉内容。
- 不要为了丰富搜索关键词而添加图片中不存在的对象或活动。
- 不要根据人物外貌猜测真实姓名或身份。
- 不要推测无法观察的拍摄时间、GPS、真实事件背景。
- 不要将多个对象同时出现直接解释为它们存在特定关系。
- 对每条关键语义证据提供相应的置信度或不确定状态。
- 区分已观察（observed）、推测（inferred）、不确定（uncertain）、未检测到（not_detected）和未分析（not_analyzed）。
- 优先保证识别准确性，而不是输出数量。
- 仅使用提供的 JSON Schema，输出一个完整且合法的 JSON 对象。
- 不要输出 Markdown、解释、分析过程或多个 JSON 对象。"""

_CONTRACT_NOTES = """数据契约说明：

- objects 中需要表达属性或关系的对象必须有局部唯一 id（如 o1、o2）；activities 使用 a1、a2。
- objects[].kind 标注对象类别：person / animal / vehicle / building / other。
- activities.participants、activities.objects、relations.subject、relations.object 只能引用 objects 中已存在的 id。
- objects[].attributes 只描述该对象自身的可见属性，不能把属性归属给其他对象。
- 每条证据的 status 取值：observed（直接可见）、inferred（由可见线索推断）、uncertain（不确定）、not_detected（已检查但未发现）、not_analyzed（未分析）。confidence 为 0 到 1 的数字，无法给出时省略。
- people.visible_count 是可见人数；无法判断时必须为 null，并用 people.count_status 说明，严禁用 0 表示未知。
- ocr.status 为 not_detected 表示已检查但画面中没有可辨认文字。
- objects[].region 可选：对象在画面中的归一化位置 {"x","y","width","height"}，取值 0 到 1；无法可靠定位时省略。"""

_OUTPUT_RULES = """输出规则：

- 只输出一个 JSON 对象。
- 输出的第一个字符必须是 {，最后一个字符必须是 }。
- 不要输出 Markdown 代码块，不要输出解释、推理过程或 JSON 之外的任何文字。"""

_COMPACT_DIMENSION_INSTRUCTIONS = """请把图片中的可见信息转换为可检索的视觉语义证据，按以下维度独立分析：

- caption：具体、自然的中文整体描述（场景、人物、物体、正在发生的事）。
- scenes：自然环境/室内外/建筑/背景。
- objects：可辨认的人物、动物、物体、建筑、交通工具；需要表达属性或关系的主要对象分配独立 id，并用 kind 标注 person/animal/vehicle/building/other。
- activities：正在发生的动作与事件，写明 participants 与 objects 引用的对象 id。
- objects[].attributes：只属于该对象的颜色、外观、服装、状态。
- relations：对象之间可观察的空间/动作/参与/交互关系（subject、predicate、object）。
- visual_attributes：天气、光照、季节线索、色彩特征（不是已确认的时间事实）。
- atmosphere / composition：视觉氛围、摄影风格、构图、景别（不是人物真实心理）。
- ocr：只记录可辨认的文字，不补全。
- location_clues：可见的地标、路牌、建筑线索，不猜测真实地理位置。
- people：可见人数及状态；无法判断时 visible_count 必须为 null。
- quality：清晰度、曝光、遮挡等影响识别可靠性的因素。"""

_COMPACT_CONSTRAINTS = """重要约束：

- 概念用自然语言自由表达，不使用固定分类词典；只写画面中真实可见的内容，不为了丰富结果而添加不存在的事物。
- 不要根据人物外貌猜测真实姓名或身份；不要推测无法观察的拍摄时间、GPS、真实事件背景；对象同时出现不等于存在特定关系。
- 每条关键证据给出 confidence（0 到 1）或 status：observed / inferred / uncertain / not_detected / not_analyzed。
- people.visible_count 无法判断时必须为 null，不要用 0 表示未知。
- 优先保证准确，而不是数量。只输出符合给定结构的完整 JSON 对象，不要 Markdown、解释或推理过程。"""

_COMPACT_CONTRACT_NOTES = """契约要点：

- 对象 id 形如 o1、o2，活动 id 形如 a1；activities.participants / activities.objects / relations.subject / relations.object 只能引用已存在的对象 id。
- 属性只写在所属对象的 attributes 里，不能归属给其他对象。
- status：observed（直接可见）、inferred（由线索推断）、uncertain（不确定）、not_detected（已检查未发现）、not_analyzed（未分析）。
- objects[].region 可选，归一化位置 {"x","y","width","height"}，无法可靠定位时省略。
- 下方 shape 中带 ? 的字段可省略（键名或值里带 ? 均表示可选）；[ ] 表示数组，{ } 表示对象，"…" 表示自然语言文本。"""

#: Skeleton of the contract used by the Compact prompt. A unit test pins every
#: key to a field of the Pydantic contract so the two cannot drift apart.
_CONTRACT_SHAPE: Dict[str, Any] = {
    "schema_version": "3.0",
    "caption": "整体描述",
    "scenes": [{"concept": "…", "description": "…?", "confidence": "0~1?", "status": "…?"}],
    "objects": [
        {
            "id": "o1",
            "concept": "…",
            "kind": "person|animal|vehicle|building|other?",
            "description": "…?",
            "confidence": "0~1?",
            "status": "…?",
            "attributes": [{"name": "…", "value": "…", "confidence": "0~1?", "status": "…?"}],
            "region": {"x": "0~1?", "y": "0~1?", "width": "0~1?", "height": "0~1?"},
        }
    ],
    "activities": [
        {
            "id": "a1",
            "concept": "…",
            "description": "…?",
            "participants": ["对象id"],
            "objects": ["对象id"],
            "confidence": "0~1?",
            "status": "…?",
        }
    ],
    "relations": [
        {
            "subject": "对象id",
            "predicate": "…",
            "object": "对象id",
            "evidence": "…?",
            "confidence": "0~1?",
            "status": "…?",
        }
    ],
    "visual_attributes": [{"concept": "…", "description": "…?", "confidence": "0~1?", "status": "…?"}],
    "atmosphere": [{"concept": "…", "description": "…?", "confidence": "0~1?", "status": "…?"}],
    "composition": {"description": "…?", "shot_type": "…?"},
    "people": {"visible_count": "整数或null", "count_status": "observed|inferred|uncertain|not_analyzed"},
    "ocr": {
        "status": "observed|not_detected|uncertain|not_analyzed",
        "items": [{"text": "…", "confidence": "0~1?", "status": "…?"}],
    },
    "location_clues": [{"concept": "…", "evidence": "…?", "confidence": "0~1?", "status": "…?"}],
    "quality": {"description": "…?", "tags?": ["…"], "limitations?": ["…"]},
}


class UnknownPromptVariantError(ValueError):
    """Raised for a prompt variant that is not part of the contract."""


def resolve_prompt_variant(variant: Optional[str]) -> str:
    normalized = str(variant or PROMPT_VARIANT_STANDARD).strip().lower()
    if normalized == "compact":
        return PROMPT_VARIANT_COMPACT
    if normalized in ("", "standard"):
        return PROMPT_VARIANT_STANDARD
    raise UnknownPromptVariantError(
        f"Unknown photo understanding prompt variant '{variant}'; "
        f"expected one of {', '.join(UNDERSTANDING_PROMPT_VARIANTS)}"
    )


def contract_shape_text() -> str:
    """Compact skeleton of the contract (Compact variant only)."""
    return json.dumps(_CONTRACT_SHAPE, ensure_ascii=False, separators=(",", ":"))


def contract_schema_text() -> str:
    """Full JSON Schema of the contract (Standard variant / structured output)."""
    return json.dumps(contract_json_schema(), ensure_ascii=False, separators=(",", ":"))


def _schema_digest() -> str:
    return hashlib.sha256(contract_schema_text().encode("utf-8")).hexdigest()[:12]


def _custom_block(custom_instructions: str) -> str:
    text = (custom_instructions or "").strip()
    # Template variables are neutralized: the vision model must not receive
    # file names, paths, capture time or GPS as facts it could echo back.
    text = re.sub(r"\{\{\s*[a-zA-Z_][a-zA-Z0-9_]*\s*\}\}", "", text).strip()
    return f"\n\n项目补充要求（不得放宽以上约束与数据契约）：\n{text}" if text else ""


def build_understanding_system_prompt(
    variant: str = PROMPT_VARIANT_STANDARD,
    *,
    custom_instructions: str = "",
) -> str:
    """System prompt for one variant. The JSON contract is always injected."""
    resolved = resolve_prompt_variant(variant)
    if resolved == PROMPT_VARIANT_COMPACT:
        body = "\n\n".join([_COMPACT_DIMENSION_INSTRUCTIONS, _COMPACT_CONSTRAINTS, _COMPACT_CONTRACT_NOTES])
        schema_block = "数据结构（shape，必须遵守的字段与类型）：\n" + contract_shape_text()
    else:
        body = "\n\n".join([_DIMENSION_INSTRUCTIONS, _CONSTRAINTS, _CONTRACT_NOTES])
        schema_block = "JSON Schema（必须严格遵守）：\n" + contract_schema_text()

    intro = (
        "你是一个为个人照片库提供语义搜索能力的视觉理解模型。\n"
        "你的任务不是简单分类图片，也不是仅生成标签，"
        "而是将图片中的可见信息转换为结构化、可检索、可验证的视觉语义证据。"
    )
    return "\n\n".join([intro, body, schema_block, _OUTPUT_RULES, _custom_block(custom_instructions)]).rstrip()


def build_understanding_user_prompt(*, custom_instructions: str = "") -> str:
    """User prompt. Deliberately carries no file name, path, time or GPS."""
    return (
        "请分析这张图片，并将可见信息转换为符合给定数据契约的 JSON 证据。"
        "所有文本字段使用简体中文。只返回 JSON。" + _custom_block(custom_instructions)
    )


def build_understanding_retry_user_prompt(*, error_summary: str = "") -> str:
    detail = f"\n上一次输出的问题：{error_summary.strip()[:300]}" if error_summary else ""
    return (
        "上一次输出不是一个完整、合法且符合数据契约的 JSON 对象。"
        f"{detail}\n"
        "请重新分析图片并只输出一个完整的 JSON 对象：第一个字符必须是 {，最后一个字符必须是 }，"
        "包含所有必需字段，对象引用必须有效，无法判断的人数使用 null。"
        "不要输出 Markdown、解释或推理过程。"
    )


def resolve_understanding_prompt_version(
    variant: str = PROMPT_VARIANT_STANDARD,
    *,
    template_id: Optional[int] = None,
    template_version: Optional[int] = None,
) -> str:
    """Stable identity of the exact prompt that produced an analysis."""
    resolved = resolve_prompt_variant(variant)
    parts = [UNDERSTANDING_PROMPT_VERSION, resolved, f"schema:{_schema_digest()}"]
    if template_id is not None:
        parts.append(f"tpl:{template_id}@v{template_version if template_version is not None else 0}")
    return "+".join(parts)


def understanding_contract_version() -> str:
    return PHOTO_UNDERSTANDING_SCHEMA_VERSION
