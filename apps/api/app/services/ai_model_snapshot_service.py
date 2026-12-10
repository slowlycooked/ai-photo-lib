"""Read-only snapshot of the AI models a project actually runs with.

The PC settings page shows the configuration that is in effect and hands it to
a development agent, so this module:

* reads the same resolvers and defaults the runtime uses. The create-on-read
  helpers are never called, so opening the page writes nothing;
* names, for every value, where it comes from: ``project_override``,
  ``system_default`` (inherited from the system route or the global defaults)
  or ``fallback`` (used because the preferred value was missing or unusable);
* exposes values from a fixed whitelist only. API keys, tokens, request
  headers and the credentials part of a URL never leave this module.

Parameter values keep their type: ``0`` and ``false`` are real values. Only
``None`` means "not provided" and always carries a reason.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import settings as global_settings
from ..models.ai import (
    ProjectAISettings,
    ProjectEmbeddingSettings,
    ProjectPromptTemplate,
    ProjectQueryPlannerSettings,
)
from ..models.project import Project
from ..models.project_search_settings import ProjectSearchSettings
from ..models.user import AIServiceProfile
from .project_ai_service import TASK_IMAGE_ANALYSIS, _default_endpoint_url, build_default_template
from .project_query_planner_settings_service import (
    DEFAULT_PLANNER_TIMEOUT_SECONDS,
    ROUTE_SOURCE_ENV,
    ROUTE_SOURCE_PROJECT_CUSTOM,
    ROUTE_SOURCE_PROJECT_PROFILE,
    ROUTE_SOURCE_SYSTEM_ROUTE,
    get_system_planner_route_profile,
    planner_prompt_preset_for_profile,
)
from .project_search_settings_service import get_or_create_project_search_settings
from .search.settings_resolver import SearchSettingsResolver
from .search.v3.settings import DEFAULT_SEARCH_ENGINE_VERSION
from .semantic_index_service import DEFAULT_EMBEDDING_BATCH_SIZE, resolve_semantic_embedding_batch_size
from .vlm_client import VLM_REQUEST_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

SNAPSHOT_VERSION = 1

CAPABILITY_VISION = "vision"
CAPABILITY_EMBEDDING = "embedding"
CAPABILITY_QUERY_PLANNER = "query_planner"
CAPABILITY_SEARCH = "search"

CAPABILITY_LABELS = {
    CAPABILITY_VISION: "图片理解",
    CAPABILITY_EMBEDDING: "向量检索",
    CAPABILITY_QUERY_PLANNER: "查询理解",
    CAPABILITY_SEARCH: "搜索引擎",
}

# How the configuration read went. "configured" only says the configuration
# could be read; whether a service answers is a separate status that this
# snapshot does not probe.
STATUS_CONFIGURED = "configured"
STATUS_NOT_CONFIGURED = "not_configured"
STATUS_NO_DATA = "no_data"
STATUS_ERROR = "error"

STATUS_LABELS = {
    STATUS_CONFIGURED: "配置已读取",
    STATUS_NOT_CONFIGURED: "未配置",
    STATUS_NO_DATA: "暂无数据",
    STATUS_ERROR: "读取失败",
}

SOURCE_PROJECT_OVERRIDE = "project_override"
SOURCE_SYSTEM_DEFAULT = "system_default"
SOURCE_FALLBACK = "fallback"

SOURCE_LABELS = {
    SOURCE_PROJECT_OVERRIDE: "项目覆盖",
    SOURCE_SYSTEM_DEFAULT: "系统默认",
    SOURCE_FALLBACK: "回退配置",
}

_ENV_DEFAULT_DETAIL = "环境默认值"
_BUILTIN_DEFAULT_DETAIL = "内置默认值"
_LEGACY_PLANNER_DETAIL = "项目搜索参数里的旧版 Planner 配置"
_ROUTE_TIMEOUT_DETAIL = "沿用 Planner 路由的超时设置"

#: Value in effect, its origin (``None`` when unknown) and a readable detail.
FieldOrigin = Tuple[Any, Optional[str], Optional[str]]

_SECRET_KEY_PARTS = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "authorization",
    "access_token",
    "private_key",
)
_REDACTED = "***"


# ── Public API ────────────────────────────────────────────────────────────────


def build_project_effective_settings(db: Session, project: Project) -> Dict[str, Any]:
    """Project settings for the read-only model page.

    ``capabilities`` is the model snapshot the page renders. ``search`` and
    ``ai`` keep the older per-field view for backward compatibility, with
    credentials removed.
    """
    payload: Dict[str, Any] = {"search": {}, "ai": {}}
    try:
        legacy = SearchSettingsResolver.resolve_effective_with_sources(db, project.id)
        payload["search"] = _public_settings(legacy.get("search") or {})
        payload["ai"] = {
            group: _public_settings(fields or {})
            for group, fields in (legacy.get("ai") or {}).items()
        }
    except Exception as exc:  # noqa: BLE001 - the model snapshot must survive a legacy read failure
        _recover(db, exc, what="legacy effective settings", project_id=project.id)
        payload["warnings"] = ["旧版参数明细读取失败；模型快照不受影响。"]

    payload.update(
        {
            "snapshot_version": SNAPSHOT_VERSION,
            "generated_at": _now(),
            "project": {"id": int(project.id), "name": project.name},
            "capabilities": build_capability_snapshots(db, project.id),
        }
    )
    return payload


def build_capability_snapshots(db: Session, project_id: int) -> List[Dict[str, Any]]:
    """One snapshot per capability. A capability that cannot be read is
    reported as such instead of hiding the others."""
    builders: Tuple[Tuple[str, Callable[[Session, int], Dict[str, Any]]], ...] = (
        (CAPABILITY_VISION, _project_vision),
        (CAPABILITY_EMBEDDING, _project_embedding),
        (CAPABILITY_QUERY_PLANNER, _project_planner),
        (CAPABILITY_SEARCH, _project_search),
    )
    snapshots: List[Dict[str, Any]] = []
    for capability, builder in builders:
        try:
            snapshot = builder(db, project_id)
        except Exception as exc:  # noqa: BLE001 - one unreadable capability must not hide the rest
            logger.warning(
                "AI model snapshot failed for one capability. project_id=%s capability=%s error=%s",
                project_id,
                capability,
                type(exc).__name__,
            )
            _recover(db, exc, what=f"{capability} snapshot", project_id=project_id)
            snapshot = _capability(
                capability,
                status=STATUS_ERROR,
                issues=[{"code": "read_failed", "message": "读取这项配置时出错，请刷新重试。"}],
            )
        snapshots.append(_finish(snapshot))
    return snapshots


def build_system_defaults(db: Session) -> Dict[str, Any]:
    """What an unconfigured project inherits: global defaults and system AI
    services. Read-only; nothing here probes a service."""
    try:
        profiles = _all_profiles(db)
        route = get_system_planner_route_profile(db)
    except Exception as exc:  # noqa: BLE001
        _recover(db, exc, what="system AI defaults", project_id=None)
        raise

    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "generated_at": _now(),
        "capabilities": [
            _finish(_system_vision()),
            _finish(_system_embedding()),
            _finish(_system_planner(route)),
            _finish(_system_search()),
        ],
        "ai_services": [_ai_service_entry(profile) for profile in profiles],
        "planner_route": (
            {"profile_id": int(route.id), "name": route.name, "is_active": True}
            if route is not None
            else None
        ),
    }


# ── Redaction ─────────────────────────────────────────────────────────────────


def redact_url(url: Optional[str]) -> Optional[str]:
    """Return a URL without anything that can carry credentials.

    User-info, query string and fragment are removed: all three are places
    where an API key is commonly passed. A string that is not a URL is kept
    only when it carries no credential-like marker.
    """
    text = str(url or "").strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return _REDACTED
    if not parts.scheme or not parts.netloc:
        lowered = text.lower()
        if "@" in text or any(marker in lowered for marker in ("api_key", "apikey", "token", "secret")):
            return _REDACTED
        return text[:200]
    host = parts.netloc.rsplit("@", 1)[-1]
    if host != parts.netloc:
        host = f"{_REDACTED}@{host}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))[:200]


def is_secret_setting_key(key: str) -> bool:
    """True for setting names whose value is a credential."""
    lowered = str(key).lower()
    if lowered == "token" or lowered.endswith("_token"):
        return True
    return any(part in lowered for part in _SECRET_KEY_PARTS)


def _public_settings(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Per-field settings view without credential fields; URLs are redacted."""
    public: Dict[str, Any] = {}
    for key, entry in fields.items():
        if is_secret_setting_key(key):
            continue
        if not isinstance(entry, dict) or "value" not in entry:
            continue
        value = entry.get("value")
        if isinstance(value, str) and str(key).lower().endswith(("_url", "endpoint")):
            value = redact_url(value)
        public[key] = {"value": value, "source": entry.get("source")}
    return public


# ── Project snapshot builders ─────────────────────────────────────────────────


def _project_vision(db: Session, project_id: int) -> Dict[str, Any]:
    row = db.query(ProjectAISettings).filter(ProjectAISettings.project_id == project_id).first()
    defaults = _vision_creation_defaults()
    issues: List[Dict[str, str]] = []
    notes: List[str] = []

    profile = (
        _bound_profile(db, row.ai_service_profile_id, CAPABILITY_VISION, issues, consequence="图片理解任务会失败")
        if row is not None
        else None
    )

    if profile is not None:
        detail = f"项目绑定的 AI 服务「{profile.name}」"
        provider_origin: FieldOrigin = (_text(profile.provider) or defaults["provider"], SOURCE_PROJECT_OVERRIDE, detail)
        endpoint_origin: FieldOrigin = (_text(profile.endpoint_url), SOURCE_PROJECT_OVERRIDE, detail)
        model, model_source, model_detail = _text(profile.model_name), SOURCE_PROJECT_OVERRIDE, detail
    elif row is not None:
        provider_origin = _inherited(stored=row.provider, default=defaults["provider"])
        endpoint_origin = _inherited(stored=row.endpoint_url, default=defaults["endpoint_url"])
        model, model_source, model_detail = _inherited(stored=row.model_name, default=defaults["model_name"])
    else:
        provider_origin = (defaults["provider"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL)
        endpoint_origin = (defaults["endpoint_url"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL)
        model, model_source, model_detail = defaults["model_name"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL
        notes.append("项目尚未保存图片理解配置，运行时按全局默认值初始化。")

    def sampled(key: str) -> FieldOrigin:
        if row is None:
            return defaults[key], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL
        return _inherited(stored=getattr(row, key), default=defaults[key])

    prompt_version, prompt_source, prompt_detail, prompt_issues = _vision_prompt_version(db, project_id, row)
    issues.extend(prompt_issues)

    parameters = [
        _parameter("model_id", "模型 ID", model, model_source, model_detail),
        _parameter("provider", "服务类型", *provider_origin),
        _parameter("endpoint", "服务地址", *endpoint_origin),
        _parameter("temperature", "温度", *sampled("temperature")),
        _parameter("top_p", "Top-p", *sampled("top_p")),
        _parameter("max_tokens", "最大输出", *sampled("max_tokens"), unit="tokens"),
        _parameter("retry_count", "失败重试", *sampled("retry_count"), unit="次"),
        _parameter(
            "request_timeout",
            "请求超时",
            VLM_REQUEST_TIMEOUT_SECONDS,
            SOURCE_SYSTEM_DEFAULT,
            "程序内置固定值，项目不可改",
            unit="秒",
        ),
        _parameter("prompt_version", "Prompt 版本", prompt_version, prompt_source, prompt_detail),
    ]
    if row is not None:
        parameters.extend(_vision_understanding_parameters(row))

    if not _text(model):
        notes.append("未配置可用的图片理解模型。")

    return _capability(
        CAPABILITY_VISION,
        status=STATUS_CONFIGURED if _text(model) else STATUS_NOT_CONFIGURED,
        model_id=model,
        provider=provider_origin[0],
        endpoint=endpoint_origin[0],
        source=model_source,
        source_detail=model_detail,
        parameters=parameters,
        issues=issues,
        notes=notes,
    )


def _project_embedding(db: Session, project_id: int) -> Dict[str, Any]:
    row = db.query(ProjectEmbeddingSettings).filter(ProjectEmbeddingSettings.project_id == project_id).first()
    if row is None:
        return _capability(
            CAPABILITY_EMBEDDING,
            status=STATUS_NOT_CONFIGURED,
            notes=["项目尚未建立向量检索配置；运行时向量检索与索引会失败，直到保存项目 Embedding 配置。"],
        )

    issues: List[Dict[str, str]] = []
    if not row.enabled:
        issues.append(
            {"code": "disabled", "message": "项目已停用 Embedding；运行时向量检索与索引会失败。"}
        )
    profile = _bound_profile(
        db, row.ai_service_profile_id, CAPABILITY_EMBEDDING, issues, consequence="向量检索与索引会失败"
    )
    defaults = _embedding_creation_defaults()

    if profile is not None:
        detail = f"项目绑定的 AI 服务「{profile.name}」"
        provider_origin: FieldOrigin = (_text(profile.provider) or defaults["provider"], SOURCE_PROJECT_OVERRIDE, detail)
        endpoint_origin: FieldOrigin = (_text(profile.endpoint_url), SOURCE_PROJECT_OVERRIDE, detail)
        model, model_source, model_detail = _text(profile.model_name), SOURCE_PROJECT_OVERRIDE, detail
    else:
        provider_origin = _inherited(stored=row.provider, default=defaults["provider"])
        endpoint_origin = _inherited(stored=row.endpoint_url, default=defaults["endpoint_url"])
        model, model_source, model_detail = _inherited(stored=row.model_name, default=defaults["model_name"])

    if not (_text(endpoint_origin[0]) and _text(model)):
        issues.append({"code": "incomplete", "message": "Embedding 配置不完整，缺少地址或模型；运行时会拒绝请求。"})

    parameters = [
        _parameter("model_id", "模型 ID", model, model_source, model_detail),
        _parameter("provider", "服务类型", *provider_origin),
        _parameter("endpoint", "服务地址", *endpoint_origin),
        _parameter(
            "embedding_dimension",
            "向量维度",
            *_inherited(stored=row.embedding_dimension, default=defaults["embedding_dimension"]),
            unit="维",
        ),
        # The same resolver the semantic index uses, so the page shows the
        # batch size indexing really runs with.
        _parameter(
            "batch_size",
            "批大小",
            *_inherited(
                stored=resolve_semantic_embedding_batch_size(db, project_id),
                default=DEFAULT_EMBEDDING_BATCH_SIZE,
            ),
            unit="条 / 批",
        ),
        _parameter(
            "timeout_seconds",
            "请求超时",
            *_inherited(stored=row.timeout_seconds, default=defaults["timeout_seconds"]),
            unit="秒",
        ),
    ]
    usable = _text(model) and _text(endpoint_origin[0]) and bool(row.enabled)

    return _capability(
        CAPABILITY_EMBEDDING,
        status=STATUS_CONFIGURED if usable else STATUS_NOT_CONFIGURED,
        model_id=model,
        provider=provider_origin[0],
        endpoint=endpoint_origin[0],
        source=model_source,
        source_detail=model_detail,
        parameters=parameters,
        issues=issues,
    )


def _project_search(db: Session, project_id: int) -> Dict[str, Any]:
    """Which engine answers searches, and where the value was configured."""
    stored = get_or_create_project_search_settings(db, project_id).search_quality_settings
    stored = stored if isinstance(stored, dict) else {}
    stored_version = str(stored.get("search_engine_version") or "").strip().lower()
    if stored_version:
        version, source, detail = stored_version, SOURCE_PROJECT_OVERRIDE, "项目搜索设置"
    else:
        version = DEFAULT_SEARCH_ENGINE_VERSION
        source, detail = SOURCE_SYSTEM_DEFAULT, "V2 为默认引擎，项目未单独配置"
    notes = ["单次请求可用 engine=v2/v3 临时覆盖。"]
    return _capability(
        CAPABILITY_SEARCH,
        status=STATUS_CONFIGURED,
        model_id=version,
        source=source,
        source_detail=detail,
        parameters=[_parameter("search_engine_version", "搜索引擎", version, source, detail)],
        notes=notes,
    )


def _project_planner(db: Session, project_id: int) -> Dict[str, Any]:
    # Search resolves the planner through the search settings; read the same
    # object so the page shows what a search would call.
    effective = SearchSettingsResolver.resolve(db, project_id)
    row = db.query(ProjectQueryPlannerSettings).filter(ProjectQueryPlannerSettings.project_id == project_id).first()
    search_row = db.query(ProjectSearchSettings).filter(ProjectSearchSettings.project_id == project_id).first()
    legacy = _as_dict(search_row.search_quality_settings) if search_row is not None else {}

    issues: List[Dict[str, str]] = []
    notes: List[str] = []
    route_source = effective.query_planner_route_source or ROUTE_SOURCE_ENV
    route_name = effective.query_planner_route_profile_name
    bound_profile_id = row.ai_service_profile_id if row is not None else None
    profile_unavailable = bound_profile_id is not None and route_source != ROUTE_SOURCE_PROJECT_PROFILE
    if profile_unavailable:
        issues.append(
            {
                "code": "bound_profile_unavailable",
                "message": (
                    f"项目绑定的 AI 服务 #{bound_profile_id} 不可用（已停用、被删除或类型不符），"
                    "当前回退到项目自己保存的 Planner 连接配置。"
                ),
            }
        )

    connection_source, connection_detail = _planner_connection_origin(route_source, route_name, notes)
    if profile_unavailable:
        connection_source, connection_detail = SOURCE_FALLBACK, "项目绑定的 AI 服务不可用，回退到项目保存的连接配置"

    defaults = _planner_creation_defaults()

    def connection(value: Any, default: Any, legacy_key: str) -> FieldOrigin:
        if row is not None:
            if route_source == ROUTE_SOURCE_PROJECT_CUSTOM and not profile_unavailable:
                return _inherited(stored=value, default=default)
            return value, connection_source, connection_detail
        if legacy_key in legacy:
            return value, SOURCE_PROJECT_OVERRIDE, _LEGACY_PLANNER_DETAIL
        return value, connection_source, connection_detail

    def sampled(value: Any, default: Any, legacy_key: str) -> FieldOrigin:
        if row is not None:
            return _inherited(stored=value, default=default)
        if legacy_key in legacy:
            return value, SOURCE_PROJECT_OVERRIDE, _LEGACY_PLANNER_DETAIL
        return value, SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL

    provider_origin = connection(effective.query_planner_provider, defaults["provider"], "query_planner_provider")
    endpoint_origin = connection(effective.query_planner_endpoint_url, defaults["endpoint_url"], "query_planner_endpoint_url")
    model, model_source, model_detail = connection(effective.query_planner_model_name, defaults["model_name"], "query_planner_model_name")

    # A route supplies the timeout unless the project tuned its own.
    route_timeout_used = route_source in (ROUTE_SOURCE_PROJECT_PROFILE, ROUTE_SOURCE_SYSTEM_ROUTE) and (
        row is None or row.timeout_seconds == DEFAULT_PLANNER_TIMEOUT_SECONDS
    )
    if route_timeout_used:
        timeout_origin: FieldOrigin = (effective.query_planner_timeout_seconds, model_source, _ROUTE_TIMEOUT_DETAIL)
    else:
        timeout_origin = sampled(
            effective.query_planner_timeout_seconds, DEFAULT_PLANNER_TIMEOUT_SECONDS, "query_planner_timeout_seconds"
        )

    if not effective.query_planner_enabled:
        notes.append("LLM 查询规划已停用，搜索使用规则解析。")
    if not _text(model):
        notes.append("未配置可用的查询理解模型；搜索会使用规则解析回退。")

    parameters = [
        _parameter("model_id", "模型 ID", model, model_source, model_detail),
        _parameter("provider", "服务类型", *provider_origin),
        _parameter("endpoint", "服务地址", *endpoint_origin),
        _parameter(
            "enabled",
            "启用 LLM 查询规划",
            *sampled(bool(effective.query_planner_enabled), True, "query_planner_enabled"),
        ),
        _parameter("temperature", "温度", *sampled(effective.query_planner_temperature, 0.0, "query_planner_temperature")),
        _parameter("top_p", "Top-p", *sampled(effective.query_planner_top_p, 0.8, "query_planner_top_p")),
        _parameter(
            "max_tokens",
            "最大输出",
            *sampled(effective.query_planner_max_tokens, 512, "query_planner_max_tokens"),
            unit="tokens",
        ),
        _parameter("timeout_seconds", "请求超时", *timeout_origin, unit="秒"),
        _parameter("prompt_preset", "Prompt 预设", effective.query_planner_prompt_preset, model_source, model_detail),
        _parameter(
            "planner_version",
            "规划器版本",
            *sampled(effective.query_planner_planner_version, defaults["planner_version"], "query_planner_planner_version"),
        ),
        _parameter(
            "fallback_mode",
            "失败回退",
            *sampled(effective.query_planner_fallback_mode, defaults["fallback_mode"], "query_planner_fallback_mode"),
        ),
    ]

    return _capability(
        CAPABILITY_QUERY_PLANNER,
        status=STATUS_CONFIGURED if _text(model) else STATUS_NOT_CONFIGURED,
        model_id=model,
        provider=provider_origin[0],
        endpoint=endpoint_origin[0],
        source=model_source,
        source_detail=model_detail,
        parameters=parameters,
        issues=issues,
        notes=notes,
        extra={"route_source": route_source, "route_profile_name": route_name},
    )


# ── System default builders ───────────────────────────────────────────────────


def _system_vision() -> Dict[str, Any]:
    defaults = _vision_creation_defaults()
    model = _text(defaults["model_name"])
    parameters = [
        _parameter("model_id", "模型 ID", model, SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL),
        _parameter("provider", "服务类型", defaults["provider"], SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
        _parameter("endpoint", "服务地址", defaults["endpoint_url"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL),
        _parameter("temperature", "温度", defaults["temperature"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL),
        _parameter("top_p", "Top-p", defaults["top_p"], SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
        _parameter("max_tokens", "最大输出", defaults["max_tokens"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL, unit="tokens"),
        _parameter(
            "request_timeout",
            "请求超时",
            VLM_REQUEST_TIMEOUT_SECONDS,
            SOURCE_SYSTEM_DEFAULT,
            "程序内置固定值",
            unit="秒",
        ),
        _parameter(
            "prompt_version",
            "Prompt 版本",
            "{name} v1".format(name=build_default_template(0).name),
            SOURCE_SYSTEM_DEFAULT,
            "内置默认模板",
        ),
    ]
    return _capability(
        CAPABILITY_VISION,
        status=STATUS_CONFIGURED if model else STATUS_NOT_CONFIGURED,
        model_id=model,
        provider=defaults["provider"],
        endpoint=defaults["endpoint_url"],
        source=SOURCE_SYSTEM_DEFAULT,
        source_detail=_ENV_DEFAULT_DETAIL,
        parameters=parameters,
        notes=["未绑定 AI 服务、也未保存自己配置的项目使用这些值。"],
    )


def _system_search() -> Dict[str, Any]:
    version = DEFAULT_SEARCH_ENGINE_VERSION
    return _capability(
        CAPABILITY_SEARCH,
        status=STATUS_CONFIGURED,
        model_id=version,
        source=SOURCE_SYSTEM_DEFAULT,
        source_detail="内置默认引擎",
        parameters=[
            _parameter("search_engine_version", "搜索引擎", version, SOURCE_SYSTEM_DEFAULT, "内置默认值"),
        ],
    )


def _system_embedding() -> Dict[str, Any]:
    defaults = _embedding_creation_defaults()
    model = _text(defaults["model_name"])
    parameters = [
        _parameter("model_id", "模型 ID", model, SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL),
        _parameter("provider", "服务类型", defaults["provider"], SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
        _parameter("endpoint", "服务地址", defaults["endpoint_url"], SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL),
        _parameter(
            "embedding_dimension",
            "向量维度",
            defaults["embedding_dimension"],
            SOURCE_SYSTEM_DEFAULT,
            _ENV_DEFAULT_DETAIL,
            unit="维",
        ),
        _parameter(
            "batch_size",
            "批大小",
            DEFAULT_EMBEDDING_BATCH_SIZE,
            SOURCE_SYSTEM_DEFAULT,
            _BUILTIN_DEFAULT_DETAIL,
            unit="条 / 批",
        ),
        _parameter(
            "timeout_seconds",
            "请求超时",
            defaults["timeout_seconds"],
            SOURCE_SYSTEM_DEFAULT,
            _ENV_DEFAULT_DETAIL,
            unit="秒",
        ),
    ]
    return _capability(
        CAPABILITY_EMBEDDING,
        status=STATUS_CONFIGURED if model else STATUS_NOT_CONFIGURED,
        model_id=model,
        provider=defaults["provider"],
        endpoint=defaults["endpoint_url"],
        source=SOURCE_SYSTEM_DEFAULT,
        source_detail=_ENV_DEFAULT_DETAIL,
        parameters=parameters,
        notes=["保存项目 Embedding 配置时，这些值作为初始值写入项目。"],
    )


def _system_planner(route: Optional[AIServiceProfile]) -> Dict[str, Any]:
    if route is not None:
        route_name = _text(route.name)
        model = _text(route.model_name)
        provider = _text(route.provider, "llama-server")
        endpoint = _text(route.endpoint_url)
        timeout = int(route.timeout_seconds or DEFAULT_PLANNER_TIMEOUT_SECONDS)
        preset = planner_prompt_preset_for_profile(route)
        detail = f"系统默认路由「{route_name}」" if route_name else "系统默认路由"
        notes = ["未单独配置 Planner 的项目跟随这条路由。"]
    else:
        model = _text(global_settings.query_planner_alias)
        provider = "llama-server"
        endpoint = _text(global_settings.query_planner_base_url)
        timeout = DEFAULT_PLANNER_TIMEOUT_SECONDS
        preset = "full"
        detail = _ENV_DEFAULT_DETAIL
        notes = ["未设置系统默认路由；未单独配置 Planner 的项目使用环境里的全局默认值。"]

    parameters = [
        _parameter("model_id", "模型 ID", model, SOURCE_SYSTEM_DEFAULT, detail),
        _parameter("provider", "服务类型", provider, SOURCE_SYSTEM_DEFAULT, detail),
        _parameter("endpoint", "服务地址", endpoint, SOURCE_SYSTEM_DEFAULT, detail),
        _parameter("temperature", "温度", 0.0, SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
        _parameter("top_p", "Top-p", 0.8, SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
        _parameter("max_tokens", "最大输出", 512, SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL, unit="tokens"),
        _parameter("timeout_seconds", "请求超时", timeout, SOURCE_SYSTEM_DEFAULT, detail, unit="秒"),
        _parameter("prompt_preset", "Prompt 预设", preset, SOURCE_SYSTEM_DEFAULT, detail),
        _parameter("planner_version", "规划器版本", "llm_query_planner_v2", SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
        _parameter("fallback_mode", "失败回退", "rule_fallback", SOURCE_SYSTEM_DEFAULT, _BUILTIN_DEFAULT_DETAIL),
    ]
    return _capability(
        CAPABILITY_QUERY_PLANNER,
        status=STATUS_CONFIGURED if model else STATUS_NOT_CONFIGURED,
        model_id=model,
        provider=provider,
        endpoint=endpoint,
        source=SOURCE_SYSTEM_DEFAULT,
        source_detail=detail,
        parameters=parameters,
        notes=notes,
    )


# ── Value helpers ─────────────────────────────────────────────────────────────


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return bool(left) == bool(right)
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    return str(left).strip() == str(right).strip()


def _inherited(*, stored: Any, default: Any) -> FieldOrigin:
    """Where a project-stored value comes from.

    Equal to the global default means the project inherits it, different means
    the project overrides it, blank means the runtime falls back to the default.
    """
    if _is_blank(stored):
        if _is_blank(default):
            return None, None, "项目和全局默认值都未提供"
        return default, SOURCE_FALLBACK, "项目未填写，回退到全局默认值"
    if _is_blank(default) or not _same(stored, default):
        return stored, SOURCE_PROJECT_OVERRIDE, None
    return stored, SOURCE_SYSTEM_DEFAULT, "与全局默认一致"


def _planner_connection_origin(
    route_source: str,
    route_name: str,
    notes: List[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Origin of the planner connection when the project has no custom row."""
    if route_source == ROUTE_SOURCE_PROJECT_PROFILE:
        detail = f"项目绑定的 AI 服务「{route_name}」" if route_name else "项目绑定的 AI 服务"
        return SOURCE_PROJECT_OVERRIDE, detail
    if route_source == ROUTE_SOURCE_SYSTEM_ROUTE:
        return SOURCE_SYSTEM_DEFAULT, f"系统默认路由「{route_name}」" if route_name else "系统默认路由"
    if route_source == ROUTE_SOURCE_PROJECT_CUSTOM:
        return SOURCE_PROJECT_OVERRIDE, "项目 Planner 配置"
    if route_source == ROUTE_SOURCE_ENV:
        notes.append("未配置系统默认路由，使用环境里的全局默认 Planner。")
    return SOURCE_SYSTEM_DEFAULT, _ENV_DEFAULT_DETAIL


def _bound_profile(
    db: Session,
    profile_id: Optional[int],
    capability: str,
    issues: List[Dict[str, str]],
    *,
    consequence: str,
) -> Optional[AIServiceProfile]:
    """The enabled profile of *capability* a project row is bound to, if usable."""
    if profile_id is None:
        return None
    profile = (
        db.query(AIServiceProfile)
        .filter(
            AIServiceProfile.id == profile_id,
            AIServiceProfile.capability == capability,
            AIServiceProfile.enabled.is_(True),
        )
        .first()
    )
    if not isinstance(profile, AIServiceProfile):
        issues.append(
            {
                "code": "bound_profile_unavailable",
                "message": f"项目绑定的 AI 服务 #{profile_id} 不可用（已停用、被删除或类型不符），{consequence}。",
            }
        )
        return None
    return profile


def _all_profiles(db: Session) -> List[AIServiceProfile]:
    return (
        db.query(AIServiceProfile)
        .order_by(
            AIServiceProfile.capability.asc(),
            AIServiceProfile.is_default.desc(),
            AIServiceProfile.enabled.desc(),
            AIServiceProfile.name.asc(),
            AIServiceProfile.id.asc(),
        )
        .all()
    )


def _vision_prompt_version(
    db: Session,
    project_id: int,
    row: Optional[ProjectAISettings],
) -> Tuple[Optional[str], Optional[str], Optional[str], List[Dict[str, str]]]:
    """The prompt template an analysis would use, resolved like the worker does."""
    if row is None:
        template = build_default_template(project_id)
        return f"{template.name} v{template.version}", SOURCE_SYSTEM_DEFAULT, "内置默认模板", []

    template = None
    if row.active_prompt_template_id is not None:
        template = (
            db.query(ProjectPromptTemplate)
            .filter(
                ProjectPromptTemplate.id == row.active_prompt_template_id,
                ProjectPromptTemplate.project_id == project_id,
                ProjectPromptTemplate.task_type == TASK_IMAGE_ANALYSIS,
            )
            .first()
        )
    if template is None:
        template = (
            db.query(ProjectPromptTemplate)
            .filter(
                ProjectPromptTemplate.project_id == project_id,
                ProjectPromptTemplate.task_type == TASK_IMAGE_ANALYSIS,
                ProjectPromptTemplate.is_active.is_(True),
            )
            .order_by(ProjectPromptTemplate.version.desc(), ProjectPromptTemplate.id.desc())
            .first()
        )
    if template is None:
        return None, None, None, ["未找到生效的 Prompt 模板，图片理解任务会失败。"]
    return f"{template.name} v{template.version}", SOURCE_PROJECT_OVERRIDE, "项目 Prompt 模板", []


def _vision_understanding_parameters(row: ProjectAISettings) -> List[Dict[str, Any]]:
    schema = _text(getattr(row, "understanding_schema_version", None), "legacy")
    variant = _text(getattr(row, "understanding_prompt_variant", None), "standard")
    schema_detail = "Photo Understanding V3" if schema == "3.0" else "旧版标签契约"
    schema_value, schema_source, _ = _inherited(stored=schema, default="legacy")
    variant_value, variant_source, _ = _inherited(stored=variant, default="standard")
    return [
        _parameter("understanding_schema_version", "理解契约版本", schema_value, schema_source, schema_detail),
        _parameter("understanding_prompt_variant", "理解 Prompt 规格", variant_value, variant_source),
    ]


def _vision_creation_defaults() -> Dict[str, Any]:
    """What ``get_or_create_project_ai_settings`` writes for a new project."""
    return {
        "provider": "llama-server",
        "endpoint_url": _default_endpoint_url(),
        "model_name": global_settings.openai_vision_model,
        "temperature": global_settings.ai_vision_temperature,
        "top_p": 0.8,
        "max_tokens": global_settings.ai_vision_max_tokens,
        "retry_count": 1,
    }


def _embedding_creation_defaults() -> Dict[str, Any]:
    """What ``get_or_create_project_embedding_settings`` writes for a new project."""
    return {
        "provider": "openai-compatible",
        "endpoint_url": (global_settings.embedding_base_url or global_settings.openai_base_url or "").strip(),
        "model_name": (global_settings.embedding_model or global_settings.openai_model or "").strip(),
        "embedding_dimension": global_settings.embedding_dimension,
        "timeout_seconds": global_settings.embedding_timeout_seconds,
    }


def _planner_creation_defaults() -> Dict[str, Any]:
    """What ``get_or_create_project_query_planner_settings`` writes."""
    return {
        "provider": "llama-server",
        "endpoint_url": str(global_settings.query_planner_base_url or "").strip(),
        "model_name": str(global_settings.query_planner_alias or "").strip(),
        "planner_version": "llm_query_planner_v2",
        "fallback_mode": "rule_fallback",
    }


# ── Shape helpers ─────────────────────────────────────────────────────────────


def _parameter(
    key: str,
    label: str,
    value: Any,
    source: Optional[str] = None,
    detail: Optional[str] = None,
    *,
    unit: str = "",
) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"key": key, "label": label, "value": value, "unit": unit, "source": source}
    if detail:
        entry["detail"] = detail
    if value is None:
        entry["missing_reason"] = detail or "服务端未提供该参数"
    return entry


def _capability(
    capability: str,
    *,
    status: Optional[str] = None,
    model_id: Optional[str] = None,
    provider: Optional[str] = None,
    endpoint: Optional[str] = None,
    source: Optional[str] = None,
    source_detail: Optional[str] = None,
    parameters: Optional[List[Dict[str, Any]]] = None,
    issues: Optional[List[Dict[str, str]]] = None,
    notes: Optional[List[str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    snapshot: Dict[str, Any] = {
        "capability": capability,
        "label": CAPABILITY_LABELS.get(capability, capability),
        "status": status,
        "status_label": None,
        "model_id": _text(model_id) or None,
        "provider": _text(provider) or None,
        "endpoint": redact_url(_text(endpoint) or None),
        "source": source,
        "source_label": SOURCE_LABELS.get(source or "", None),
        "source_detail": source_detail,
        "parameters": [
            {**entry, "value": redact_url(entry["value"]) if entry.get("key") == "endpoint" else entry["value"]}
            for entry in (parameters or [])
        ],
        "issues": issues or [],
        "notes": notes or [],
    }
    if extra:
        snapshot["extra"] = extra
    return snapshot


def _finish(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Fill in the read status when a builder did not decide it."""
    if not snapshot.get("status"):
        if snapshot.get("model_id"):
            snapshot["status"] = STATUS_CONFIGURED
        else:
            snapshot["status"] = STATUS_NO_DATA
            snapshot["notes"] = [*snapshot.get("notes", []), "服务端没有返回可展示的模型或参数。"]
    snapshot["status_label"] = STATUS_LABELS.get(snapshot["status"], snapshot["status"])
    return snapshot


def _ai_service_entry(profile: AIServiceProfile) -> Dict[str, Any]:
    is_planner = profile.capability == CAPABILITY_QUERY_PLANNER
    return {
        "id": int(profile.id),
        "name": profile.name,
        "capability": profile.capability,
        "capability_label": CAPABILITY_LABELS.get(profile.capability, profile.capability),
        "provider": profile.provider,
        "model_id": profile.model_name,
        "endpoint": redact_url(profile.endpoint_url),
        "timeout_seconds": profile.timeout_seconds,
        "prompt_preset": planner_prompt_preset_for_profile(profile) if is_planner else None,
        "enabled": bool(profile.enabled),
        "is_default": bool(profile.is_default),
        "visible_to_projects": bool(profile.visible_to_projects),
        # Whether a key is stored; the key itself is never returned.
        "has_api_key": bool(profile.api_key),
    }


def _recover(db: Session, exc: Exception, *, what: str, project_id: Optional[int]) -> None:
    """Log a failed read without leaking statement parameters, then reset the session."""
    detail = type(exc).__name__ if isinstance(exc, SQLAlchemyError) else str(exc)[:200]
    logger.warning(
        "AI model snapshot: could not read %s. project_id=%s error=%s",
        what,
        project_id,
        detail,
    )
    try:
        db.rollback()
    except SQLAlchemyError:
        logger.warning("AI model snapshot: rollback after a failed read failed as well.")
