import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import worker


def sqs_event(*keys, message_id="m1"):
    body = {"Records": [{"s3": {"object": {"key": key}}} for key in keys]}
    return {"Records": [{"messageId": message_id, "body": json.dumps(body)}]}


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.files = Mock()
        self.files.update_one.return_value = Mock(matched_count=1)
        patcher = patch("worker.get_files_collection", return_value=self.files)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_marks_pending_record_uploaded_by_key(self):
        result = worker.handler(sqs_event("uploads/alice/123"), None)
        self.assertEqual(result, {"batchItemFailures": []})
        query, update = self.files.update_one.call_args.args
        self.assertEqual(query, {"key": "uploads/alice/123", "status": "pending"})
        self.assertEqual(update["$set"]["status"], "uploaded")

    def test_decodes_url_encoded_keys(self):
        worker.handler(sqs_event("uploads/alice/a+b%2Bc"), None)
        self.assertEqual(self.files.update_one.call_args.args[0]["key"], "uploads/alice/a b+c")

    def test_duplicate_message_for_uploaded_record_succeeds(self):
        self.files.update_one.return_value = Mock(matched_count=0)
        self.files.find_one.return_value = {"_id": 1}
        self.assertEqual(worker.handler(sqs_event("uploads/alice/123"), None), {"batchItemFailures": []})

    def test_missing_record_is_reported_for_retry(self):
        self.files.update_one.return_value = Mock(matched_count=0)
        self.files.find_one.return_value = None
        result = worker.handler(sqs_event("uploads/alice/123", message_id="m9"), None)
        self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": "m9"}]})

    def test_database_error_is_reported_for_retry(self):
        self.files.update_one.side_effect = RuntimeError("down")
        result = worker.handler(sqs_event("uploads/alice/123"), None)
        self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": "m1"}]})

    def test_only_failed_messages_in_a_batch_are_reported(self):
        self.files.update_one.side_effect = [Mock(matched_count=1), RuntimeError("down")]
        event = {"Records": sqs_event("uploads/a/1", message_id="ok")["Records"]
                 + sqs_event("uploads/a/2", message_id="bad")["Records"]}
        self.assertEqual(worker.handler(event, None), {"batchItemFailures": [{"itemIdentifier": "bad"}]})

    def test_s3_test_message_is_ignored(self):
        event = {"Records": [{"messageId": "t", "body": json.dumps({"Event": "s3:TestEvent"})}]}
        self.assertEqual(worker.handler(event, None), {"batchItemFailures": []})
        self.files.update_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
