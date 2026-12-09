import json
from datetime import datetime, timezone
from urllib.parse import unquote_plus

from db import get_files_collection


def mark_uploaded(key: str):
    files = get_files_collection()
    # Only pending records are updated, so a duplicate message changes nothing.
    result = files.update_one(
        {"key": key, "status": "pending"},
        {"$set": {"status": "uploaded", "uploadedAt": datetime.now(timezone.utc)}},
    )
    if result.matched_count == 0 and files.find_one({"key": key}, {"_id": 1}) is None:
        # The presign endpoint inserts the record before returning the URL, so a
        # missing record is unexpected. Fail so the message is retried, then dead-lettered.
        raise LookupError(f"No file record for key {key}")


def process_message(body: str):
    message = json.loads(body)
    # S3 sends a test message when notifications are first configured.
    for record in message.get("Records", []):
        # Keys in S3 events are URL-encoded ("a b" arrives as "a+b").
        mark_uploaded(unquote_plus(record["s3"]["object"]["key"]))


def handler(event, context):
    failures = []
    for record in event["Records"]:
        try:
            process_message(record["body"])
        except Exception as error:
            print(f"Failed message {record['messageId']}: {error!r}")
            failures.append({"itemIdentifier": record["messageId"]})
    # Only the failed messages go back to the queue; the rest are deleted.
    return {"batchItemFailures": failures}
