import base64
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from bson import ObjectId
from fastapi import APIRouter, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo import DESCENDING
from pymongo.errors import PyMongoError

from config import get_settings
from db import get_file_text_collection, get_files_collection
from handlers.auth import CurrentUser
from responses import error_response, json_response

router = APIRouter()
logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
UPLOAD_EXPIRY_SECONDS = 300
CONTENT_EXPIRY_SECONDS = 60
PAGE_SIZE = 24
SEARCH_LIMIT = 20
CONTENT_CANDIDATE_LIMIT = 60
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
SNIPPET_LENGTH = 160
SNIPPET_LEAD = 40
SEARCHABLE_STATUSES = ["uploaded", "processed"]
STALE_PENDING_SECONDS = 3600
MAX_TOKEN_LENGTH = 200
LIST_FIELDS = {"key": 1, "filename": 1, "contentType": 1, "status": 1, "sizeBytes": 1, "createdAt": 1, "uploadedAt": 1}
DOCUMENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}

PRESIGN_MESSAGE = "Provide a PDF or TXT filename, matching contentType, and sizeBytes between 1 and 10485760."
STATUS_MESSAGE = "Provide the key of an uploaded document."
SEARCH_MESSAGE = "Provide a search of 2 to 100 characters."
CONTENT_MESSAGE = "Provide the key of an uploaded document and a disposition of inline or attachment."


class UploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    filename: str = Field(min_length=1, max_length=255)
    contentType: str
    sizeBytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)

    @model_validator(mode="after")
    def validate_document(self):
        extension = os.path.splitext(self.filename)[1].lower()
        if (
            "/" in self.filename
            or "\\" in self.filename
            or any(ord(char) < 32 for char in self.filename)
            or DOCUMENT_TYPES.get(extension) != self.contentType
        ):
            raise ValueError("Use a PDF or plain-text document with a matching content type.")
        return self


@lru_cache(maxsize=1)
def get_s3_client():
    settings = get_settings()
    return boto3.client(
        "s3",
        # With no endpoint, boto3 talks to AWS S3 using its normal credential lookup.
        endpoint_url=settings.s3_endpoint_url or None,
        aws_access_key_id=settings.api_access_key_id or None,
        aws_secret_access_key=settings.api_secret_access_key or None,
        # AWS S3 signs presigned URLs for one region, so set S3_REGION to the bucket's
        # region. R2 has a single global region called "auto".
        region_name=settings.s3_region or ("auto" if settings.s3_endpoint_url else None),
        config=Config(signature_version="s3v4"),
    )


def files_prefix(user_id: str):
    # Keep listing and signing scoped to the same user. Matches userId in MongoDB.
    return f"uploads/{user_id}/"


def utc_now():
    return datetime.now(timezone.utc)


def as_utc(value: datetime):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def serialize_file(record: dict):
    return {
        "key": record["key"],
        "filename": record.get("filename") or record["key"].rsplit("/", 1)[-1],
        "contentType": record.get("contentType") or "application/octet-stream",
        "status": record.get("status") or "unknown",
        "sizeBytes": record.get("sizeBytes") or 0,
        "lastModified": as_utc(record.get("uploadedAt") or record["createdAt"]).isoformat(),
    }


def encode_cursor(record: dict):
    raw = f"{as_utc(record['createdAt']).isoformat()}|{record['_id']}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(token: str):
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    try:
        raw = base64.b64decode(token.encode("ascii"), altchars=b"-_", validate=True).decode()
        created_text, object_id = raw.split("|")
        created = datetime.fromisoformat(created_text)
    except ValueError:
        return None
    if created.tzinfo is None or not ObjectId.is_valid(object_id):
        return None
    return created, ObjectId(object_id)


def list_filter(user_id: str, cursor):
    stale_before = utc_now() - timedelta(seconds=STALE_PENDING_SECONDS)
    conditions = [
        {"userId": user_id, "createdAt": {"$type": "date"}},
        {"$or": [{"status": {"$ne": "pending"}}, {"createdAt": {"$gte": stale_before}}]},
    ]
    if cursor is not None:
        created, object_id = cursor
        conditions.append({"$or": [
            {"createdAt": {"$lt": created}},
            {"createdAt": created, "_id": {"$lt": object_id}},
        ]})
    return {"$and": conditions}


@router.get("/")
def list_files(user_id: CurrentUser, continuationToken: str | None = Query(default=None)):
    cursor = None
    if continuationToken is not None:
        cursor = decode_cursor(continuationToken)
        if cursor is None:
            return error_response(400, "Invalid continuation token.")

    try:
        rows = list(
            get_files_collection()
            .find(list_filter(user_id, cursor), LIST_FIELDS)
            .sort([("createdAt", DESCENDING), ("_id", DESCENDING)])
            .limit(PAGE_SIZE + 1)
        )
    except PyMongoError:
        logger.exception("Listing documents failed")
        return error_response(503, "Unable to list documents. Please try again.")

    page = rows[:PAGE_SIZE]
    return json_response(200, {
        "files": [serialize_file(record) for record in page],
        "nextToken": encode_cursor(page[-1]) if len(rows) > PAGE_SIZE else None,
    })


def query_words(query: str):
    words = []
    for token in query.split():
        if token.startswith("-"):
            continue
        for word in re.findall(r"\w+", token):
            if len(word) >= 2 and word.lower() not in words:
                words.append(word.lower())
    return words


def merge_segments(segments: list[dict]):
    merged = []
    for segment in segments:
        if segment["text"] == "":
            continue
        if merged and merged[-1]["match"] == segment["match"]:
            merged[-1]["text"] += segment["text"]
        else:
            merged.append(dict(segment))
    return merged


def build_snippet(text: str, query: str):
    flat = " ".join(text.split())
    if not flat:
        return []

    words = sorted(query_words(query), key=len, reverse=True)
    first = None
    pattern = None
    if words:
        pattern = re.compile("|".join(re.escape(word) for word in words), re.IGNORECASE)
        first = pattern.search(flat)

    if first is None:
        start = 0
    else:
        start = max(0, first.start() - SNIPPET_LEAD)
    end = min(len(flat), start + SNIPPET_LENGTH)
    window = flat[start:end]

    segments = []
    if first is None:
        segments.append({"text": window, "match": False})
    else:
        cursor = 0
        for found in pattern.finditer(window):
            segments.append({"text": window[cursor:found.start()], "match": False})
            segments.append({"text": found.group(), "match": True})
            cursor = found.end()
        segments.append({"text": window[cursor:], "match": False})

    if start > 0:
        segments.insert(0, {"text": "…", "match": False})
    if end < len(flat):
        segments.append({"text": "…", "match": False})
    return merge_segments(segments)


def has_control_character(value: str):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def find_content_keys(user_id: str, query: str):
    candidates = (
        get_file_text_collection()
        .find(
            {"userId": user_id, "$text": {"$search": query}},
            {"key": 1, "score": {"$meta": "textScore"}},
        )
        .sort([("score", {"$meta": "textScore"})])
        .limit(CONTENT_CANDIDATE_LIMIT)
    )
    return [candidate["key"] for candidate in candidates]


def find_searchable_records(user_id: str, keys: list[str]):
    if not keys:
        return {}
    return {
        record["key"]: record
        for record in get_files_collection().find({
            "userId": user_id,
            "key": {"$in": keys},
            "status": {"$in": SEARCHABLE_STATUSES},
            "createdAt": {"$type": "date"},
        }, LIST_FIELDS)
    }


def find_texts(user_id: str, keys: list[str]):
    if not keys:
        return {}
    return {
        row["key"]: row.get("text") or ""
        for row in get_file_text_collection().find(
            {"userId": user_id, "key": {"$in": keys}},
            {"key": 1, "text": 1},
        )
    }


def find_filename_records(user_id: str, query: str):
    return list(
        get_files_collection()
        .find({
            "userId": user_id,
            "status": {"$in": SEARCHABLE_STATUSES},
            "createdAt": {"$type": "date"},
            "filename": {"$regex": re.escape(query), "$options": "i"},
        }, LIST_FIELDS)
        .sort([("createdAt", DESCENDING), ("_id", DESCENDING)])
        .limit(SEARCH_LIMIT)
    )


@router.get("/search")
def search_files(user_id: CurrentUser, q: str = Query(default="")):
    query = q.strip()
    if not MIN_QUERY_LENGTH <= len(query) <= MAX_QUERY_LENGTH or has_control_character(query):
        return error_response(400, SEARCH_MESSAGE)

    try:
        content_records = []
        texts = {}
        if query_words(query):
            candidate_keys = find_content_keys(user_id, query)
            records = find_searchable_records(user_id, candidate_keys)
            content_records = [records[key] for key in candidate_keys if key in records][:SEARCH_LIMIT]
            texts = find_texts(user_id, [record["key"] for record in content_records])
        name_records = find_filename_records(user_id, query)
    except PyMongoError:
        logger.exception("Searching documents failed")
        return error_response(503, "Unable to search documents. Please try again.")

    folded_query = query.casefold()
    results = []
    content_keys = set()
    for record in content_records:
        content_keys.add(record["key"])
        file = serialize_file(record)
        matches_filename = folded_query in file["filename"].casefold()
        results.append({
            **file,
            "snippet": build_snippet(texts.get(record["key"], ""), query) or None,
            "matchedIn": ["content", "filename"] if matches_filename else ["content"],
        })
    for record in name_records:
        if record["key"] not in content_keys:
            results.append({**serialize_file(record), "snippet": None, "matchedIn": ["filename"]})

    return json_response(200, {"results": results[:SEARCH_LIMIT]})


@router.get("/content")
def open_content(
    user_id: CurrentUser,
    key: str = Query(min_length=1, max_length=1024),
    disposition: Literal["inline", "attachment"] = Query(),
):
    bucket = get_settings().files_bucket
    if not bucket:
        return error_response(503, "Upload storage is not configured.")

    try:
        record = get_files_collection().find_one({"key": key, "userId": user_id})
    except PyMongoError:
        logger.exception("Reading the document record failed")
        return error_response(503, "Unable to open the document. Please try again.")
    if record is None or record.get("status") not in ("uploaded", "processed"):
        return error_response(404, "No uploaded document found for that key.")

    filename = record.get("filename") or key.rsplit("/", 1)[-1]
    content_type = record.get("contentType") or "application/octet-stream"
    if content_type == "text/plain":
        content_type = "text/plain; charset=utf-8"

    try:
        url = get_s3_client().generate_presigned_url(
            "get_object",
            Params={
                "Bucket": bucket,
                "Key": key,
                "ResponseContentType": content_type,
                "ResponseContentDisposition": f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}",
            },
            ExpiresIn=CONTENT_EXPIRY_SECONDS,
            HttpMethod="GET",
        )
    except (BotoCoreError, ClientError):
        logger.exception("Signing the download URL failed")
        return error_response(503, "Unable to open the document. Please try again.")

    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})


@router.post("/presign")
def presign_upload(request: UploadRequest, user_id: CurrentUser):
    bucket = get_settings().files_bucket
    if not bucket:
        return error_response(503, "Upload storage is not configured.")

    key = f"{files_prefix(user_id)}{uuid4()}"
    try:
        url = get_s3_client().generate_presigned_url(
            "put_object",
            Params={
                "Bucket": bucket,
                "Key": key,
                "ContentType": request.contentType,
                # Bind the exact declared size. Browsers set this header from the File body.
                "ContentLength": request.sizeBytes,
            },
            ExpiresIn=UPLOAD_EXPIRY_SECONDS,
            HttpMethod="PUT",
        )
    except (BotoCoreError, ClientError):
        logger.exception("Signing the upload URL failed (check the AWS credentials and region)")
        return error_response(503, "Unable to prepare an upload. Please try again.")

    # Record the upload as pending only after signing succeeded, and return the URL
    # only if this insert succeeds, so a usable URL never exists without a record.
    try:
        get_files_collection().insert_one({
            "userId": user_id,
            "filename": request.filename,
            "key": key,
            "contentType": request.contentType,
            "sizeBytes": request.sizeBytes,
            "status": "pending",
            "createdAt": datetime.now(timezone.utc),
        })
    except PyMongoError:
        logger.exception("Saving the upload record failed (check MONGODB_URI and the Atlas IP allowlist)")
        return error_response(503, "Unable to prepare an upload. Please try again.")

    return json_response(200, {
        "uploadUrl": url,
        "key": key,
        "expiresIn": UPLOAD_EXPIRY_SECONDS,
        "requiredHeaders": {"Content-Type": request.contentType},
    })


@router.get("/status")
def upload_status(user_id: CurrentUser, key: str = Query(min_length=1, max_length=1024)):
    """Report where an upload is. The queue worker moves it from pending to uploaded, then to processed or failed."""
    try:
        # Filtering on userId means one user can never read another user's status.
        record = get_files_collection().find_one({"key": key, "userId": user_id})
    except PyMongoError:
        logger.exception("Reading the upload status failed")
        return error_response(503, "Unable to check the upload. Please try again.")
    if record is None:
        return error_response(404, "No upload found for that key.")

    body = {"key": key, "status": record.get("status")}
    if record.get("failedReason"):
        body["failedReason"] = record["failedReason"]
    if record.get("wordCount") is not None:
        body["wordCount"] = record["wordCount"]
    return json_response(200, body)
