import base64
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import boto3
from bson import ObjectId
from botocore.config import Config
from botocore.exceptions import ClientError, NoCredentialsError
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from config import Settings
from handlers import auth, files
from main import app

SECRET = "test-secret"
VALID = {"filename": "report.pdf", "contentType": "application/pdf", "sizeBytes": 2048}


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(_env_file=None, files_bucket="test-bucket", session_secret=SECRET)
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
        self.sign_in("alice")

    def sign_in(self, user_id):
        self.client.cookies.clear()
        self.client.cookies.set(auth.SESSION_COOKIE, auth.make_token(SECRET, user_id))

    def presign(self, body=None):
        return self.client.post("/files/presign", json=VALID if body is None else body)


class IdentityTests(ApiTestCase):
    def test_requests_run_as_the_signed_in_user(self):
        self.presign()
        self.assertEqual(self.files.insert_one.call_args.args[0]["userId"], "alice")

    def test_another_user_is_scoped_to_their_own_records(self):
        self.sign_in("bob")
        self.files.find_one.return_value = None
        self.client.get("/files/status", params={"key": "uploads/alice/123"})
        self.assertEqual(self.files.find_one.call_args.args[0], {"key": "uploads/alice/123", "userId": "bob"})

    def test_requests_without_a_valid_cookie_are_rejected(self):
        self.client.cookies.clear()
        self.assertEqual(self.presign().status_code, 401)
        self.client.cookies.set(auth.SESSION_COOKIE, "alice.9999999999.forged")
        self.assertEqual(self.presign().status_code, 401)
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
    NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        super().setUp()
        clock_patch = patch("handlers.files.utc_now", return_value=self.NOW)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        self.query = self.files.find.return_value.sort.return_value.limit

    @staticmethod
    def record(index, **overrides):
        record = {
            "_id": ObjectId(f"{index:024x}"),
            "key": f"uploads/alice/{index}",
            "filename": f"file-{index}.pdf",
            "contentType": "application/pdf",
            "status": "uploaded",
            "sizeBytes": 2048,
            "createdAt": datetime(2026, 12, 1, 0, 0, 0) + timedelta(minutes=index),
        }
        record.update(overrides)
        return record

    def rows(self, count):
        return [self.record(index) for index in range(count, 0, -1)]

    def test_serializes_a_record(self):
        self.query.return_value = [self.record(
            1, uploadedAt=datetime(2026, 12, 2, 3, 4, 5), status="processed",
        )]
        response = self.client.get("/files/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "files": [{
                "key": "uploads/alice/1", "filename": "file-1.pdf", "contentType": "application/pdf",
                "status": "processed", "sizeBytes": 2048, "lastModified": "2026-12-02T03:04:05+00:00",
            }],
            "nextToken": None,
        })

    def test_last_modified_falls_back_to_the_creation_time(self):
        self.query.return_value = [self.record(1)]
        file = self.client.get("/files/").json()["files"][0]
        self.assertEqual(file["lastModified"], "2026-12-01T00:01:00+00:00")

    def test_missing_names_and_types_fall_back(self):
        self.query.return_value = [self.record(1, filename=None, contentType=None, status=None)]
        file = self.client.get("/files/").json()["files"][0]
        self.assertEqual(file["filename"], "1")
        self.assertEqual(file["contentType"], "application/octet-stream")
        self.assertEqual(file["status"], "unknown")

    def test_each_file_reports_its_own_status(self):
        self.query.return_value = [self.record(index, status=status) for index, status in enumerate(("uploaded", "pending", "failed"), 1)]
        statuses = [file["status"] for file in self.client.get("/files/").json()["files"]]
        self.assertEqual(statuses, ["uploaded", "pending", "failed"])

    def test_query_is_scoped_to_the_user_newest_first_and_hides_stale_pending(self):
        self.query.return_value = []
        self.client.get("/files/")
        find_args = self.files.find.call_args.args
        self.assertEqual(find_args[0], {"$and": [
            {"userId": "alice", "createdAt": {"$type": "date"}},
            {"$or": [
                {"status": {"$ne": "pending"}},
                {"createdAt": {"$gte": self.NOW - timedelta(seconds=files.STALE_PENDING_SECONDS)}},
            ]},
        ]})
        self.files.find.return_value.sort.assert_called_once_with([("createdAt", -1), ("_id", -1)])
        self.query.assert_called_once_with(files.PAGE_SIZE + 1)
        self.assertEqual(files.PAGE_SIZE, 24)

    def test_a_full_page_with_more_behind_it_returns_a_token(self):
        self.query.return_value = self.rows(25)
        body = self.client.get("/files/").json()
        self.assertEqual(len(body["files"]), 24)
        self.assertIsNotNone(body["nextToken"])

    def test_the_last_page_has_no_token(self):
        self.query.return_value = self.rows(24)
        body = self.client.get("/files/").json()
        self.assertEqual(len(body["files"]), 24)
        self.assertIsNone(body["nextToken"])

    def test_the_token_resumes_after_the_last_row_of_the_previous_page(self):
        self.query.return_value = self.rows(25)
        token = self.client.get("/files/").json()["nextToken"]
        last_returned = self.rows(25)[23]
        self.query.return_value = []
        self.client.get("/files/", params={"continuationToken": token})
        cursor_condition = self.files.find.call_args.args[0]["$and"][2]
        created = last_returned["createdAt"].replace(tzinfo=timezone.utc)
        self.assertEqual(cursor_condition, {"$or": [
            {"createdAt": {"$lt": created}},
            {"createdAt": created, "_id": {"$lt": last_returned["_id"]}},
        ]})

    def test_invalid_page_tokens_are_rejected_before_any_query(self):
        valid_id = "0" * 24
        def token(text):
            return base64.urlsafe_b64encode(text.encode()).decode()
        for bad in (
            "", "not base64!", "x" * 201, token("nope"), token(f"not-a-date|{valid_id}"),
            token(f"2026-12-01T00:00:00|{valid_id}"), token("2026-12-01T00:00:00+00:00|zzz"),
            token(f"2026-12-01T00:00:00+00:00|{valid_id}|extra"),
        ):
            with self.subTest(token=bad[:30]):
                response = self.client.get("/files/", params={"continuationToken": bad})
                self.assertEqual(response.status_code, 400)
        self.files.find.assert_not_called()

    def test_database_failure_while_listing_is_reported(self):
        self.query.side_effect = PyMongoError("down")
        self.assertEqual(self.client.get("/files/").status_code, 503)

    def test_anonymous_listing_never_touches_the_database(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/files/").status_code, 401)
        self.files.find.assert_not_called()

    def test_no_files(self):
        self.query.return_value = []
        self.assertEqual(self.client.get("/files/").json(), {"files": [], "nextToken": None})

    def test_listing_does_not_read_storage(self):
        self.query.return_value = self.rows(3)
        self.client.get("/files/")
        self.s3.list_objects_v2.assert_not_called()


class SnippetTests(unittest.TestCase):
    def test_words_ignore_operators_short_words_and_duplicates(self):
        self.assertEqual(files.query_words('"Quarterly report" -draft a Report x'), ["quarterly", "report"])

    def test_snippet_is_cut_around_the_first_match_with_ellipses(self):
        text = "a" * 100 + " budget " + "b" * 300
        segments = files.build_snippet(text, "BUDGET")
        self.assertEqual(segments[1:2], [{"text": "budget", "match": True}])
        joined = "".join(segment["text"] for segment in segments)
        self.assertTrue(joined.startswith("…"))
        self.assertTrue(joined.endswith("…"))
        self.assertEqual(len(joined), files.SNIPPET_LENGTH + 2)
        self.assertEqual(segments[0]["match"], False)

    def test_every_query_word_is_marked_and_adjacent_matches_merge(self):
        segments = files.build_snippet("see foobar and Baz here", "foo bar baz")
        self.assertEqual(segments, [
            {"text": "see ", "match": False},
            {"text": "foobar", "match": True},
            {"text": " and ", "match": False},
            {"text": "Baz", "match": True},
            {"text": " here", "match": False},
        ])

    def test_text_without_a_word_falls_back_to_the_start(self):
        segments = files.build_snippet("x" * 300, "running")
        self.assertEqual(segments, [{"text": "x" * files.SNIPPET_LENGTH + "…", "match": False}])

    def test_short_text_without_a_word_has_no_ellipsis(self):
        self.assertEqual(files.build_snippet("hello  world\n", "zzz"), [{"text": "hello world", "match": False}])

    def test_regex_special_characters_in_the_query_are_literal(self):
        segments = files.build_snippet("cost is (ab+cd)* total", '"(ab+cd)*"')
        self.assertEqual([s["text"] for s in segments if s["match"]], ["ab", "cd"])
        self.assertEqual(files.build_snippet("anything", "((("), [{"text": "anything", "match": False}])

    def test_unicode_text_is_matched_case_insensitively(self):
        segments = files.build_snippet("Le café ÉTÉ très bon", "été")
        self.assertEqual([s["text"] for s in segments if s["match"]], ["ÉTÉ"])
        self.assertEqual("".join(s["text"] for s in segments), "Le café ÉTÉ très bon")

    def test_empty_text_has_no_snippet(self):
        self.assertEqual(files.build_snippet("   ", "word"), [])


class SearchTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.file_text = Mock()
        text_patch = patch("handlers.files.get_file_text_collection", return_value=self.file_text)
        text_patch.start()
        self.addCleanup(text_patch.stop)
        self.text_cursor = Mock()
        self.text_query = self.text_cursor.sort.return_value.limit
        self.text_query.return_value = []
        self.file_text.find.side_effect = self.find_text
        self.by_key = []
        self.by_name = []
        self.files.find.side_effect = self.find_files

    def find_text(self, query, projection=None):
        if "$text" in query:
            return self.text_cursor
        wanted = query["key"]["$in"]
        return [hit for hit in self.text_query.return_value if hit["key"] in wanted]

    def find_files(self, query, projection=None):
        if "key" in query:
            return list(self.by_key)
        cursor = Mock()
        cursor.sort.return_value.limit.return_value = list(self.by_name)
        return cursor

    @staticmethod
    def record(index, **overrides):
        record = {
            "_id": ObjectId(f"{index:024x}"),
            "key": f"uploads/alice/{index}",
            "filename": f"file-{index}.pdf",
            "contentType": "application/pdf",
            "status": "processed",
            "sizeBytes": 2048,
            "createdAt": datetime(2026, 12, 1, 0, index, 0),
        }
        record.update(overrides)
        return record

    def search(self, q="budget"):
        return self.client.get("/files/search", params={"q": q})

    def test_invalid_queries_are_rejected_before_any_lookup(self):
        for q in ("", "   ", "a", " a ", "x" * 101):
            with self.subTest(q=q):
                self.assertEqual(self.search(q).status_code, 400)
        self.assertEqual(self.client.get("/files/search").status_code, 400)
        self.file_text.find.assert_not_called()
        self.files.find.assert_not_called()

    def test_boundary_lengths_are_accepted(self):
        self.assertEqual(self.search("ab").status_code, 200)
        self.assertEqual(self.search("x" * 100).status_code, 200)
        self.assertEqual(self.search("  ab  ").status_code, 200)
        self.assertEqual(self.file_text.find.call_args.args[0]["$text"], {"$search": "ab"})

    def test_content_results_follow_the_text_score_order(self):
        self.text_query.return_value = [
            {"key": "uploads/alice/2", "text": "the budget is final"},
            {"key": "uploads/alice/1", "text": "a budget draft"},
        ]
        self.by_key = [self.record(1), self.record(2)]
        results = self.search().json()["results"]
        self.assertEqual([r["key"] for r in results], ["uploads/alice/2", "uploads/alice/1"])
        self.assertEqual(results[0]["matchedIn"], ["content"])
        self.assertIn({"text": "budget", "match": True}, results[0]["snippet"])
        self.assertEqual(results[0]["filename"], "file-2.pdf")
        self.text_cursor.sort.assert_called_once_with([("score", {"$meta": "textScore"})])
        self.text_query.assert_called_once_with(files.CONTENT_CANDIDATE_LIMIT)
        self.assertEqual(self.file_text.find.call_args_list[0].args[1], {"key": 1, "score": {"$meta": "textScore"}})

    def test_filename_only_match_has_no_snippet_and_comes_after_content_matches(self):
        self.text_query.return_value = [{"key": "uploads/alice/1", "text": "budget"}]
        self.by_key = [self.record(1)]
        self.by_name = [self.record(3, filename="budget.txt")]
        results = self.search().json()["results"]
        self.assertEqual([r["key"] for r in results], ["uploads/alice/1", "uploads/alice/3"])
        self.assertIsNone(results[1]["snippet"])
        self.assertEqual(results[1]["matchedIn"], ["filename"])

    def test_a_file_matching_both_appears_once(self):
        self.text_query.return_value = [{"key": "uploads/alice/1", "text": "the budget"}]
        self.by_key = [self.record(1, filename="budget.pdf")]
        self.by_name = [self.record(1, filename="budget.pdf")]
        results = self.search().json()["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["matchedIn"], ["content", "filename"])
        self.assertIsNotNone(results[0]["snippet"])

    def test_a_query_word_inside_a_longer_word_is_marked(self):
        self.text_query.return_value = [{"key": "uploads/alice/1", "text": "we were jogging daily"}]
        self.by_key = [self.record(1)]
        snippet = self.search("jog").json()["results"][0]["snippet"]
        self.assertEqual(snippet, [
            {"text": "we were ", "match": False},
            {"text": "jog", "match": True},
            {"text": "ging daily", "match": False},
        ])

    def test_no_word_found_uses_the_start_of_the_text(self):
        self.text_query.return_value = [{"key": "uploads/alice/1", "text": "running fast"}]
        self.by_key = [self.record(1)]
        snippet = self.search("-run walks").json()["results"][0]["snippet"]
        self.assertEqual(snippet, [{"text": "running fast", "match": False}])

    def test_every_query_is_scoped_to_the_user_and_searchable_statuses(self):
        self.text_query.return_value = [{"key": "uploads/alice/1", "text": "budget"}]
        self.by_key = [self.record(1)]
        self.search("bud.get")
        text_calls = self.file_text.find.call_args_list
        self.assertEqual(len(text_calls), 2)
        for call in text_calls:
            self.assertEqual(call.args[0]["userId"], "alice")
        self.assertEqual(text_calls[1].args[0]["key"], {"$in": ["uploads/alice/1"]})
        self.assertEqual(text_calls[1].args[1], {"key": 1, "text": 1})
        calls = self.files.find.call_args_list
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call.args[0]["userId"], "alice")
            self.assertEqual(call.args[0]["status"], {"$in": ["uploaded", "processed"]})
            self.assertEqual(call.args[1], files.LIST_FIELDS)
        self.assertEqual(calls[0].args[0]["key"], {"$in": ["uploads/alice/1"]})
        self.assertEqual(calls[1].args[0]["filename"], {"$regex": r"bud\.get", "$options": "i"})

    def test_content_hits_whose_file_is_not_searchable_are_dropped(self):
        self.text_query.return_value = [
            {"key": "uploads/alice/1", "text": "budget"},
            {"key": "uploads/alice/2", "text": "budget"},
        ]
        self.by_key = [self.record(2)]
        results = self.search().json()["results"]
        self.assertEqual([r["key"] for r in results], ["uploads/alice/2"])

    def test_no_matches(self):
        self.assertEqual(self.search().json(), {"results": []})
        self.assertEqual(self.files.find.call_count, 1)

    def test_at_most_twenty_results(self):
        self.text_query.return_value = [{"key": f"uploads/alice/{i}", "text": "budget"} for i in range(1, 21)]
        self.by_key = [self.record(i) for i in range(1, 21)]
        self.by_name = [self.record(i, filename="budget.pdf") for i in range(21, 41)]
        results = self.search().json()["results"]
        self.assertEqual(len(results), 20)
        self.assertEqual(results[0]["key"], "uploads/alice/1")

    def test_match_in_filename_is_decided_from_the_record_not_the_newest_filename_hits(self):
        self.text_query.return_value = [{"key": "uploads/alice/1", "text": "the budget"}]
        self.by_key = [self.record(1, filename="Old BUDGET.pdf")]
        self.by_name = [self.record(i, filename="budget.txt") for i in range(2, 22)]
        results = self.search("budget").json()["results"]
        self.assertEqual(results[0]["key"], "uploads/alice/1")
        self.assertEqual(results[0]["matchedIn"], ["content", "filename"])

    def test_negation_only_query_skips_the_text_search_but_returns_filename_matches(self):
        self.by_name = [self.record(3, filename="-foo notes.txt")]
        response = self.search("-foo")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r["key"] for r in response.json()["results"]], ["uploads/alice/3"])
        self.assertEqual(response.json()["results"][0]["matchedIn"], ["filename"])
        self.file_text.find.assert_not_called()

    def test_operator_only_query_returns_an_empty_list(self):
        response = self.search('"" -')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"results": []})
        self.file_text.find.assert_not_called()

    def test_control_characters_are_rejected_before_any_lookup(self):
        for q in ("bud\x00get", "bud\x01get", "bud\tget", "bud\x7fget"):
            with self.subTest(q=q):
                self.assertEqual(self.search(q).status_code, 400)
        self.file_text.find.assert_not_called()
        self.files.find.assert_not_called()

    def test_pages_are_filled_past_non_searchable_candidates(self):
        keys = [f"uploads/alice/{i}" for i in range(1, 26)]
        self.text_query.return_value = [{"key": key, "text": "budget"} for key in keys]
        missing = {f"uploads/alice/{i}" for i in (2, 4, 6, 8, 10, 12, 14, 16)}
        self.by_key = [self.record(i) for i in range(1, 26) if f"uploads/alice/{i}" not in missing]
        self.by_name = [self.record(40, filename="budget.txt"), self.record(41, filename="budget2.txt")]
        results = self.search().json()["results"]
        self.assertEqual(len(results), 19)
        self.assertEqual(len([r for r in results if r["matchedIn"] == ["content"]]), 17)
        self.assertEqual([r["key"] for r in results[:3]], keys[0:1] + [keys[2], keys[4]])
        text_calls = self.file_text.find.call_args_list
        self.assertEqual(len(text_calls), 2)
        self.assertIn("$text", text_calls[0].args[0])
        self.assertEqual(len(text_calls[1].args[0]["key"]["$in"]), 17)
        self.assertEqual(len(self.files.find.call_args_list[0].args[0]["key"]["$in"]), 25)

    def test_content_results_are_capped_after_dropping_non_searchable_candidates(self):
        keys = [f"uploads/alice/{i}" for i in range(1, 31)]
        self.text_query.return_value = [{"key": key, "text": "budget"} for key in keys]
        self.by_key = [self.record(i) for i in range(2, 31)]
        results = self.search().json()["results"]
        self.assertEqual(len(results), 20)
        self.assertEqual(results[0]["key"], "uploads/alice/2")
        self.assertEqual(len(self.file_text.find.call_args_list[1].args[0]["key"]["$in"]), 20)

    def test_database_failures_are_reported(self):
        self.text_query.side_effect = PyMongoError("down")
        self.assertEqual(self.search().status_code, 503)
        self.text_query.side_effect = None
        self.files.find.side_effect = PyMongoError("down")
        self.assertEqual(self.search().status_code, 503)

    def test_anonymous_search_never_touches_the_database(self):
        self.client.cookies.clear()
        self.assertEqual(self.search().status_code, 401)
        self.file_text.find.assert_not_called()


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
