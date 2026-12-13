import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import worker

QUEUE = "https://sqs.us-east-1.amazonaws.com/123/test-queue"


def message(number):
    return {"MessageId": f"m{number}", "ReceiptHandle": f"r{number}", "Body": f"body{number}"}


class ProcessMessagesTests(unittest.TestCase):
    def test_only_successful_messages_are_deleted(self):
        sqs = Mock()

        def handle(body):
            if body == "body2":
                raise RuntimeError("boom")

        with patch("worker.handle_message", side_effect=handle):
            worker.process_messages(sqs, QUEUE, [message(1), message(2), message(3)])

        deleted = [call.kwargs["ReceiptHandle"] for call in sqs.delete_message.call_args_list]
        self.assertEqual(deleted, ["r1", "r3"])

    def test_a_failed_delete_does_not_stop_the_batch(self):
        from botocore.exceptions import ClientError

        sqs = Mock()
        sqs.delete_message.side_effect = [ClientError({"Error": {"Code": "Throttling"}}, "DeleteMessage"), None]
        with patch("worker.handle_message"):
            worker.process_messages(sqs, QUEUE, [message(1), message(2)])
        self.assertEqual(sqs.delete_message.call_count, 2)


if __name__ == "__main__":
    unittest.main()
