"""Turn an S3 upload event into a status change in MongoDB.

This module knows nothing about SQS. The worker hands it a message body, and it
either finishes (the message can be deleted) or raises (the message is retried).
Every change is a conditional update, so handling the same event twice is harmless.
"""

import json
import logging
from datetime import datetime, timezone
from urllib.parse import unquote_plus

from db import get_files_collection

logger = logging.getLogger(__name__)

UPLOAD_PREFIX = "uploads/"


class RetryableError(Exception):
    """Something that may fix itself, such as an event arriving before its record."""


def parse_event(body: str) -> list[tuple[str, int | None]]:
    """Return (key, size) for each uploaded document in an S3 event message."""
    try:
        event = json.loads(body)
    except ValueError:
        logger.warning("Dropping a message that is not JSON")
        return []
    if not isinstance(event, dict) or event.get("Event") == "s3:TestEvent":
        # S3 sends a test event when the notification is created.
        return []

    uploads = []
    for record in event.get("Records", []):
        try:
            if not record["eventName"].startswith("ObjectCreated"):
                continue
            s3_object = record["s3"]["object"]
            # Keys arrive URL-encoded ("a b" becomes "a+b").
            key = unquote_plus(s3_object["key"])
            size = s3_object.get("size")
        except (KeyError, TypeError, AttributeError):
            logger.warning("Skipping a malformed event record")
            continue
        if key.startswith(UPLOAD_PREFIX):
            uploads.append((key, size))
    return uploads


def mark_uploaded(key: str, size: int | None) -> None:
    """Flip one record from pending to uploaded, or to failed if the size is wrong."""
    files = get_files_collection()
    record = files.find_one({"key": key})
    if record is None:
        # Presign saves the record before the browser can upload, so this is rare.
        # Retrying gives a slow write time to land before the message goes to the DLQ.
        raise RetryableError(f"No record yet for {key}")
    if record.get("status") != "pending":
        # Already handled, such as a duplicate event.
        return

    if size is not None and size != record.get("sizeBytes"):
        files.update_one(
            {"key": key, "status": "pending"},
            {"$set": {"status": "failed", "failedReason": "The uploaded file does not match its declared size."}},
        )
        logger.warning("Size mismatch for %s: event says %s, record says %s", key, size, record.get("sizeBytes"))
        return

    # Only a pending record changes. matched_count of 0 means another worker
    # flipped it first, which is fine.
    result = files.update_one(
        {"key": key, "status": "pending"},
        {"$set": {"status": "uploaded", "uploadedAt": datetime.now(timezone.utc)}},
    )
    if result.matched_count:
        logger.info("Marked %s uploaded", key)


def handle_message(body: str) -> None:
    """Process one SQS message body. Raises if the message should be retried."""
    for key, size in parse_event(body):
        mark_uploaded(key, size)
