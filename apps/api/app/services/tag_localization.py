from __future__ import annotations

import re
import unicodedata

_TAG_ALIAS_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("夜晚", ("night", "nighttime", "夜", "夜景", "夜色")),
    ("建筑", ("architecture", "建筑物")),
    ("塔", ("tower", "塔楼")),
    ("楼", ("building", "大楼", "楼宇")),
    ("传统", ("traditional", "traditional_style", "古风")),
    ("清晰", ("clear",)),
    ("高清", ("high quality", "high_quality", "hd", "sharp")),
    ("城市", ("city", "urban")),
    ("室内", ("indoor", "inside")),
    ("户外", ("outdoor", "outside")),
    ("海边", ("beach", "seaside", "shore")),
    ("大海", ("sea", "ocean")),
    ("山", ("mountain", "hill")),
    ("森林", ("forest", "woods")),
    ("动物园", ("zoo", "animal park", "wildlife park")),
    ("船", ("boat", "ship")),
    ("划船", ("boating", "rowing", "boat ride")),
    ("开船", ("sailing",)),
    ("皮划艇", ("kayaking", "kayak")),
    ("独木舟", ("canoeing", "canoe")),
    ("徒步", ("hiking", "trekking")),
    ("露营", ("camping",)),
    ("旅行", ("travel", "trip", "tourism")),
    ("度假", ("vacation", "holiday")),
    ("人像", ("portrait",)),
    ("合影", ("group photo", "group", "group shot")),
    ("家庭", ("family",)),
    ("孩子", ("child", "children", "kid", "kids")),
    ("猫", ("cat",)),
    ("狗", ("dog",)),
    ("汽车", ("car",)),
    ("自行车", ("bicycle", "bike", "cycling")),
    ("食物", ("food",)),
    ("餐厅", ("restaurant", "dining")),
    ("日出", ("sunrise",)),
    ("日落", ("sunset",)),
    ("爸爸", ("father", "dad", "daddy")),
    ("妈妈", ("mother", "mom", "mum")),
    ("女儿", ("daughter",)),
    ("儿子", ("son",)),
    ("亲子", ("parent child", "parent-child", "parent and child")),
)

_WS_RE = re.compile(r"\s+")
_SEP_RE = re.compile(r"[_\-]+")


# Simplified/Traditional character pairs that commonly differ in East Asian
# place names and travel captions (e.g. 台湾 ↔ 臺灣, 冲绳 ↔ 沖縄). The mapping
# is deliberately char-level and curated: it is used ONLY to expand query
# terms for recall/matching — stored tags, captions and location fields are
# never rewritten.
_SCRIPT_VARIANT_MAP: dict[str, str] = {
    "台": "臺", "湾": "灣", "东": "東", "门": "門", "广": "廣", "马": "馬",
    "来": "來", "亚": "亞", "兰": "蘭", "乌": "烏", "鲁": "魯", "龙": "龍",
    "宁": "寧", "苏": "蘇", "关": "關", "环": "環", "庆": "慶", "阳": "陽",
    "云": "雲", "贵": "貴", "岛": "島", "屿": "嶼", "岭": "嶺", "桥": "橋",
    "县": "縣", "区": "區", "镇": "鎮", "乡": "鄉", "冲": "沖", "绳": "縄",
    "汉": "漢", "沧": "滄", "滨": "濱", "泽": "澤", "长": "長", "铁": "鐵",
    "机": "機", "场": "場", "车": "車", "馆": "館", "厅": "廳", "楼": "樓",
    "宾": "賓", "乐": "樂", "温": "溫", "国": "國", "图": "圖", "园": "園",
    "开": "開", "强": "強", "归": "歸", "当": "當", "悬": "懸", "战": "戰",
    "户": "戶", "摄": "攝", "数": "數", "无": "無", "旧": "舊", "晋": "晉",
    "杨": "楊", "极": "極", "梦": "夢", "气": "氣", "汇": "匯", "沟": "溝",
    "灯": "燈", "烟": "煙", "爱": "愛", "狮": "獅", "猫": "貓", "现": "現",
    "电": "電", "画": "畫", "盘": "盤", "笔": "筆", "简": "簡", "经": "經",
    "绿": "綠", "艺": "藝", "节": "節", "蓝": "藍", "见": "見", "观": "觀",
    "记": "記", "讲": "講", "许": "許", "诗": "詩", "贝": "貝", "贺": "賀",
    "轨": "軌", "转": "轉", "轻": "輕", "辉": "輝", "边": "邊", "达": "達",
    "运": "運", "遗": "遺", "邮": "郵", "银": "銀", "锅": "鍋", "闪": "閃",
    "阁": "閣", "队": "隊", "风": "風", "飞": "飛", "饭": "飯", "饮": "飲",
    "驿": "驛", "骑": "騎", "鸟": "鳥", "鸡": "雞", "鸭": "鴨", "韩": "韓",
    "页": "頁", "顶": "頂", "静": "靜", "伞": "傘", "岁": "歲", "处": "處",
    "峡": "峽", "庙": "廟", "壮": "壯", "总": "總", "断": "斷", "扩": "擴",
    "摆": "擺", "术": "術", "标": "標", "构": "構", "毕": "畢", "淀": "澱",
    "灿": "燦", "猎": "獵", "玛": "瑪", "缆": "纜", "编": "編", "缘": "緣",
    "芦": "蘆", "荐": "薦", "莲": "蓮", "营": "營", "蚝": "蠔", "装": "裝",
}

_SCRIPT_VARIANT_TO_SIMPLIFIED: dict[str, str] = {
    traditional: simplified
    for simplified, traditional in _SCRIPT_VARIANT_MAP.items()
}

# Location synonym groups: the same place written in different scripts or
# languages. Query-side expansion only — ingestion canonicalization
# (to_chinese_tag) is intentionally unaffected.
_LOCATION_ALIAS_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("台湾", ("臺灣", "台灣", "Taiwan")),
    ("台北", ("臺北", "Taipei")),
    ("台中", ("臺中", "Taichung")),
    ("台南", ("臺南", "Tainan")),
    ("高雄", ("Kaohsiung",)),
    ("日本", ("Japan",)),
    ("东京", ("東京", "Tokyo")),
    ("大阪", ("Osaka",)),
    ("京都", ("Kyoto",)),
    ("冲绳", ("沖縄", "Okinawa")),
    ("北海道", ("Hokkaido",)),
    ("中国", ("中國", "China")),
    ("上海", ("Shanghai",)),
    ("北京", ("Beijing",)),
    ("香港", ("Hong Kong", "HK")),
    ("澳门", ("澳門", "Macau", "Macao")),
    ("泰国", ("泰國", "Thailand")),
    ("新加坡", ("Singapore",)),
    ("韩国", ("韓國", "Korea", "South Korea")),
    ("越南", ("Vietnam", "Việt Nam")),
    ("马来西亚", ("馬來西亞", "Malaysia")),
    ("印度尼西亚", ("Indonesia", "印尼")),
)


def to_traditional_script(text: str) -> str:
    return "".join(_SCRIPT_VARIANT_MAP.get(ch, ch) for ch in text)


def to_simplified_script(text: str) -> str:
    return "".join(_SCRIPT_VARIANT_TO_SIMPLIFIED.get(ch, ch) for ch in text)


def script_variants(text: str) -> list[str]:
    """Return *text* plus its other-script variants (simplified/traditional)."""
    normalized = normalize_text(text)
    if not normalized:
        return []
    variants = [normalized]
    traditional = to_traditional_script(normalized)
    if traditional not in variants:
        variants.append(traditional)
    # Round-trip through simplified to cover mixed-script terms such as 台灣.
    simplified = to_simplified_script(normalized)
    if simplified not in variants:
        variants.append(simplified)
    return variants


def _build_location_group_members() -> dict[str, list[str]]:
    members_by_key: dict[str, list[str]] = {}
    for canonical, aliases in _LOCATION_ALIAS_GROUPS:
        members: list[str] = []
        for value in (canonical, *aliases):
            for variant in script_variants(value):
                if variant not in members:
                    members.append(variant)
        for member in members:
            members_by_key[_alias_key(member)] = members
    return members_by_key


def normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).strip()
    value = _SEP_RE.sub(" ", value)
    value = _WS_RE.sub(" ", value)
    return value


def _alias_key(text: str) -> str:
    return normalize_text(text).casefold()


_ALIAS_TO_CANONICAL_ZH: dict[str, str] = {}
_CANONICAL_TO_ALIASES: dict[str, set[str]] = {}

for canonical, aliases in _TAG_ALIAS_GROUPS:
    canonical_norm = normalize_text(canonical)
    group = {canonical_norm}
    for alias in aliases:
        alias_norm = normalize_text(alias)
        if alias_norm:
            group.add(alias_norm)
    _CANONICAL_TO_ALIASES[canonical_norm] = group
    for alias in group:
        _ALIAS_TO_CANONICAL_ZH[_alias_key(alias)] = canonical_norm


_LOCATION_GROUP_MEMBERS: dict[str, list[str]] = _build_location_group_members()


def to_chinese_tag(text: str) -> str:
    normalized = normalize_text(text)
    if not normalized:
        return ""
    return _ALIAS_TO_CANONICAL_ZH.get(_alias_key(normalized), normalized)


def expand_term_aliases(text: str) -> list[str]:
    normalized = normalize_text(text)
    if not normalized:
        return []

    ordered: list[str] = []

    def _add(value: str) -> None:
        if value and value not in ordered:
            ordered.append(value)

    canonical = _ALIAS_TO_CANONICAL_ZH.get(_alias_key(normalized))
    if canonical:
        aliases = _CANONICAL_TO_ALIASES.get(canonical, {canonical})
        # Put the user-facing term first, then the Chinese canonical, then the rest.
        for candidate in (normalized, canonical, *sorted(aliases)):
            _add(candidate)
    else:
        _add(normalized)

    # Location groups: expand place names to their script/language variants so
    # that "台湾" also matches stored "臺灣" or caption text like "Taiwan".
    for member in expand_place_aliases(normalized):
        _add(member)

    # Script variants for every entry (covers group members and generic terms
    # written in the other script, e.g. query 臺北 matching caption 台北).
    for value in list(ordered):
        for variant in script_variants(value):
            _add(variant)

    return ordered


def expand_place_aliases(text: str) -> list[str]:
    """Expand a place term into its script/language variants.

    Falls back to plain script variants for unknown places, so any location
    word still matches its traditional/simplified spelling.
    """
    normalized = normalize_text(text)
    if not normalized:
        return []
    members = _LOCATION_GROUP_MEMBERS.get(_alias_key(normalized))
    if members:
        return list(members)
    return script_variants(normalized)
