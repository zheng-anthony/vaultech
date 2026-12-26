import logging
import os
from datetime import datetime, timezone
from functools import lru_cache
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Query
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
DOCUMENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}

PRESIGN_MESSAGE = "Provide a PDF or TXT filename, matching contentType, and sizeBytes between 1 and 10485760."
STATUS_MESSAGE = "Provide the key of an uploaded document."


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


@router.get("/")
def list_files(user_id: CurrentUser, continuationToken: str | None = Query(default=None)):
    bucket = get_settings().files_bucket
    if not bucket:
        return error_response(503, "Upload storage is not configured.")

    token = continuationToken
    if token is not None and (not token or len(token) > 4096):
        return error_response(400, "Invalid continuation token.")

    params = {"Bucket": bucket, "Prefix": files_prefix(user_id), "MaxKeys": 100}
    if token is not None:
        params["ContinuationToken"] = token

    try:
        result = get_s3_client().list_objects_v2(**params)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in {"InvalidArgument", "InvalidToken"}:
            return error_response(400, "Invalid continuation token.")
        logger.exception("Listing documents failed")
        return error_response(503, "Unable to list documents. Please try again.")
    except BotoCoreError:
        logger.exception("Listing documents failed")
        return error_response(503, "Unable to list documents. Please try again.")

    return json_response(200, {
        "files": [
            {
                "key": item["Key"],
                "sizeBytes": item["Size"],
                "lastModified": item["LastModified"].isoformat(),
            }
            for item in result.get("Contents", [])
        ],
        "nextToken": result.get("NextContinuationToken"),
    })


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
    """Report where an upload is. The queue worker moves it from pending to uploaded."""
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
    return json_response(200, body)
