"""Service for resolving project-scoped query planner runtime settings."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import settings as global_settings
from ..models.ai import ProjectQueryPlannerSettings
from ..models.user import AIServiceProfile
from .search.query_planner.llm_client import normalize_chat_url
from .search.query_planner.presets import (
    DEFAULT_PLANNER_PROMPT_PRESET,
    PLANNER_PROMPT_PRESET_PARAM,
    normalise_planner_prompt_preset,
)

logger = logging.getLogger(__name__)

QUERY_PLANNER_PROFILE_CAPABILITY = "query_planner"
DEFAULT_PLANNER_TIMEOUT_SECONDS = 20

# Where the effective planner connection came from:
#   project_profile  the project is bound to a system AI service profile
#   system_route     the project follows the system planner route
#   project_custom   the project has its own hand-edited planner config
#   env              global .env defaults (no route and no project config)
ROUTE_SOURCE_PROJECT_PROFILE = "project_profile"
ROUTE_SOURCE_SYSTEM_ROUTE = "system_route"
ROUTE_SOURCE_PROJECT_CUSTOM = "project_custom"
ROUTE_SOURCE_ENV = "env"


def _default_query_planner_endpoint_url() -> str:
    return _as_text(global_settings.query_planner_base_url)


def _default_query_planner_model_name() -> str:
    return _as_text(global_settings.query_planner_alias)


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def planner_prompt_preset_for_profile(profile: Any) -> str:
    """Prompt preset an AI service profile asks for (``model_params_json``)."""
    params = getattr(profile, "model_params_json", None)
    if not isinstance(params, dict):
        return DEFAULT_PLANNER_PROMPT_PRESET
    return normalise_planner_prompt_preset(params.get(PLANNER_PROMPT_PRESET_PARAM))


def resolve_route_timeout(project_timeout: int, profile_timeout: int) -> int:
    """Timeout for a call that follows a planner route.

    A timeout the project never changed (still the default) yields to the
    route's own timeout; a project that tuned its timeout keeps it.
    """
    if project_timeout == DEFAULT_PLANNER_TIMEOUT_SECONDS and profile_timeout > 0:
        return profile_timeout
    return project_timeout


def get_system_planner_route_profile(db: Session) -> Optional[AIServiceProfile]:
    """Return the system planner route: the enabled, default ``query_planner`` profile.

    Projects that did not configure a planner of their own follow this route.
    Returns None when no such profile exists or the lookup fails, so the caller
    falls back to the global .env planner.
    """
    try:
        profile = (
            db.query(AIServiceProfile)
            .filter(
                AIServiceProfile.capability == QUERY_PLANNER_PROFILE_CAPABILITY,
                AIServiceProfile.enabled.is_(True),
                AIServiceProfile.is_default.is_(True),
            )
            .order_by(AIServiceProfile.updated_at.desc(), AIServiceProfile.id.asc())
            .first()
        )
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning(
            "System planner route lookup failed; using the global planner defaults. error=%s",
            exc,
        )
        return None
    # ORM lookups yield AIServiceProfile rows or None; anything else is a test
    # double standing in for the database and must not leak into settings.
    return profile if isinstance(profile, AIServiceProfile) else None


def _same_endpoint(left: str, right: str) -> bool:
    return normalize_chat_url(left) == normalize_chat_url(right)


def _row_follows_system_route(row: Any, defaults: dict[str, Any]) -> bool:
    """True when the project row still carries the values it was created with.

    Such a project never expressed a planner preference of its own, so it
    follows the system route. A row with a hand-edited provider, endpoint,
    model, API key or prompt keeps using those project settings instead.
    """
    default_api_key = _as_text(global_settings.openai_api_key)
    row_api_key = _as_text(row.api_key)
    return (
        _as_text(row.provider, defaults["provider"]) == defaults["provider"]
        and _same_endpoint(_as_text(row.endpoint_url), defaults["endpoint_url"])
        and _as_text(row.model_name) == defaults["model_name"]
        and (not row_api_key or row_api_key == default_api_key)
        and not _as_text(row.prompt_template)
        and not _as_text(row.system_prompt)
    )


def get_project_query_planner_settings(
    db: Session,
    project_id: int,
) -> Optional[ProjectQueryPlannerSettings]:
    """Read table-backed query planner settings.

    During rolling upgrade this table may be absent; return None instead of
    crashing search path so rule fallback remains available.
    """
    try:
        return (
            db.query(ProjectQueryPlannerSettings)
            .filter(ProjectQueryPlannerSettings.project_id == project_id)
            .first()
        )
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning(
            "Query planner settings table unavailable; falling back to legacy settings. "
            "project_id=%s error=%s",
            project_id,
            exc,
        )
        return None


def get_or_create_project_query_planner_settings(
    db: Session,
    project_id: int,
) -> ProjectQueryPlannerSettings:
    """Return existing settings row, or create one from safe defaults."""
    row = get_project_query_planner_settings(db, project_id)
    if row is not None:
        return row

    row = ProjectQueryPlannerSettings(
        project_id=project_id,
        ai_service_profile_id=None,
        enabled=True,
        provider="llama-server",
        endpoint_url=_default_query_planner_endpoint_url(),
        api_key=global_settings.openai_api_key,
        model_name=_default_query_planner_model_name(),
        temperature=0.0,
        top_p=0.8,
        max_tokens=512,
        timeout_seconds=20,
        json_parse_strategy="strict_json_then_extract",
        planner_version="llm_query_planner_v2",
        prompt_template="",
        system_prompt="",
        fallback_mode="rule_fallback",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info(
        "Created default project_query_planner_settings for project_id=%s",
        project_id,
    )
    return row


def update_project_query_planner_settings(
    db: Session,
    project_id: int,
    updates: dict[str, Any],
) -> ProjectQueryPlannerSettings:
    row = get_or_create_project_query_planner_settings(db, project_id)

    allowed_fields = {
        "enabled",
        "ai_service_profile_id",
        "provider",
        "endpoint_url",
        "api_key",
        "model_name",
        "temperature",
        "top_p",
        "max_tokens",
        "timeout_seconds",
        "json_parse_strategy",
        "planner_version",
        "prompt_template",
        "system_prompt",
        "fallback_mode",
    }
    for key, value in updates.items():
        if key not in allowed_fields:
            raise ValueError(f"Unknown query planner settings field: {key!r}")
        setattr(row, key, value)

    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


def reset_project_query_planner_settings(
    db: Session,
    project_id: int,
) -> ProjectQueryPlannerSettings:
    row = get_project_query_planner_settings(db, project_id)
    if row is not None:
        db.delete(row)
        db.commit()
        logger.info(
            "Deleted project_query_planner_settings for project_id=%s (reset to defaults)",
            project_id,
        )
    return get_or_create_project_query_planner_settings(db, project_id)


def resolve_query_planner_settings(
    db: Session,
    project_id: int,
    *,
    search_quality_settings: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Resolve effective query planner settings.

    Priority:
    1. project_query_planner_settings table
    2. project_search_settings.search_quality_settings (legacy compatibility)
    3. global .env defaults

    Planner routes sit underneath those layers: the system route (the default
    ``query_planner`` AI service profile) replaces the .env defaults wherever
    the project did not set a value of its own. A project overrides the route
    by binding a profile, or by hand-editing its planner fields / legacy
    ``query_planner_*`` keys.
    """
    defaults = {
        "enabled": True,
        "provider": "llama-server",
        "endpoint_url": _default_query_planner_endpoint_url(),
        "api_key": "",
        "model_name": _default_query_planner_model_name(),
        "temperature": 0.0,
        "top_p": 0.8,
        "max_tokens": 512,
        "timeout_seconds": 20,
        "json_parse_strategy": "strict_json_then_extract",
        "planner_version": "llm_query_planner_v2",
        "prompt_template": "",
        "system_prompt": "",
        "fallback_mode": "rule_fallback",
        "prompt_preset": DEFAULT_PLANNER_PROMPT_PRESET,
    }

    def route_identity_for(profile: Any, source: str) -> dict[str, Any]:
        return {
            "route_profile_id": int(profile.id),
            "route_profile_name": _as_text(profile.name),
            "route_source": source,
        }

    env_identity: dict[str, Any] = {
        "route_profile_id": None,
        "route_profile_name": "",
        "route_source": ROUTE_SOURCE_ENV,
    }

    row = get_project_query_planner_settings(db, project_id)
    if row is not None:
        profile: Optional[AIServiceProfile] = None
        route_source = ROUTE_SOURCE_PROJECT_CUSTOM
        bound_profile_id = getattr(row, "ai_service_profile_id", None)
        if bound_profile_id is not None:
            profile = (
                db.query(AIServiceProfile)
                .filter(
                    AIServiceProfile.id == bound_profile_id,
                    AIServiceProfile.enabled.is_(True),
                )
                .first()
            )
            if profile is None:
                logger.warning(
                    "Query planner AI service profile unavailable. project_id=%s profile_id=%s",
                    project_id,
                    bound_profile_id,
                )
            elif profile.capability != QUERY_PLANNER_PROFILE_CAPABILITY:
                logger.warning(
                    "Query planner profile capability mismatch. project_id=%s profile_id=%s capability=%s",
                    project_id,
                    profile.id,
                    profile.capability,
                )
                profile = None
            else:
                route_source = ROUTE_SOURCE_PROJECT_PROFILE
        elif _row_follows_system_route(row, defaults):
            profile = get_system_planner_route_profile(db)
            route_source = (
                ROUTE_SOURCE_SYSTEM_ROUTE if profile is not None else ROUTE_SOURCE_ENV
            )

        provider = _as_text(row.provider, defaults["provider"])
        endpoint_url = _as_text(row.endpoint_url)
        api_key = _as_text(row.api_key, defaults["api_key"])
        model_name = _as_text(row.model_name)
        prompt_preset = defaults["prompt_preset"]
        timeout_seconds = _as_int(row.timeout_seconds, defaults["timeout_seconds"])
        route_identity: dict[str, Any] = {
            "route_profile_id": None,
            "route_profile_name": "",
            "route_source": route_source,
        }
        if profile is not None:
            provider = _as_text(profile.provider, defaults["provider"])
            endpoint_url = _as_text(profile.endpoint_url)
            api_key = _as_text(profile.api_key, defaults["api_key"])
            model_name = _as_text(profile.model_name)
            prompt_preset = planner_prompt_preset_for_profile(profile)
            timeout_seconds = resolve_route_timeout(
                timeout_seconds, _as_int(profile.timeout_seconds, 0)
            )
            route_identity = route_identity_for(profile, route_source)
        return {
            "enabled": bool(row.enabled),
            "provider": provider,
            "endpoint_url": endpoint_url,
            "api_key": api_key,
            "model_name": model_name,
            "temperature": _as_float(row.temperature, defaults["temperature"]),
            "top_p": _as_float(row.top_p, defaults["top_p"]),
            "max_tokens": _as_int(row.max_tokens, defaults["max_tokens"]),
            "timeout_seconds": timeout_seconds,
            "json_parse_strategy": _as_text(
                row.json_parse_strategy,
                defaults["json_parse_strategy"],
            ),
            "planner_version": _as_text(row.planner_version, defaults["planner_version"]),
            "prompt_template": _as_text(row.prompt_template, defaults["prompt_template"]),
            "system_prompt": _as_text(row.system_prompt, defaults["system_prompt"]),
            "fallback_mode": _as_text(row.fallback_mode, defaults["fallback_mode"]),
            "prompt_preset": prompt_preset,
            **route_identity,
        }

    legacy = search_quality_settings or {}
    base = dict(defaults)
    route_identity = env_identity
    profile = get_system_planner_route_profile(db)
    if profile is not None:
        base.update(
            {
                "provider": _as_text(profile.provider, defaults["provider"]),
                "endpoint_url": _as_text(profile.endpoint_url),
                "api_key": _as_text(profile.api_key, defaults["api_key"]),
                "model_name": _as_text(profile.model_name),
                "timeout_seconds": _as_int(
                    profile.timeout_seconds, defaults["timeout_seconds"]
                ),
                "prompt_preset": planner_prompt_preset_for_profile(profile),
            }
        )
        route_identity = route_identity_for(profile, ROUTE_SOURCE_SYSTEM_ROUTE)
        if "query_planner_endpoint_url" in legacy or "query_planner_model_name" in legacy:
            # The project points at a planner of its own. The route's prompt
            # preset was chosen for the route's model, not for this one.
            base["prompt_preset"] = DEFAULT_PLANNER_PROMPT_PRESET

    def legacy_text(key: str, field: str) -> str:
        return _as_text(legacy.get(key), base[field])

    return {
        "enabled": _as_bool(legacy.get("query_planner_enabled"), base["enabled"]),
        "provider": legacy_text("query_planner_provider", "provider"),
        "endpoint_url": legacy_text("query_planner_endpoint_url", "endpoint_url"),
        "api_key": legacy_text("query_planner_api_key", "api_key"),
        "model_name": legacy_text("query_planner_model_name", "model_name"),
        "temperature": _as_float(
            legacy.get("query_planner_temperature"),
            base["temperature"],
        ),
        "top_p": _as_float(legacy.get("query_planner_top_p"), base["top_p"]),
        "max_tokens": _as_int(
            legacy.get("query_planner_max_tokens"),
            base["max_tokens"],
        ),
        "timeout_seconds": _as_int(
            legacy.get("query_planner_timeout_seconds"),
            base["timeout_seconds"],
        ),
        "json_parse_strategy": legacy_text(
            "query_planner_json_parse_strategy",
            "json_parse_strategy",
        ),
        "planner_version": legacy_text("query_planner_planner_version", "planner_version"),
        "prompt_template": legacy_text("query_planner_prompt_template", "prompt_template"),
        "system_prompt": legacy_text("query_planner_system_prompt", "system_prompt"),
        "fallback_mode": legacy_text("query_planner_fallback_mode", "fallback_mode"),
        "prompt_preset": base["prompt_preset"],
        **route_identity,
    }
