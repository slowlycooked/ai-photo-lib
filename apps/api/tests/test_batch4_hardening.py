"""Regression tests for batch-4 hardening:

* sessions have an absolute lifetime that sliding refresh cannot extend
* CORS rejects wildcard origins when credentials are allowed
* /health/system is admin-only and trims driver error noise
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps import get_current_user  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import _cors_origins, app  # noqa: E402
from app.routers import health as health_router  # noqa: E402
from app.schemas.user import CurrentUser  # noqa: E402
from app.services import auth_service  # noqa: E402


class SessionAbsoluteLifetimeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = auth_service._ephemeral_session_secret
        auth_service._ephemeral_session_secret = None
        self._patches = [
            patch.object(settings, "auth_session_secret", "s" * 48),
            patch.object(settings, "auth_session_timeout_minutes", 30),
            patch.object(settings, "auth_session_absolute_timeout_minutes", 60),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        auth_service._ephemeral_session_secret = self._saved
        for p in reversed(self._patches):
            p.stop()

    def test_sliding_refresh_does_not_extend_absolute_lifetime(self) -> None:
        login = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        cookie = auth_service.create_session_cookie("admin", now=login)
        self.assertEqual(
            auth_service.session_auth_time(auth_service.verify_session_cookie(cookie, login)),
            int(login.timestamp()),
        )

        # Simulate an active client: a request every 25 minutes keeps the
        # 30-minute sliding window alive forever on its own.
        current = login
        for step in range(1, 3):  # 25min, 50min after login
            current = login + timedelta(minutes=25 * step)
            session = auth_service.verify_session_cookie(cookie, current)
            self.assertIsNotNone(session, f"session died early at {current}")
            self.assertEqual(auth_service.session_auth_time(session), int(login.timestamp()))
            cookie = auth_service.create_session_cookie(
                "admin",
                now=current,
                auth_time=auth_service.session_auth_time(session),
            )

        # Still active at 75min, but the 60min absolute cap wins over sliding.
        current = login + timedelta(minutes=75)
        self.assertIsNone(auth_service.verify_session_cookie(cookie, current))

        # Boundary: just before the cap valid, at the cap rejected.
        self.assertIsNotNone(
            auth_service.verify_session_cookie(cookie, login + timedelta(minutes=59))
        )
        self.assertIsNone(
            auth_service.verify_session_cookie(cookie, login + timedelta(minutes=60))
        )

    def test_refresh_without_auth_time_starts_a_new_lifetime(self) -> None:
        # Callers that forget auth_time still get a valid cookie; the cap then
        # counts from this issuance.
        login = datetime(2026, 1, 1, tzinfo=timezone.utc)
        cookie = auth_service.create_session_cookie("admin", now=login)
        self.assertEqual(
            auth_service.session_auth_time(auth_service.verify_session_cookie(cookie, login)),
            int(login.timestamp()),
        )

    def test_legacy_cookie_without_ait_falls_back_to_iat(self) -> None:
        now = datetime.now(timezone.utc)
        cookie = auth_service.create_session_cookie("admin", now=now)
        payload_token = cookie.rsplit(".", 1)[0]
        import base64
        import json

        padding = "=" * (-len(payload_token) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_token + padding))
        payload.pop("ait")
        legacy_token = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        ).decode().rstrip("=")
        legacy = f"{legacy_token}.{auth_service._sign(legacy_token)}"
        self.assertEqual(auth_service.session_auth_time(auth_service.verify_session_cookie(legacy, now)), payload["iat"])


class CorsWildcardGuardTest(unittest.TestCase):
    def test_explicit_origins_are_accepted(self) -> None:
        with patch.object(
            settings, "cors_allow_origins", "http://localhost:5173, http://a.local:8088"
        ):
            self.assertEqual(_cors_origins(), ["http://localhost:5173", "http://a.local:8088"])

    def test_bare_wildcard_is_rejected(self) -> None:
        with patch.object(settings, "cors_allow_origins", "*"):
            with self.assertRaises(RuntimeError):
                _cors_origins()

    def test_host_wildcard_is_rejected(self) -> None:
        with patch.object(settings, "cors_allow_origins", "http://localhost:5173,http://*.example.com"):
            with self.assertRaises(RuntimeError):
                _cors_origins()


class SystemHealthAuthzTest(unittest.TestCase):
    def setUp(self) -> None:
        self._auth_enabled_before = settings.auth_enabled
        settings.auth_enabled = False
        self._current: CurrentUser = CurrentUser(
            id=None, username="admin", display_name=None, role="admin", bootstrap=True
        )
        app.dependency_overrides[get_current_user] = lambda: self._current
        self.client = TestClient(app)

    def tearDown(self) -> None:
        settings.auth_enabled = self._auth_enabled_before
        app.dependency_overrides.clear()

    def test_admin_can_read_system_health(self) -> None:
        res = self.client.get("/health/system")
        self.assertEqual(res.status_code, 200)
        self.assertIn("checks", res.json())

    def test_viewer_cannot_read_system_health(self) -> None:
        self._current = CurrentUser(
            id=7, username="v", display_name=None, role="viewer", bootstrap=False
        )
        res = self.client.get("/health/system")
        self.assertEqual(res.status_code, 403)

    def test_liveness_probe_stays_public(self) -> None:
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)

    def test_check_trims_multiline_driver_errors(self) -> None:
        check = health_router._check(
            "database", "fail", "connection refused\n[SQL: SELECT 1]\n[background URL]"
        )
        self.assertEqual(check["message"], "connection refused")


if __name__ == "__main__":
    unittest.main()
