from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from ..config import settings
from ..schemas.user import CurrentUser

SESSION_COOKIE_NAME = "ai_photo_session"

logger = logging.getLogger(__name__)


def auth_password_configured() -> bool:
    return bool(settings.auth_password)


def verify_credentials(username: str, password: str) -> bool:
    if not settings.auth_password:
        return False
    return secrets.compare_digest(username, settings.auth_username) and secrets.compare_digest(
        password,
        settings.auth_password,
    )


def create_session_cookie(
    username: str,
    now: datetime | None = None,
    *,
    user_id: int | None = None,
    role: str = "admin",
    display_name: str | None = None,
    auth_time: int | None = None,
) -> str:
    """Create a signed session cookie.

    ``auth_time`` is the epoch second of the original login. Sliding refreshes
    must pass it through so the absolute lifetime cap keeps counting from the
    real login instead of restarting on every request.
    """
    issued_at = now or datetime.now(timezone.utc)
    issued_ts = int(issued_at.timestamp())
    login_ts = auth_time if isinstance(auth_time, int) else issued_ts
    expires_at = issued_at + timedelta(minutes=settings.auth_session_timeout_minutes)
    absolute_cap = login_ts + int(settings.auth_session_absolute_timeout_minutes) * 60
    exp_ts = min(int(expires_at.timestamp()), absolute_cap)
    payload = {
        "ait": login_ts,
        "sub": username,
        "uid": user_id,
        "role": role,
        "name": display_name,
        "iat": issued_ts,
        "exp": exp_ts,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_token = _b64encode(payload_bytes)
    signature = _sign(payload_token)
    return f"{payload_token}.{signature}"


def verify_session_cookie(value: str | None, now: datetime | None = None) -> dict[str, Any] | None:
    if not value or "." not in value:
        return None

    payload_token, signature = value.rsplit(".", 1)
    if not hmac.compare_digest(_sign(payload_token), signature):
        return None

    try:
        payload = json.loads(_b64decode(payload_token))
    except (ValueError, json.JSONDecodeError):
        return None

    username = payload.get("sub")
    expires_at = payload.get("exp")
    if not isinstance(username, str) or not isinstance(expires_at, int):
        return None

    current = now or datetime.now(timezone.utc)
    current_ts = int(current.timestamp())
    if expires_at <= current_ts:
        return None

    # Absolute lifetime. Cookies minted before this field existed fall back to
    # iat and pick up an ``ait`` on their next refresh.
    auth_time = payload.get("ait", payload.get("iat"))
    if not isinstance(auth_time, int):
        return None
    if current_ts - auth_time >= int(settings.auth_session_absolute_timeout_minutes) * 60:
        return None

    return payload


def session_auth_time(session: dict[str, Any]) -> int | None:
    value = session.get("ait", session.get("iat"))
    return value if isinstance(value, int) else None


def current_user_from_session(session: dict[str, Any]) -> CurrentUser:
    role = str(session.get("role") or "admin")
    if role not in {"admin", "project_manager", "viewer"}:
        role = "viewer"
    uid = session.get("uid")
    return CurrentUser(
        id=uid if isinstance(uid, int) else None,
        username=str(session["sub"]),
        display_name=session.get("name") if isinstance(session.get("name"), str) else None,
        role=role,  # type: ignore[arg-type]
        bootstrap=uid is None and role == "admin",
    )


def _sign(payload_token: str) -> str:
    return hmac.new(_session_secret(), payload_token.encode("utf-8"), hashlib.sha256).hexdigest()


_MIN_SESSION_SECRET_BYTES = 32
_ephemeral_session_secret: bytes | None = None
_session_secret_warning_emitted = False


def _session_secret() -> bytes:
    """Return the HMAC key used to sign session cookies.

    The key is never derived from AUTH_PASSWORD: a cookie signed with the
    password would let anyone holding one cookie brute-force the password
    offline and then forge admin sessions.

    When AUTH_SESSION_SECRET is not configured we fall back to a random,
    process-local key. Sessions then do not survive an API restart (users must
    log in again), but nothing becomes forgeable and login keeps working. The
    API runs as a single uvicorn process under svc.sh, so a per-process key is
    consistent across requests.
    """
    global _ephemeral_session_secret, _session_secret_warning_emitted

    configured = settings.auth_session_secret
    if configured:
        secret = configured.encode("utf-8")
        if len(secret) < _MIN_SESSION_SECRET_BYTES and not _session_secret_warning_emitted:
            _session_secret_warning_emitted = True
            logger.warning(
                "AUTH_SESSION_SECRET is shorter than %d bytes; use a longer random value "
                "(e.g. `python -c 'import secrets; print(secrets.token_urlsafe(48))'`).",
                _MIN_SESSION_SECRET_BYTES,
            )
        return secret

    if _ephemeral_session_secret is None:
        _ephemeral_session_secret = secrets.token_bytes(48)
        logger.warning(
            "AUTH_SESSION_SECRET is not configured; using a random per-process session key. "
            "Sessions will be invalidated on every API restart. Set AUTH_SESSION_SECRET "
            "(at least %d random bytes) in .env to keep sessions across restarts.",
            _MIN_SESSION_SECRET_BYTES,
        )
    return _ephemeral_session_secret


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> str:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(f"{value}{padding}").decode("utf-8")
