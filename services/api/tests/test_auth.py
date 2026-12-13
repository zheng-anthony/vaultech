import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from config import Settings
from handlers import auth
from main import app

VALID = {"filename": "report.pdf", "contentType": "application/pdf", "sizeBytes": 2048}


class AuthTestCase(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(_env_file=None, files_bucket="b", app_password="correct horse")
        for target in ("handlers.files.get_settings", "handlers.auth.get_settings"):
            patcher = patch(target, return_value=self.settings)
            patcher.start()
            self.addCleanup(patcher.stop)
        sleep = patch("handlers.auth.time.sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        self.s3 = Mock()
        self.s3.generate_presigned_url.return_value = "https://example.test/signed"
        self.files = Mock()
        for target, value in (("handlers.files.get_s3_client", self.s3), ("handlers.files.get_files_collection", self.files)):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(app)

    def login(self, password="correct horse"):
        return self.client.post("/auth/login", json={"password": password})


class GateTests(AuthTestCase):
    def test_every_files_route_requires_the_password(self):
        self.assertEqual(self.client.get("/files/").status_code, 401)
        self.assertEqual(self.client.post("/files/presign", json=VALID).status_code, 401)
        self.assertEqual(self.client.get("/files/status", params={"key": "k"}).status_code, 401)
        self.assertEqual(self.client.get("/auth/session").status_code, 401)
        self.s3.generate_presigned_url.assert_not_called()
        self.files.insert_one.assert_not_called()

    def test_login_unlocks_the_files_routes(self):
        response = self.login()
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.get("/auth/session").status_code, 204)
        self.assertEqual(self.client.post("/files/presign", json=VALID).status_code, 200)

    def test_wrong_password_is_rejected_and_slowed(self):
        response = self.login("wrong")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"message": "Incorrect password."})
        self.assertNotIn("set-cookie", response.headers)
        self.sleep.assert_called_once()

    def test_logout_locks_again(self):
        self.login()
        self.client.post("/auth/logout")
        self.assertEqual(self.client.get("/auth/session").status_code, 401)

    def test_session_cookie_is_http_only_and_secure_over_https(self):
        cookie = self.login().headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertNotIn("secure", cookie)
        proxied = self.client.post(
            "/auth/login", json={"password": "correct horse"}, headers={"x-forwarded-proto": "https"},
        )
        self.assertIn("secure", proxied.headers["set-cookie"].lower())

    def test_invalid_login_bodies_are_rejected(self):
        for body in [{}, {"password": ""}, {"password": 5}, {"password": "x", "extra": 1}]:
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/auth/login", json=body).status_code, 400)

    def test_gate_is_off_without_a_password(self):
        self.settings.app_password = None
        self.assertEqual(self.client.get("/auth/session").status_code, 204)
        self.assertEqual(self.login("anything").status_code, 204)
        self.assertNotIn("set-cookie", self.login("anything").headers)
        self.assertEqual(self.client.post("/files/presign", json=VALID).status_code, 200)


class TokenTests(unittest.TestCase):
    def test_token_round_trip(self):
        self.assertTrue(auth.valid_token("pw", auth.make_token("pw", now=1000), now=1001))

    def test_token_expires(self):
        token = auth.make_token("pw", now=1000)
        self.assertFalse(auth.valid_token("pw", token, now=1000 + auth.SESSION_SECONDS + 1))

    def test_token_from_another_password_or_tampered_is_rejected(self):
        token = auth.make_token("pw", now=1000)
        self.assertFalse(auth.valid_token("other", token, now=1001))
        expires, signature = token.split(".")
        self.assertFalse(auth.valid_token("pw", f"{int(expires) + 999}.{signature}", now=1001))
        for bad in [None, "", "garbage", "abc.def", ".", "1.2.3"]:
            with self.subTest(token=bad):
                self.assertFalse(auth.valid_token("pw", bad, now=1001))


if __name__ == "__main__":
    unittest.main()
