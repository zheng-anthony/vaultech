import logging
import os
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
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
MAX_OFFSET_DIGITS = 7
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


def serialize_file(item: dict, record: dict):
    return {
        "key": item["Key"],
        "filename": record.get("filename") or item["Key"].rsplit("/", 1)[-1],
        "contentType": record.get("contentType") or "application/octet-stream",
        "status": record.get("status") or "unknown",
        "sizeBytes": item["Size"],
        "lastModified": item["LastModified"].isoformat(),
    }


def list_user_objects(bucket: str, user_id: str):
    objects = []
    params = {"Bucket": bucket, "Prefix": files_prefix(user_id)}
    while True:
        result = get_s3_client().list_objects_v2(**params)
        objects.extend(result.get("Contents", []))
        next_token = result.get("NextContinuationToken")
        if not next_token:
            return objects
        params["ContinuationToken"] = next_token


def parse_offset(token: str | None):
    if token is None:
        return 0
    if not (token.isascii() and token.isdigit()) or len(token) > MAX_OFFSET_DIGITS:
        return None
    return int(token)


@router.get("/")
def list_files(user_id: CurrentUser, continuationToken: str | None = Query(default=None)):
    bucket = get_settings().files_bucket
    if not bucket:
        return error_response(503, "Upload storage is not configured.")

    offset = parse_offset(continuationToken)
    if offset is None:
        return error_response(400, "Invalid continuation token.")

    try:
        objects = list_user_objects(bucket, user_id)
    except (ClientError, BotoCoreError):
        logger.exception("Listing documents failed")
        return error_response(503, "Unable to list documents. Please try again.")

    objects.sort(key=lambda item: item["LastModified"], reverse=True)
    items = objects[offset:offset + PAGE_SIZE]
    next_offset = offset + PAGE_SIZE
    records = {}
    if items:
        try:
            found = get_files_collection().find(
                {"userId": user_id, "key": {"$in": [item["Key"] for item in items]}},
                {"key": 1, "filename": 1, "contentType": 1, "status": 1},
            )
            records = {record["key"]: record for record in found}
        except PyMongoError:
            logger.exception("Reading document names failed")
            return error_response(503, "Unable to list documents. Please try again.")

    return json_response(200, {
        "files": [serialize_file(item, records.get(item["Key"], {})) for item in items],
        "nextToken": str(next_offset) if next_offset < len(objects) else None,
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
