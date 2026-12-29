import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from authlib.integrations.base_client.errors import OAuthError
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from config import Settings
from handlers import auth
from main import app

SECRET = "test-secret"
PROFILE = {"sub": "110248", "email": "alice@example.test", "email_verified": True, "name": "Alice", "picture": "https://example.test/a.png"}


class AuthTestCase(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            _env_file=None, files_bucket="b", session_secret=SECRET,
            google_client_id="client-id", google_client_secret="client-secret",
        )
        patcher = patch("handlers.auth.get_settings", return_value=self.settings)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.users = Mock()
        patcher = patch("handlers.auth.get_users_collection", return_value=self.users)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.google = Mock()
        patcher = patch("handlers.auth.google_client", return_value=self.google)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(app, follow_redirects=False)

    def sign_in(self, user_id="user-1"):
        self.client.cookies.set(auth.SESSION_COOKIE, auth.make_token(SECRET, user_id))


class CallbackTests(AuthTestCase):
    def callback(self, headers=None):
        return self.client.get("/auth/google/callback", params={"code": "abc", "state": "xyz"}, headers=headers)

    def test_successful_sign_in_sets_a_session_for_the_saved_user(self):
        self.google.authorize_access_token = AsyncMock(return_value={"userinfo": PROFILE})
        self.users.find_one_and_update.return_value = {"_id": "user-1"}
        response = self.callback()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], "/")
        self.assertEqual(auth.read_token(SECRET, response.cookies[auth.SESSION_COOKIE]), "user-1")

    def test_users_are_looked_up_by_google_sub_not_email(self):
        self.google.authorize_access_token = AsyncMock(return_value={"userinfo": PROFILE})
        self.users.find_one_and_update.return_value = {"_id": "user-1"}
        self.callback()
        filter_, update = self.users.find_one_and_update.call_args.args
        self.assertEqual(filter_, {"googleSub": "110248"})
        self.assertIn("_id", update["$setOnInsert"])
        self.assertTrue(self.users.find_one_and_update.call_args.kwargs["upsert"])

    def test_session_cookie_is_http_only_and_secure_over_https(self):
        self.google.authorize_access_token = AsyncMock(return_value={"userinfo": PROFILE})
        self.users.find_one_and_update.return_value = {"_id": "user-1"}
        cookie = self.callback().headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertNotIn("secure", cookie)
        proxied = self.callback(headers={"x-forwarded-proto": "https"})
        self.assertIn("secure", proxied.headers["set-cookie"].lower())

    def test_google_errors_send_the_user_back_without_a_session(self):
        self.google.authorize_access_token = AsyncMock(side_effect=OAuthError(error="access_denied"))
        response = self.callback()
        self.assertEqual(response.headers["location"], auth.SIGN_IN_FAILED_URL)
        self.assertNotIn(auth.SESSION_COOKIE, response.cookies)
        self.users.find_one_and_update.assert_not_called()

    def test_unverified_or_missing_identity_is_rejected(self):
        for profile in [{**PROFILE, "email_verified": False}, {"email": "a@example.test", "email_verified": True}, {}]:
            with self.subTest(profile=profile):
                self.google.authorize_access_token = AsyncMock(return_value={"userinfo": profile})
                response = self.callback()
                self.assertEqual(response.headers["location"], auth.SIGN_IN_FAILED_URL)
                self.assertNotIn(auth.SESSION_COOKIE, response.cookies)
        self.users.find_one_and_update.assert_not_called()

    def test_database_failure_does_not_sign_the_user_in(self):
        from pymongo.errors import PyMongoError
        self.google.authorize_access_token = AsyncMock(return_value={"userinfo": PROFILE})
        self.users.find_one_and_update.side_effect = PyMongoError("down")
        response = self.callback()
        self.assertEqual(response.headers["location"], auth.SIGN_IN_FAILED_URL)
        self.assertNotIn(auth.SESSION_COOKIE, response.cookies)


class LoginTests(AuthTestCase):
    def test_login_hands_off_to_google_with_the_web_origin_callback(self):
        self.google.authorize_redirect = AsyncMock(return_value=RedirectResponse("https://accounts.google.com/auth"))
        response = self.client.get("/auth/google/login")
        self.assertEqual(response.status_code, 307)
        self.assertEqual(self.google.authorize_redirect.call_args.args[1], "http://localhost:3000/auth/google/callback")

    def test_login_and_callback_report_missing_configuration(self):
        self.settings.google_client_secret = ""
        self.assertEqual(self.client.get("/auth/google/login").status_code, 503)
        self.assertEqual(self.client.get("/auth/google/callback").status_code, 503)


class SessionTests(AuthTestCase):
    def test_me_requires_a_session(self):
        self.assertEqual(self.client.get("/auth/me").status_code, 401)
        self.users.find_one.assert_not_called()

    def test_me_returns_the_signed_in_profile(self):
        self.sign_in("user-1")
        self.users.find_one.return_value = {"_id": "user-1", "name": "Alice", "email": "alice@example.test", "picture": None}
        response = self.client.get("/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"name": "Alice", "email": "alice@example.test", "picture": None})
        self.assertEqual(self.users.find_one.call_args.args[0], {"_id": "user-1"})

    def test_a_session_for_a_missing_user_is_rejected(self):
        self.sign_in("ghost")
        self.users.find_one.return_value = None
        self.assertEqual(self.client.get("/auth/me").status_code, 401)

    def test_logout_clears_the_cookie(self):
        self.sign_in()
        response = self.client.post("/auth/logout")
        self.assertEqual(response.status_code, 204)
        self.assertIn(f'{auth.SESSION_COOKIE}=""', response.headers["set-cookie"])

    def test_a_missing_session_secret_is_a_configuration_error(self):
        self.settings.session_secret = ""
        self.assertEqual(self.client.get("/files/").status_code, 503)


class TokenTests(unittest.TestCase):
    def test_token_round_trip_returns_the_user(self):
        self.assertEqual(auth.read_token("s", auth.make_token("s", "user-1", now=1000), now=1001), "user-1")

    def test_token_expires(self):
        token = auth.make_token("s", "user-1", now=1000)
        self.assertIsNone(auth.read_token("s", token, now=1000 + auth.SESSION_SECONDS + 1))

    def test_token_signed_with_another_secret_is_rejected(self):
        self.assertIsNone(auth.read_token("other", auth.make_token("s", "user-1", now=1000), now=1001))

    def test_token_cannot_be_moved_to_another_user_or_expiry(self):
        user_id, expires, signature = auth.make_token("s", "user-1", now=1000).split(".")
        self.assertIsNone(auth.read_token("s", f"user-2.{expires}.{signature}", now=1001))
        self.assertIsNone(auth.read_token("s", f"{user_id}.{int(expires) + 999}.{signature}", now=1001))

    def test_malformed_tokens_are_rejected(self):
        for bad in [None, "", "garbage", "a.b", "..", "a/b.1.2", "a.b.c.d"]:
            with self.subTest(token=bad):
                self.assertIsNone(auth.read_token("s", bad, now=1001))


if __name__ == "__main__":
    unittest.main()
