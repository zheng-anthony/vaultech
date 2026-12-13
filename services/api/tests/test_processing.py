import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import processing
from processing import RetryableError, handle_message, parse_event

KEY = "uploads/alice/123"


def s3_event(key=KEY, size=2048, event_name="ObjectCreated:Put"):
    return json.dumps({"Records": [{
        "eventName": event_name,
        "s3": {"object": {"key": key, "size": size}},
    }]})


class ParseEventTests(unittest.TestCase):
    def test_reads_key_and_size(self):
        self.assertEqual(parse_event(s3_event()), [(KEY, 2048)])

    def test_keys_are_url_decoded(self):
        self.assertEqual(parse_event(s3_event(key="uploads/alice/a+b%2Bc")), [("uploads/alice/a b+c", 2048)])

    def test_test_events_are_ignored(self):
        body = json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"})
        self.assertEqual(parse_event(body), [])

    def test_keys_outside_uploads_are_ignored(self):
        self.assertEqual(parse_event(s3_event(key="other/file.pdf")), [])

    def test_non_creation_events_are_ignored(self):
        self.assertEqual(parse_event(s3_event(event_name="ObjectRemoved:Delete")), [])

    def test_garbage_is_dropped_without_raising(self):
        for body in ["not json", "[]", "{}", json.dumps({"Records": [{"s3": {}}]})]:
            with self.subTest(body=body):
                self.assertEqual(parse_event(body), [])


class MarkUploadedTests(unittest.TestCase):
    def setUp(self):
        self.files = Mock()
        self.files.find_one.return_value = {"key": KEY, "status": "pending", "sizeBytes": 2048}
        self.files.update_one.return_value = Mock(matched_count=1)
        patcher = patch("processing.get_files_collection", return_value=self.files)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pending_record_is_marked_uploaded(self):
        handle_message(s3_event())
        query, update = self.files.update_one.call_args.args
        self.assertEqual(query, {"key": KEY, "status": "pending"})
        self.assertEqual(update["$set"]["status"], "uploaded")
        self.assertIsInstance(update["$set"]["uploadedAt"], datetime)

    def test_duplicate_event_changes_nothing(self):
        self.files.find_one.return_value["status"] = "uploaded"
        handle_message(s3_event())
        self.files.update_one.assert_not_called()

    def test_losing_a_race_is_not_an_error(self):
        self.files.update_one.return_value = Mock(matched_count=0)
        handle_message(s3_event())

    def test_size_mismatch_marks_the_record_failed(self):
        handle_message(s3_event(size=1))
        query, update = self.files.update_one.call_args.args
        self.assertEqual(query, {"key": KEY, "status": "pending"})
        self.assertEqual(update["$set"]["status"], "failed")
        self.assertIn("size", update["$set"]["failedReason"])

    def test_missing_record_is_retried(self):
        self.files.find_one.return_value = None
        with self.assertRaises(RetryableError):
            handle_message(s3_event())
        self.files.update_one.assert_not_called()

    def test_database_errors_propagate_so_the_message_is_retried(self):
        self.files.update_one.side_effect = RuntimeError("down")
        with self.assertRaises(RuntimeError):
            handle_message(s3_event())


if __name__ == "__main__":
    unittest.main()
