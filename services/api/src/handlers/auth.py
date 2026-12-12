import hashlib
import hmac
import re
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from config import get_settings
from responses import error_response

router = APIRouter()

SESSION_COOKIE = "vaultech_session"
SESSION_SECONDS = 30 * 24 * 60 * 60
FAILED_LOGIN_DELAY_SECONDS = 1
# The user ID becomes a storage key segment, so it must not contain "/" or other odd characters.
SAFE_SUBJECT = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _sign(password: str, expires: str) -> str:
    return hmac.new(password.encode(), expires.encode(), hashlib.sha256).hexdigest()


def make_token(password: str, now: float | None = None) -> str:
    """A cookie value of the form '<expiry>.<signature>', signed with the password."""
    expires = str(int((now if now is not None else time.time()) + SESSION_SECONDS))
    return f"{expires}.{_sign(password, expires)}"


def valid_token(password: str, token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    expires, signature = token.split(".", 1)
    if not expires.isdigit() or int(expires) < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(signature, _sign(password, expires))


def has_valid_session(request: Request) -> bool:
    password = get_settings().app_password
    if not password:
        return True  # no password configured, so the gate is off
    return valid_token(password, request.cookies.get(SESSION_COOKIE))


def current_user(request: Request) -> str:
    """Return the user ID for this request, or 401 if the shared password is required."""
    if not has_valid_session(request):
        raise HTTPException(status_code=401, detail="Enter the password to continue.")
    user_id = get_settings().default_user_id
    if not SAFE_SUBJECT.fullmatch(user_id):
        raise HTTPException(status_code=503, detail="The default user ID is not configured correctly.")
    return user_id


CurrentUser = Annotated[str, Depends(current_user)]


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    password: str = Field(min_length=1, max_length=256)


def _is_https(request: Request) -> bool:
    # Behind a proxy (Vercel, Render) the original scheme arrives in this header.
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


@router.get("/session")
def session(request: Request):
    if not has_valid_session(request):
        raise HTTPException(status_code=401, detail="Enter the password to continue.")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    password = get_settings().app_password
    if password and not hmac.compare_digest(body.password.encode(), password.encode()):
        time.sleep(FAILED_LOGIN_DELAY_SECONDS)  # slows down password guessing
        return error_response(401, "Incorrect password.")
    response.status_code = 204
    response.headers["Cache-Control"] = "no-store"
    if password:
        response.set_cookie(
            SESSION_COOKIE, make_token(password), max_age=SESSION_SECONDS,
            httponly=True, samesite="lax", secure=_is_https(request), path="/",
        )
    return response


@router.post("/logout")
def logout(response: Response):
    response.status_code = 204
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
