import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo.errors import PyMongoError

from config import get_settings
from db import get_files_collection

router = APIRouter()

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
UPLOAD_EXPIRY_SECONDS = 300
DOCUMENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}
# The user ID becomes a storage key segment, so it must not contain "/" or other odd characters.
SAFE_SUBJECT = re.compile(r"[A-Za-z0-9_-]{1,128}")

PRESIGN_MESSAGE = "Provide a PDF or TXT filename, matching contentType, and sizeBytes between 1 and 10485760."
CONFIRM_MESSAGE = "Provide the key of an uploaded document."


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


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(min_length=1, max_length=1024)


@lru_cache(maxsize=1)
def get_s3_client():
    return boto3.client("s3", config=Config(signature_version="s3v4"))


def json_response(status: int, body: dict):
    return JSONResponse(status_code=status, content=body, headers={"Cache-Control": "no-store"})


def error_response(status: int, message: str):
    return json_response(status, {"message": message})


def validation_message(path: str):
    return CONFIRM_MESSAGE if path.endswith("/confirm") else PRESIGN_MESSAGE


def current_user() -> str:
    """Return the caller's user ID. Replace this with real auth later."""
    user_id = get_settings().dev_user_id
    if user_id and SAFE_SUBJECT.fullmatch(user_id):
        return user_id
    raise HTTPException(status_code=401, detail="Sign in to continue.")


CurrentUser = Annotated[str, Depends(current_user)]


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
        return error_response(503, "Unable to list documents. Please try again.")
    except BotoCoreError:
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
        return error_response(503, "Unable to prepare an upload. Please try again.")

    return json_response(200, {
        "uploadUrl": url,
        "key": key,
        "expiresIn": UPLOAD_EXPIRY_SECONDS,
        "requiredHeaders": {"Content-Type": request.contentType},
    })


@router.post("/confirm")
def confirm_upload(request: ConfirmRequest, user_id: CurrentUser):
    """Mark a pending record uploaded once its file is really in storage."""
    bucket = get_settings().files_bucket
    if not bucket:
        return error_response(503, "Upload storage is not configured.")

    try:
        files = get_files_collection()
        # Filtering on userId means one user can never confirm another user's file.
        record = files.find_one({"key": request.key, "userId": user_id})
    except PyMongoError:
        return error_response(503, "Unable to confirm the upload. Please try again.")
    if record is None:
        return error_response(404, "No upload found for that key.")
    if record.get("status") == "uploaded":
        # Confirming twice is harmless.
        return json_response(200, {"key": request.key, "status": "uploaded"})

    # Don't trust the client's word: check the object exists and has the declared size.
    try:
        stored = get_s3_client().head_object(Bucket=bucket, Key=request.key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            return error_response(409, "The document has not finished uploading.")
        return error_response(503, "Unable to confirm the upload. Please try again.")
    except BotoCoreError:
        return error_response(503, "Unable to confirm the upload. Please try again.")
    if stored.get("ContentLength") != record.get("sizeBytes"):
        return error_response(409, "The uploaded document does not match its declared size.")

    try:
        # Only a pending record changes, so a repeated or concurrent confirm is a no-op.
        files.update_one(
            {"key": request.key, "userId": user_id, "status": "pending"},
            {"$set": {"status": "uploaded", "uploadedAt": datetime.now(timezone.utc)}},
        )
    except PyMongoError:
        return error_response(503, "Unable to confirm the upload. Please try again.")

    return json_response(200, {"key": request.key, "status": "uploaded"})
