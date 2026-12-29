import hashlib
import hmac
import logging
import re
import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated
from uuid import uuid4

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from config import get_settings
from db import get_users_collection
from responses import error_response, json_response

router = APIRouter()
logger = logging.getLogger(__name__)

SESSION_COOKIE = "vaultech_session"
SESSION_SECONDS = 30 * 24 * 60 * 60
GOOGLE_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
SIGN_IN_FAILED_URL = "/?signin=failed"
# The user ID becomes a storage key segment, so it must not contain "/" or other odd characters.
SAFE_SUBJECT = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(secret: str, user_id: str, now: float | None = None) -> str:
    expires = str(int((now if now is not None else time.time()) + SESSION_SECONDS))
    payload = f"{user_id}.{expires}"
    return f"{payload}.{_sign(secret, payload)}"


def read_token(secret: str, token: str | None, now: float | None = None) -> str | None:
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    user_id, expires, signature = parts
    if not SAFE_SUBJECT.fullmatch(user_id) or not expires.isdigit():
        return None
    if int(expires) < (now if now is not None else time.time()):
        return None
    if not hmac.compare_digest(signature, _sign(secret, f"{user_id}.{expires}")):
        return None
    return user_id


def current_user(request: Request) -> str:
    secret = get_settings().session_secret
    if not secret:
        raise HTTPException(status_code=503, detail="Sign-in is not configured.")
    user_id = read_token(secret, request.cookies.get(SESSION_COOKIE))
    if user_id is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return user_id


CurrentUser = Annotated[str, Depends(current_user)]


def _is_https(request: Request) -> bool:
    # Behind a proxy (Vercel, Render) the original scheme arrives in this header.
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def google_configured() -> bool:
    settings = get_settings()
    return bool(settings.google_client_id and settings.google_client_secret and settings.session_secret)


@lru_cache(maxsize=1)
def google_client():
    settings = get_settings()
    oauth = OAuth()
    oauth.register(
        name="google",
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        server_metadata_url=GOOGLE_METADATA_URL,
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )
    return oauth.google


def save_user(profile: dict) -> str:
    now = datetime.now(timezone.utc)
    user = get_users_collection().find_one_and_update(
        {"googleSub": profile["sub"]},
        {
            "$set": {
                "email": profile.get("email"),
                "name": profile.get("name") or profile.get("email"),
                "picture": profile.get("picture"),
                "lastLoginAt": now,
            },
            "$setOnInsert": {"_id": str(uuid4()), "createdAt": now},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return user["_id"]


@router.get("/google/login")
async def google_login(request: Request):
    if not google_configured():
        return error_response(503, "Google sign-in is not configured.")
    redirect_uri = f"{get_settings().public_base_url.rstrip('/')}/auth/google/callback"
    return await google_client().authorize_redirect(request, redirect_uri)


@router.get("/google/callback")
async def google_callback(request: Request):
    if not google_configured():
        return error_response(503, "Google sign-in is not configured.")
    try:
        token = await google_client().authorize_access_token(request)
    except OAuthError:
        logger.exception("Google sign-in failed")
        return RedirectResponse(SIGN_IN_FAILED_URL, status_code=302)
    request.session.clear()

    profile = token.get("userinfo") or {}
    if not profile.get("sub") or not profile.get("email_verified"):
        return RedirectResponse(SIGN_IN_FAILED_URL, status_code=302)
    try:
        user_id = save_user(profile)
    except PyMongoError:
        logger.exception("Saving the signed-in user failed")
        return RedirectResponse(SIGN_IN_FAILED_URL, status_code=302)

    response = RedirectResponse("/", status_code=302, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        SESSION_COOKIE, make_token(get_settings().session_secret, user_id), max_age=SESSION_SECONDS,
        httponly=True, samesite="lax", secure=_is_https(request), path="/",
    )
    return response


@router.get("/me")
def me(user_id: CurrentUser):
    try:
        user = get_users_collection().find_one({"_id": user_id})
    except PyMongoError:
        logger.exception("Reading the signed-in user failed")
        return error_response(503, "Unable to check sign-in. Please try again.")
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return json_response(200, {"name": user.get("name"), "email": user.get("email"), "picture": user.get("picture")})


@router.post("/logout")
def logout(response: Response):
    response.status_code = 204
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
