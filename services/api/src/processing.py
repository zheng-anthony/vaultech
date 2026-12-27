"""Turn an S3 upload event into a status change in MongoDB.

This module knows nothing about SQS. The worker hands it a message body, and it
either finishes (the message can be deleted) or raises (the message is retried).
Every change is a conditional update, so handling the same event twice is harmless.
"""

import json
import logging
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import unquote_plus

from pypdf import PdfReader

from config import get_settings
from db import get_file_text_collection, get_files_collection
from handlers.files import get_s3_client

logger = logging.getLogger(__name__)

UPLOAD_PREFIX = "uploads/"
MAX_PDF_PAGES = 200
MAX_TEXT_CHARACTERS = 1_000_000
PREVIEW_CHARACTERS = 300
PDF_CONTENT_TYPE = "application/pdf"


class RetryableError(Exception):
    """Something that may fix itself, such as an event arriving before its record."""


class PermanentError(Exception):
    pass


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


def extract_pdf_text(data: bytes) -> str:
    if not data.startswith(b"%PDF-"):
        raise PermanentError("This file is not a valid PDF.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise PermanentError("This PDF is encrypted, so its text cannot be read.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise PermanentError(f"This PDF has more than {MAX_PDF_PAGES} pages.")
        parts = []
        length = 0
        for page in reader.pages:
            page_text = page.extract_text() or ""
            parts.append(page_text)
            length += len(page_text)
            if length > MAX_TEXT_CHARACTERS:
                break
    except PermanentError:
        raise
    except Exception as error:
        logger.exception("Reading a PDF failed")
        raise PermanentError("This PDF is damaged and its text could not be read.") from error
    return "\n".join(parts)


def extract_text_from_bytes(data: bytes, content_type: str) -> str:
    if content_type == PDF_CONTENT_TYPE:
        return extract_pdf_text(data)
    return data.decode("utf-8", errors="replace")


def download_object(key: str) -> bytes:
    bucket = get_settings().files_bucket
    if not bucket:
        raise RetryableError("Upload storage is not configured.")
    return get_s3_client().get_object(Bucket=bucket, Key=key)["Body"].read()


def extract_text(key: str) -> None:
    files = get_files_collection()
    record = files.find_one({"key": key})
    if record is None or record.get("status") != "uploaded":
        return

    try:
        text = extract_text_from_bytes(download_object(key), record.get("contentType", ""))
    except PermanentError as error:
        files.update_one(
            {"key": key, "status": "uploaded"},
            {"$set": {"status": "failed", "failedReason": str(error)}},
        )
        logger.warning("Could not extract text from %s: %s", key, error)
        return

    word_count = len(text.split())
    truncated = len(text) > MAX_TEXT_CHARACTERS
    if truncated:
        text = text[:MAX_TEXT_CHARACTERS]
    now = datetime.now(timezone.utc)

    get_file_text_collection().update_one(
        {"key": key},
        {"$set": {
            "key": key,
            "userId": record.get("userId"),
            "text": text,
            "wordCount": word_count,
            "truncated": truncated,
            "extractedAt": now,
        }},
        upsert=True,
    )
    files.update_one(
        {"key": key, "status": "uploaded"},
        {"$set": {
            "status": "processed",
            "wordCount": word_count,
            "textPreview": text[:PREVIEW_CHARACTERS],
            "processedAt": now,
        }},
    )
    logger.info("Processed %s (%d words)", key, word_count)


def handle_message(body: str) -> None:
    """Process one SQS message body. Raises if the message should be retried."""
    for key, size in parse_event(body):
        mark_uploaded(key, size)
        extract_text(key)
