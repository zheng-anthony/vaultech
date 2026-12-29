import base64
import logging
import os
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
from db import get_files_collection
from handlers.auth import CurrentUser
from responses import error_response, json_response

router = APIRouter()
logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
UPLOAD_EXPIRY_SECONDS = 300
CONTENT_EXPIRY_SECONDS = 60
PAGE_SIZE = 24
STALE_PENDING_SECONDS = 3600
MAX_TOKEN_LENGTH = 200
LIST_FIELDS = {"key": 1, "filename": 1, "contentType": 1, "status": 1, "sizeBytes": 1, "createdAt": 1, "uploadedAt": 1}
DOCUMENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}

PRESIGN_MESSAGE = "Provide a PDF or TXT filename, matching contentType, and sizeBytes between 1 and 10485760."
STATUS_MESSAGE = "Provide the key of an uploaded document."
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
