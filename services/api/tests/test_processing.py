import json
import sys
import unittest
from datetime import datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import processing
from processing import MAX_PDF_PAGES, MAX_TEXT_CHARACTERS, RetryableError, handle_message, parse_event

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
        patcher = patch("processing.extract_text")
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


def blank_pdf(pages=1, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    if password:
        writer.encrypt(password)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class ExtractTextTests(unittest.TestCase):
    def setUp(self):
        self.files = Mock()
        self.files.find_one.return_value = {
            "key": KEY, "userId": "alice", "status": "uploaded", "contentType": "text/plain",
        }
        self.file_text = Mock()
        self.body = b"hello brave new world"
        self.s3 = Mock()
        self.s3.get_object.side_effect = lambda **_: {"Body": BytesIO(self.body)}
        settings = Mock(files_bucket="bucket")
        for target, value in (
            ("processing.get_files_collection", self.files),
            ("processing.get_file_text_collection", self.file_text),
            ("processing.get_s3_client", self.s3),
            ("processing.get_settings", settings),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_extraction(self):
        handle_message(s3_event())

    def status_update(self):
        query, update = self.files.update_one.call_args.args
        self.assertEqual(query, {"key": KEY, "status": "uploaded"})
        return update["$set"]

    def test_txt_is_stored_and_marked_processed(self):
        self.run_extraction()
        self.s3.get_object.assert_called_once_with(Bucket="bucket", Key=KEY)
        query, update = self.file_text.update_one.call_args.args
        self.assertEqual(query, {"key": KEY})
        self.assertTrue(self.file_text.update_one.call_args.kwargs["upsert"])
        self.assertEqual(update["$set"]["text"], "hello brave new world")
        self.assertEqual(update["$set"]["wordCount"], 4)
        self.assertEqual(update["$set"]["userId"], "alice")
        self.assertFalse(update["$set"]["truncated"])
        fields = self.status_update()
        self.assertEqual(fields["status"], "processed")
        self.assertEqual(fields["wordCount"], 4)
        self.assertEqual(fields["textPreview"], "hello brave new world")
        self.assertIsInstance(fields["processedAt"], datetime)

    def test_invalid_utf8_is_replaced_not_rejected(self):
        self.body = b"caf\xff au lait"
        self.run_extraction()
        self.assertEqual(self.status_update()["status"], "processed")
        self.assertIn("\ufffd", self.file_text.update_one.call_args.args[1]["$set"]["text"])

    def test_preview_is_cut_short(self):
        self.body = b"a" * 1000
        self.run_extraction()
        self.assertEqual(len(self.status_update()["textPreview"]), 300)

    def test_text_over_the_cap_is_truncated(self):
        self.body = b"word " * MAX_TEXT_CHARACTERS
        self.run_extraction()
        stored = self.file_text.update_one.call_args.args[1]["$set"]
        self.assertEqual(len(stored["text"]), MAX_TEXT_CHARACTERS)
        self.assertTrue(stored["truncated"])

    def test_word_count_covers_the_text_before_truncation(self):
        self.body = b"word " * MAX_TEXT_CHARACTERS
        self.run_extraction()
        stored = self.file_text.update_one.call_args.args[1]["$set"]
        self.assertEqual(stored["wordCount"], MAX_TEXT_CHARACTERS)
        self.assertEqual(self.status_update()["wordCount"], MAX_TEXT_CHARACTERS)

    def test_pdf_text_over_the_cap_is_truncated(self):
        self.files.find_one.return_value["contentType"] = "application/pdf"
        self.body = b"%PDF-1.7"
        page = Mock(extract_text=Mock(return_value="word " * (MAX_TEXT_CHARACTERS // 5)))
        reader = Mock(is_encrypted=False, pages=[page, page, page])
        with patch("processing.PdfReader", return_value=reader):
            self.run_extraction()
        stored = self.file_text.update_one.call_args.args[1]["$set"]
        self.assertEqual(len(stored["text"]), MAX_TEXT_CHARACTERS)
        self.assertTrue(stored["truncated"])
        self.assertEqual(self.status_update()["status"], "processed")

    def stateful_record(self, size_bytes):
        record = {"key": KEY, "userId": "alice", "status": "pending", "sizeBytes": size_bytes, "contentType": "text/plain"}

        def apply_update(query, update, **_):
            if record["status"] == query["status"]:
                record.update(update["$set"])
            return Mock(matched_count=1)

        self.files.find_one.side_effect = lambda _query: record
        self.files.update_one.side_effect = apply_update
        return record

    def test_pending_txt_record_ends_processed_in_one_call(self):
        record = self.stateful_record(2048)
        self.run_extraction()
        self.assertEqual(record["status"], "processed")
        self.assertEqual(record["wordCount"], 4)

    def test_size_mismatch_failed_record_is_skipped_by_extraction(self):
        record = self.stateful_record(1)
        self.run_extraction()
        self.assertEqual(record["status"], "failed")
        self.s3.get_object.assert_not_called()
        self.file_text.update_one.assert_not_called()

    def test_pdf_without_text_is_processed_with_zero_words(self):
        self.files.find_one.return_value["contentType"] = "application/pdf"
        self.body = blank_pdf()
        self.run_extraction()
        fields = self.status_update()
        self.assertEqual(fields["status"], "processed")
        self.assertEqual(fields["wordCount"], 0)

    def assert_failed(self, reason_part):
        fields = self.status_update()
        self.assertEqual(fields["status"], "failed")
        self.assertIn(reason_part, fields["failedReason"])
        self.file_text.update_one.assert_not_called()

    def test_encrypted_pdf_fails_without_retry(self):
        self.files.find_one.return_value["contentType"] = "application/pdf"
        self.body = blank_pdf(password="secret")
        self.run_extraction()
        self.assert_failed("encrypted")

    def test_pdf_with_wrong_header_fails(self):
        self.files.find_one.return_value["contentType"] = "application/pdf"
        self.body = b"not a pdf at all"
        self.run_extraction()
        self.assert_failed("not a valid PDF")

    def test_corrupt_pdf_fails(self):
        self.files.find_one.return_value["contentType"] = "application/pdf"
        self.body = b"%PDF-1.7 this is garbage"
        self.run_extraction()
        self.assert_failed("damaged")

    def test_pdf_over_the_page_cap_fails(self):
        self.files.find_one.return_value["contentType"] = "application/pdf"
        self.body = blank_pdf(pages=MAX_PDF_PAGES + 1)
        self.run_extraction()
        self.assert_failed("pages")

    def test_processed_and_failed_records_are_left_alone(self):
        for status in ("processed", "failed"):
            with self.subTest(status=status):
                self.files.find_one.return_value["status"] = status
                self.run_extraction()
                self.s3.get_object.assert_not_called()
                self.file_text.update_one.assert_not_called()
                self.files.update_one.assert_not_called()

    def test_redelivery_after_a_crash_finishes_the_job(self):
        self.files.update_one.side_effect = [RuntimeError("crash"), Mock()]
        with self.assertRaises(RuntimeError):
            self.run_extraction()
        self.run_extraction()
        self.assertEqual(self.file_text.update_one.call_count, 2)
        self.assertEqual(self.status_update()["status"], "processed")

    def test_storage_errors_propagate_and_leave_the_record_alone(self):
        self.s3.get_object.side_effect = RuntimeError("s3 down")
        with self.assertRaises(RuntimeError):
            self.run_extraction()
        self.files.update_one.assert_not_called()

    def test_text_store_errors_propagate_and_leave_the_record_alone(self):
        self.file_text.update_one.side_effect = RuntimeError("mongo down")
        with self.assertRaises(RuntimeError):
            self.run_extraction()
        self.files.update_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
