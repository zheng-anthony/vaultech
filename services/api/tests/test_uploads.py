import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, NoCredentialsError
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from config import Settings
from handlers import files
from main import app

VALID = {"filename": "report.pdf", "contentType": "application/pdf", "sizeBytes": 2048}


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(_env_file=None, files_bucket="test-bucket", default_user_id="alice")
        for target in ("handlers.files.get_settings", "handlers.auth.get_settings"):
            settings_patch = patch(target, return_value=self.settings)
            settings_patch.start()
            self.addCleanup(settings_patch.stop)

        self.s3 = Mock()
        self.s3.generate_presigned_url.return_value = "https://test-bucket.s3.amazonaws.com/signed"
        s3_patch = patch("handlers.files.get_s3_client", return_value=self.s3)
        s3_patch.start()
        self.addCleanup(s3_patch.stop)

        self.files = Mock()
        files_patch = patch("handlers.files.get_files_collection", return_value=self.files)
        files_patch.start()
        self.addCleanup(files_patch.stop)

        self.client = TestClient(app)

    def presign(self, body=None):
        return self.client.post("/files/presign", json=VALID if body is None else body)


class IdentityTests(ApiTestCase):
    def test_requests_run_as_the_default_user(self):
        self.presign()
        self.assertEqual(self.files.insert_one.call_args.args[0]["userId"], "alice")

    def test_default_user_ids_with_path_characters_are_rejected(self):
        for user_id in ["alice/bob", "../bob", "", "a" * 129]:
            with self.subTest(user_id=user_id):
                self.settings.default_user_id = user_id
                response = self.presign()
                self.assertEqual(response.status_code, 503)
                self.assertIn("message", response.json())
        self.s3.generate_presigned_url.assert_not_called()
        self.files.insert_one.assert_not_called()


class PresignTests(ApiTestCase):
    def test_signing_binds_type_size_expiry_and_unique_server_key(self):
        first = self.presign()
        second = self.presign()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["Cache-Control"], "no-store")
        data = first.json()
        self.assertNotEqual(data["key"], second.json()["key"])
        self.assertTrue(data["key"].startswith("uploads/alice/"))
        args, kwargs = self.s3.generate_presigned_url.call_args
        self.assertEqual(args, ("put_object",))
        self.assertEqual(kwargs["Params"]["Bucket"], "test-bucket")
        self.assertEqual(kwargs["Params"]["ContentLength"], 2048)
        self.assertEqual(kwargs["Params"]["ContentType"], "application/pdf")
        self.assertEqual(kwargs["ExpiresIn"], 300)
        self.assertEqual(kwargs["HttpMethod"], "PUT")

    def test_invalid_requests_never_sign_or_store(self):
        invalid = [
            {**VALID, "sizeBytes": 0},
            {**VALID, "sizeBytes": 10485761},
            {**VALID, "sizeBytes": "2048"},
            {**VALID, "sizeBytes": True},
            {**VALID, "contentType": "text/plain"},
            {**VALID, "filename": "../report.pdf"},
            {**VALID, "filename": "report.exe"},
            {**VALID, "userId": "another-user"},
            {**VALID, "key": "another-user/report.pdf"},
            [],
        ]
        for body in invalid:
            with self.subTest(body=body):
                response = self.presign(body)
                self.assertEqual(response.status_code, 400)
                self.assertIn("PDF or TXT", response.json()["message"])
        self.s3.generate_presigned_url.assert_not_called()
        self.files.insert_one.assert_not_called()

    def test_presign_records_a_pending_document_for_the_user(self):
        key = self.presign().json()["key"]
        document = self.files.insert_one.call_args.args[0]
        self.assertEqual(document["userId"], "alice")
        self.assertEqual(document["key"], key)
        self.assertEqual(document["filename"], "report.pdf")
        self.assertEqual(document["contentType"], "application/pdf")
        self.assertEqual(document["sizeBytes"], 2048)
        self.assertEqual(document["status"], "pending")
        self.assertIsInstance(document["createdAt"], datetime)

    def test_database_failure_returns_error_and_no_upload_url(self):
        self.files.insert_one.side_effect = PyMongoError("down")
        response = self.presign()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("uploadUrl", response.json())

    def test_missing_bucket_and_credentials_have_controlled_errors(self):
        self.settings.files_bucket = ""
        self.assertEqual(self.presign().status_code, 503)
        self.settings.files_bucket = "test-bucket"
        self.s3.generate_presigned_url.side_effect = NoCredentialsError()
        self.assertEqual(self.presign().status_code, 503)
        self.files.insert_one.assert_not_called()

    def test_real_sdk_signature_includes_exact_length_and_type(self):
        # Offline signing with dummy credentials; no AWS requests are made.
        client = boto3.client(
            "s3", region_name="us-east-1", aws_access_key_id="test",
            aws_secret_access_key="test", config=Config(signature_version="s3v4"),
        )
        with patch("handlers.files.get_s3_client", return_value=client):
            response = self.presign()
        query = parse_qs(urlparse(response.json()["uploadUrl"]).query)
        self.assertEqual(query["X-Amz-SignedHeaders"], ["content-length;content-type;host"])
        self.assertEqual(query["X-Amz-Expires"], ["300"])


class StorageClientTests(unittest.TestCase):
    def build(self, **overrides):
        settings = Settings(_env_file=None, **overrides)
        files.get_s3_client.cache_clear()
        self.addCleanup(files.get_s3_client.cache_clear)
        with patch("handlers.files.get_settings", return_value=settings), \
                patch("handlers.files.boto3.client") as client:
            files.get_s3_client()
        return client.call_args.kwargs

    def test_r2_settings_are_passed_to_the_client(self):
        kwargs = self.build(
            s3_endpoint_url="https://acct.r2.cloudflarestorage.com",
            s3_access_key_id="key-id", s3_secret_access_key="secret",
        )
        self.assertEqual(kwargs["endpoint_url"], "https://acct.r2.cloudflarestorage.com")
        self.assertEqual(kwargs["aws_access_key_id"], "key-id")
        self.assertEqual(kwargs["aws_secret_access_key"], "secret")
        self.assertEqual(kwargs["region_name"], "auto")

    def test_without_an_endpoint_the_client_uses_aws_defaults(self):
        kwargs = self.build()
        self.assertIsNone(kwargs["endpoint_url"])
        self.assertIsNone(kwargs["aws_access_key_id"])
        self.assertIsNone(kwargs["region_name"])

    def test_aws_s3_uses_the_configured_region_and_no_endpoint(self):
        kwargs = self.build(
            s3_region="us-west-2", s3_access_key_id="key-id", s3_secret_access_key="secret",
        )
        self.assertIsNone(kwargs["endpoint_url"])
        self.assertEqual(kwargs["region_name"], "us-west-2")
        self.assertEqual(kwargs["aws_access_key_id"], "key-id")

    def test_an_explicit_region_wins_over_the_r2_default(self):
        kwargs = self.build(
            s3_endpoint_url="http://localhost:9000", s3_region="us-east-1",
        )
        self.assertEqual(kwargs["region_name"], "us-east-1")


class ListTests(ApiTestCase):
    def test_listing_uses_the_user_prefix_and_serializes_metadata(self):
        self.s3.list_objects_v2.return_value = {"Contents": [{
            "Key": "uploads/alice/123", "Size": 2048,
            "LastModified": datetime(2026, 10, 11, tzinfo=timezone.utc),
        }], "NextContinuationToken": "next-page"}
        response = self.client.get(
            "/files/", params={"continuationToken": "current-page", "prefix": "uploads/bob/"},
        )
        self.assertEqual(response.status_code, 200)
        self.s3.list_objects_v2.assert_called_once_with(
            Bucket="test-bucket", Prefix="uploads/alice/", MaxKeys=100, ContinuationToken="current-page",
        )
        self.assertEqual(response.json(), {
            "files": [{"key": "uploads/alice/123", "sizeBytes": 2048, "lastModified": "2026-10-11T00:00:00+00:00"}],
            "nextToken": "next-page",
        })

    def test_anonymous_listing_never_contacts_storage(self):
        self.settings.app_password = "pw"
        self.assertEqual(self.client.get("/files/").status_code, 401)
        self.s3.list_objects_v2.assert_not_called()

    def test_empty_bucket(self):
        self.s3.list_objects_v2.return_value = {}
        self.assertEqual(self.client.get("/files/").json(), {"files": [], "nextToken": None})

    def test_storage_failure_is_reported_instead_of_an_empty_list(self):
        self.s3.list_objects_v2.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "ListObjectsV2",
        )
        self.assertEqual(self.client.get("/files/").status_code, 503)

    def test_invalid_page_tokens_are_rejected(self):
        self.assertEqual(self.client.get("/files/", params={"continuationToken": ""}).status_code, 400)
        self.s3.list_objects_v2.assert_not_called()
        self.s3.list_objects_v2.side_effect = ClientError({"Error": {"Code": "InvalidArgument"}}, "ListObjectsV2")
        self.assertEqual(self.client.get("/files/", params={"continuationToken": "bad"}).status_code, 400)


class ConfirmTests(ApiTestCase):
    KEY = "uploads/alice/123"

    def setUp(self):
        super().setUp()
        self.files.find_one.return_value = {"key": self.KEY, "userId": "alice", "status": "pending", "sizeBytes": 2048}
        self.s3.head_object.return_value = {"ContentLength": 2048}

    def confirm(self, key=KEY):
        return self.client.post("/files/confirm", json={"key": key})

    def test_pending_record_is_marked_uploaded(self):
        response = self.confirm()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"key": self.KEY, "status": "uploaded"})
        self.files.find_one.assert_called_once_with({"key": self.KEY, "userId": "alice"})
        self.s3.head_object.assert_called_once_with(Bucket="test-bucket", Key=self.KEY)
        query, update = self.files.update_one.call_args.args
        self.assertEqual(query, {"key": self.KEY, "userId": "alice", "status": "pending"})
        self.assertEqual(update["$set"]["status"], "uploaded")
        self.assertIsInstance(update["$set"]["uploadedAt"], datetime)

    def test_another_users_key_is_not_found(self):
        self.files.find_one.return_value = None
        self.assertEqual(self.confirm("uploads/bob/123").status_code, 404)
        self.files.update_one.assert_not_called()

    def test_missing_object_is_a_conflict(self):
        self.s3.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")
        self.assertEqual(self.confirm().status_code, 409)
        self.files.update_one.assert_not_called()

    def test_size_mismatch_is_a_conflict(self):
        self.s3.head_object.return_value = {"ContentLength": 1}
        self.assertEqual(self.confirm().status_code, 409)
        self.files.update_one.assert_not_called()

    def test_already_uploaded_record_succeeds_without_changes(self):
        self.files.find_one.return_value["status"] = "uploaded"
        self.assertEqual(self.confirm().status_code, 200)
        self.s3.head_object.assert_not_called()
        self.files.update_one.assert_not_called()

    def test_database_failure_is_reported(self):
        self.files.update_one.side_effect = PyMongoError("down")
        self.assertEqual(self.confirm().status_code, 503)

    def test_invalid_bodies_are_rejected(self):
        for body in [{}, {"key": ""}, {"key": 5}, {"key": self.KEY, "status": "uploaded"}]:
            with self.subTest(body=body):
                response = self.client.post("/files/confirm", json=body)
                self.assertEqual(response.status_code, 400)
                self.assertIn("key", response.json()["message"])
        self.files.update_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
