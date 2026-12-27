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
            api_access_key_id="key-id", api_secret_access_key="secret",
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
            s3_region="us-west-2", api_access_key_id="key-id", api_secret_access_key="secret",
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
    @staticmethod
    def objects(count):
        return [
            {"Key": f"uploads/alice/{index}", "Size": 1, "LastModified": datetime(2026, 1, 1, 0, index, tzinfo=timezone.utc)}
            for index in range(count)
        ]

    def test_listing_uses_the_user_prefix_and_serializes_metadata(self):
        self.s3.list_objects_v2.return_value = {"Contents": [{
            "Key": "uploads/alice/123", "Size": 2048,
            "LastModified": datetime(2026, 10, 11, tzinfo=timezone.utc),
        }]}
        self.files.find.return_value = [{
            "key": "uploads/alice/123", "filename": "report.pdf", "contentType": "application/pdf",
            "status": "uploaded",
        }]
        response = self.client.get(
            "/files/", params={"prefix": "uploads/bob/"},
        )
        self.assertEqual(response.status_code, 200)
        self.s3.list_objects_v2.assert_called_once_with(
            Bucket="test-bucket", Prefix="uploads/alice/",
        )
        self.assertEqual(response.json(), {
            "files": [{
                "key": "uploads/alice/123", "filename": "report.pdf", "contentType": "application/pdf",
                "status": "uploaded", "sizeBytes": 2048, "lastModified": "2026-10-11T00:00:00+00:00",
            }],
            "nextToken": None,
        })
        self.files.find.assert_called_once()
        self.assertEqual(self.files.find.call_args.args[0], {"userId": "alice", "key": {"$in": ["uploads/alice/123"]}})

    def test_files_without_a_record_fall_back_to_the_key_name(self):
        self.s3.list_objects_v2.return_value = {"Contents": [{
            "Key": "uploads/alice/abc", "Size": 1,
            "LastModified": datetime(2026, 10, 11, tzinfo=timezone.utc),
        }]}
        self.files.find.return_value = []
        file = self.client.get("/files/").json()["files"][0]
        self.assertEqual(file["filename"], "abc")
        self.assertEqual(file["contentType"], "application/octet-stream")
        self.assertEqual(file["status"], "unknown")

    def test_each_file_reports_its_own_status(self):
        self.s3.list_objects_v2.return_value = {"Contents": [
            {"Key": f"uploads/alice/{name}", "Size": 1, "LastModified": datetime(2026, 10, 11, tzinfo=timezone.utc)}
            for name in ("done", "waiting", "broken")
        ]}
        self.files.find.return_value = [
            {"key": "uploads/alice/done", "status": "uploaded"},
            {"key": "uploads/alice/waiting", "status": "pending"},
            {"key": "uploads/alice/broken", "status": "failed"},
        ]
        statuses = [file["status"] for file in self.client.get("/files/").json()["files"]]
        self.assertEqual(statuses, ["uploaded", "pending", "failed"])

    def test_pages_hold_at_most_24_files(self):
        self.assertEqual(files.PAGE_SIZE, 24)
        self.s3.list_objects_v2.return_value = {"Contents": self.objects(30)}
        self.files.find.return_value = []
        body = self.client.get("/files/").json()
        self.assertEqual(len(body["files"]), 24)
        self.assertEqual(body["nextToken"], "24")

    def test_database_failure_while_listing_is_reported(self):
        self.s3.list_objects_v2.return_value = {"Contents": [{
            "Key": "uploads/alice/abc", "Size": 1,
            "LastModified": datetime(2026, 10, 11, tzinfo=timezone.utc),
        }]}
        self.files.find.side_effect = PyMongoError("down")
        self.assertEqual(self.client.get("/files/").status_code, 503)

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
        for token in ("", "bad", "-1", "1.5", "12345678", "\u0663"):
            with self.subTest(token=token):
                response = self.client.get("/files/", params={"continuationToken": token})
                self.assertEqual(response.status_code, 400)
        self.s3.list_objects_v2.assert_not_called()

    def test_newest_files_come_first(self):
        self.s3.list_objects_v2.return_value = {"Contents": [
            {"Key": "uploads/alice/old", "Size": 1, "LastModified": datetime(2026, 1, 1, tzinfo=timezone.utc)},
            {"Key": "uploads/alice/new", "Size": 1, "LastModified": datetime(2026, 3, 1, tzinfo=timezone.utc)},
            {"Key": "uploads/alice/mid", "Size": 1, "LastModified": datetime(2026, 2, 1, tzinfo=timezone.utc)},
        ]}
        self.files.find.return_value = []
        keys = [file["key"] for file in self.client.get("/files/").json()["files"]]
        self.assertEqual(keys, ["uploads/alice/new", "uploads/alice/mid", "uploads/alice/old"])

    def test_the_token_continues_where_the_previous_page_ended(self):
        self.s3.list_objects_v2.return_value = {"Contents": self.objects(30)}
        self.files.find.return_value = []
        first = self.client.get("/files/").json()
        second = self.client.get("/files/", params={"continuationToken": first["nextToken"]}).json()
        keys = [file["key"] for file in first["files"] + second["files"]]
        self.assertEqual(len(keys), 30)
        self.assertEqual(len(set(keys)), 30)
        self.assertIsNone(second["nextToken"])

    def test_storage_pages_are_all_read_before_sorting(self):
        self.s3.list_objects_v2.side_effect = [
            {"Contents": [{"Key": "uploads/alice/a", "Size": 1, "LastModified": datetime(2026, 1, 1, tzinfo=timezone.utc)}],
             "NextContinuationToken": "more"},
            {"Contents": [{"Key": "uploads/alice/b", "Size": 1, "LastModified": datetime(2026, 2, 1, tzinfo=timezone.utc)}]},
        ]
        self.files.find.return_value = []
        keys = [file["key"] for file in self.client.get("/files/").json()["files"]]
        self.assertEqual(keys, ["uploads/alice/b", "uploads/alice/a"])
        self.assertEqual(self.s3.list_objects_v2.call_args.kwargs["ContinuationToken"], "more")


class StatusTests(ApiTestCase):
    KEY = "uploads/alice/123"

    def status(self, key=KEY):
        return self.client.get("/files/status", params={"key": key})

    def test_processed_status_includes_the_word_count(self):
        self.files.find_one.return_value = {"key": self.KEY, "userId": "alice", "status": "processed", "wordCount": 0}
        self.assertEqual(
            self.status().json(), {"key": self.KEY, "status": "processed", "wordCount": 0},
        )

    def test_reports_the_status_of_the_users_own_upload(self):
        self.files.find_one.return_value = {"key": self.KEY, "userId": "alice", "status": "uploaded"}
        response = self.status()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"key": self.KEY, "status": "uploaded"})
        self.files.find_one.assert_called_once_with({"key": self.KEY, "userId": "alice"})

    def test_failed_uploads_include_the_reason(self):
        self.files.find_one.return_value = {"status": "failed", "failedReason": "Wrong size."}
        self.assertEqual(
            self.status().json(), {"key": self.KEY, "status": "failed", "failedReason": "Wrong size."},
        )

    def test_unknown_or_another_users_key_is_not_found(self):
        self.files.find_one.return_value = None
        self.assertEqual(self.status("uploads/bob/123").status_code, 404)

    def test_missing_key_is_rejected(self):
        self.assertEqual(self.client.get("/files/status").status_code, 400)
        self.assertEqual(self.status("").status_code, 400)
        self.files.find_one.assert_not_called()

    def test_database_failure_is_reported(self):
        self.files.find_one.side_effect = PyMongoError("down")
        self.assertEqual(self.status().status_code, 503)

    def test_the_confirm_endpoint_is_gone(self):
        self.assertEqual(self.client.post("/files/confirm", json={"key": self.KEY}).status_code, 404)


class ContentTests(ApiTestCase):
    KEY = "uploads/alice/123"

    def setUp(self):
        super().setUp()
        self.files.find_one.return_value = {
            "key": self.KEY, "userId": "alice", "status": "uploaded",
            "filename": "report.pdf", "contentType": "application/pdf",
        }

    def open(self, key=KEY, disposition="inline"):
        return self.client.get(
            "/files/content", params={"key": key, "disposition": disposition}, follow_redirects=False,
        )

    def test_redirects_to_a_short_lived_signed_url(self):
        response = self.open()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], "https://test-bucket.s3.amazonaws.com/signed")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.files.find_one.assert_called_once_with({"key": self.KEY, "userId": "alice"})
        args = self.s3.generate_presigned_url.call_args
        self.assertEqual(args.args[0], "get_object")
        self.assertEqual(args.kwargs["ExpiresIn"], files.CONTENT_EXPIRY_SECONDS)
        self.assertEqual(args.kwargs["Params"]["Key"], self.KEY)
        self.assertEqual(args.kwargs["Params"]["ResponseContentType"], "application/pdf")

    def test_disposition_and_filename_are_signed_into_the_url(self):
        self.files.find_one.return_value["filename"] = "résumé final.pdf"
        for disposition in ("inline", "attachment"):
            with self.subTest(disposition=disposition):
                self.open(disposition=disposition)
                params = self.s3.generate_presigned_url.call_args.kwargs["Params"]
                self.assertEqual(
                    params["ResponseContentDisposition"],
                    f"{disposition}; filename*=UTF-8''r%C3%A9sum%C3%A9%20final.pdf",
                )

    def test_plain_text_is_served_as_utf8(self):
        self.files.find_one.return_value["contentType"] = "text/plain"
        self.open()
        params = self.s3.generate_presigned_url.call_args.kwargs["Params"]
        self.assertEqual(params["ResponseContentType"], "text/plain; charset=utf-8")

    def test_unknown_other_users_and_unfinished_uploads_are_not_found(self):
        self.files.find_one.return_value = None
        self.assertEqual(self.open("uploads/bob/123").status_code, 404)
        self.files.find_one.return_value = {"status": "pending"}
        self.assertEqual(self.open().status_code, 404)
        self.s3.generate_presigned_url.assert_not_called()

    def test_processed_documents_open_like_uploaded_ones(self):
        self.files.find_one.return_value["status"] = "processed"
        self.assertEqual(self.open().status_code, 302)

    def test_pending_and_failed_documents_are_not_found(self):
        for status in ("pending", "failed"):
            with self.subTest(status=status):
                self.files.find_one.return_value["status"] = status
                self.assertEqual(self.open().status_code, 404)
        self.s3.generate_presigned_url.assert_not_called()

    def test_bad_requests_are_rejected_before_any_lookup(self):
        self.assertEqual(self.open(disposition="download").status_code, 400)
        self.assertEqual(self.open(key="").status_code, 400)
        self.assertEqual(self.client.get("/files/content").status_code, 400)
        self.files.find_one.assert_not_called()

    def test_database_and_storage_failures_are_reported(self):
        self.files.find_one.side_effect = PyMongoError("down")
        self.assertEqual(self.open().status_code, 503)
        self.files.find_one.side_effect = None
        self.s3.generate_presigned_url.side_effect = NoCredentialsError()
        self.assertEqual(self.open().status_code, 503)


if __name__ == "__main__":
    unittest.main()
