"""Regression tests for batch-2 auth hardening:

* session cookies are never signed with AUTH_PASSWORD
* failed-login rate limiting on /auth/login
* original download emits an RFC 5987 Content-Disposition for any file name
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

import hashlib  # noqa: E402
import hmac  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from starlette.responses import FileResponse  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.photo import Photo  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.services import auth_service  # noqa: E402
from app.services.login_rate_limiter import LoginRateLimiter, login_rate_limiter  # noqa: E402
from app.services.project_photo_asset_service import ProjectPhotoAssetService  # noqa: E402


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class SessionSecretTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_ephemeral = auth_service._ephemeral_session_secret
        auth_service._ephemeral_session_secret = None

    def tearDown(self) -> None:
        auth_service._ephemeral_session_secret = self._saved_ephemeral

    def test_cookie_is_not_signed_with_password_when_secret_missing(self) -> None:
        with patch.object(settings, "auth_session_secret", ""), patch.object(
            settings, "auth_password", "secret"
        ):
            cookie = auth_service.create_session_cookie("admin")
            payload_token, signature = cookie.rsplit(".", 1)
            password_sig = hmac.new(
                b"secret", payload_token.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            self.assertNotEqual(signature, password_sig)
            # Still verifiable within the same process.
            self.assertIsNotNone(auth_service.verify_session_cookie(cookie))

    def test_configured_secret_is_used(self) -> None:
        secret = "x" * 48
        with patch.object(settings, "auth_session_secret", secret):
            cookie = auth_service.create_session_cookie("admin")
            payload_token, signature = cookie.rsplit(".", 1)
            expected = hmac.new(
                secret.encode("utf-8"), payload_token.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            self.assertEqual(signature, expected)

    def test_cookie_signed_with_password_is_rejected(self) -> None:
        with patch.object(settings, "auth_session_secret", ""), patch.object(
            settings, "auth_password", "secret"
        ):
            good = auth_service.create_session_cookie("admin")
            payload_token = good.rsplit(".", 1)[0]
            forged_sig = hmac.new(
                b"secret", payload_token.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            self.assertIsNone(
                auth_service.verify_session_cookie(f"{payload_token}.{forged_sig}")
            )


class LoginRateLimiterUnitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = _FakeClock()
        self.limiter = LoginRateLimiter(
            window_seconds=60,
            max_failures_per_account=3,
            max_failures_per_ip=5,
            max_tracked_keys=100,
            clock=self.clock,
        )

    def test_blocks_account_after_limit_and_recovers_after_window(self) -> None:
        for _ in range(3):
            self.assertTrue(self.limiter.check("1.1.1.1", "admin").allowed)
            self.limiter.record_failure("1.1.1.1", "admin")
        decision = self.limiter.check("1.1.1.1", "admin")
        self.assertFalse(decision.allowed)
        self.assertGreater(decision.retry_after_seconds, 0)
        self.assertLessEqual(decision.retry_after_seconds, 60)

        self.clock.now += 61
        self.assertTrue(self.limiter.check("1.1.1.1", "admin").allowed)

    def test_username_is_case_insensitive(self) -> None:
        for _ in range(3):
            self.limiter.record_failure("1.1.1.1", "Admin")
        self.assertFalse(self.limiter.check("1.1.1.1", " admin ").allowed)

    def test_ip_bucket_stops_username_spraying(self) -> None:
        for i in range(5):
            self.limiter.record_failure("2.2.2.2", f"user{i}")
        self.assertFalse(self.limiter.check("2.2.2.2", "brand-new").allowed)
        self.assertTrue(self.limiter.check("3.3.3.3", "brand-new").allowed)

    def test_success_clears_account_but_not_ip(self) -> None:
        for i in range(4):
            self.limiter.record_failure("4.4.4.4", f"spray{i}")
        self.limiter.record_failure("4.4.4.4", "admin")
        self.assertFalse(self.limiter.check("4.4.4.4", "other").allowed)
        self.limiter.record_success("4.4.4.4", "admin")
        self.assertFalse(self.limiter.check("4.4.4.4", "other").allowed)

    def test_tracked_keys_are_bounded(self) -> None:
        for i in range(500):
            self.limiter.record_failure(f"10.0.{i // 256}.{i % 256}", f"u{i}")
        self.assertLessEqual(len(self.limiter._failures), 100)


class LoginEndpointRateLimitTest(unittest.TestCase):
    def setUp(self) -> None:
        self._patches = [
            patch.object(settings, "auth_enabled", True),
            patch.object(settings, "auth_password", "secret"),
            patch.object(settings, "auth_session_secret", "test-session-secret-" + "x" * 32),
        ]
        for p in self._patches:
            p.start()
        login_rate_limiter.reset()
        # No DB users: UserService errors are swallowed and the env bootstrap
        # admin path is used, which is all this test needs.
        app.dependency_overrides[get_db] = lambda: _NoDb()
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        login_rate_limiter.reset()
        for p in reversed(self._patches):
            p.stop()

    def test_repeated_failures_return_429_with_retry_after(self) -> None:
        for _ in range(5):
            res = self.client.post(
                "/auth/login", json={"username": "admin", "password": "wrong"}
            )
            self.assertEqual(res.status_code, 401)

        blocked = self.client.post(
            "/auth/login", json={"username": "admin", "password": "secret"}
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["Retry-After"]), 0)

    def test_successful_login_resets_account_counter(self) -> None:
        for _ in range(4):
            self.client.post("/auth/login", json={"username": "admin", "password": "wrong"})
        ok = self.client.post("/auth/login", json={"username": "admin", "password": "secret"})
        self.assertEqual(ok.status_code, 200)
        for _ in range(4):
            res = self.client.post(
                "/auth/login", json={"username": "admin", "password": "wrong"}
            )
            self.assertEqual(res.status_code, 401)


class _NoDb:
    """Stand-in session whose queries fail like an unavailable users table."""

    def query(self, *args, **kwargs):
        from sqlalchemy.exc import SQLAlchemyError

        raise SQLAlchemyError("no users table in this test")

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class OriginalContentDispositionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = self._dir.name

    def tearDown(self) -> None:
        self._dir.cleanup()

    def _asset_for(self, file_name: str):
        path = Path(self.root) / file_name
        path.write_bytes(b"\xff\xd8\xff\xd9")
        project = Project(id=1, name="p", photo_library_path=self.root, thumbnail_path=self.root)
        photo = Photo(
            id=1,
            project_id=1,
            file_path=str(path),
            file_name=file_name,
            mime_type="image/jpeg",
        )
        return ProjectPhotoAssetService().get_original_asset(project=project, photo=photo)

    def _content_disposition(self, file_name: str) -> str:
        asset = self._asset_for(file_name)
        self.assertNotIn("Content-Disposition", asset.headers)
        response = FileResponse(
            path=asset.path,
            media_type=asset.media_type,
            filename=asset.filename,
            headers=asset.headers,
        )
        return response.headers["content-disposition"]

    def test_chinese_file_name_does_not_raise(self) -> None:
        header = self._content_disposition("杭州西湖.jpg")
        self.assertTrue(header.startswith("attachment;"))
        self.assertIn("filename*=utf-8''", header)

    def test_quote_in_file_name_cannot_break_header(self) -> None:
        header = self._content_disposition('a"b.jpg')
        self.assertTrue(header.startswith("attachment;"))
        self.assertNotIn('a"b', header)


if __name__ == "__main__":
    unittest.main()
