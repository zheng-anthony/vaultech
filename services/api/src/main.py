import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from config import get_settings
from handlers import auth, files
from responses import error_response
from worker import start_in_background


@asynccontextmanager
async def lifespan(app: FastAPI):
    # With RUN_WORKER=true, the queue worker runs as a thread in this process, so a
    # single web service does both jobs. Otherwise run `python -m worker` separately.
    stop = threading.Event()
    thread = start_in_background(stop) if get_settings().run_worker else None
    yield
    stop.set()
    if thread:
        # The thread is a daemon, so a long poll still in flight cannot block shutdown.
        thread.join(timeout=2)


app = FastAPI(title="Vaultech API", lifespan=lifespan)
app.include_router(auth.router, prefix="/auth")
app.include_router(files.router, prefix="/files")

if not get_settings().app_password:
    logging.getLogger("uvicorn.error").warning(
        "APP_PASSWORD is not set: the API is open to anyone who can reach it.",
    )


# Keep every error in the {"message": ...} shape the frontend reads.
@app.exception_handler(HTTPException)
def http_error(request: Request, exc: HTTPException):
    return error_response(exc.status_code, str(exc.detail))


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, exc: RequestValidationError):
    # Bad request bodies are 400s with a readable message, not FastAPI's default 422.
    path = request.url.path
    if path.endswith("/login"):
        message = "Enter the password."
    elif path.endswith("/status"):
        message = files.STATUS_MESSAGE
    elif path.endswith("/content"):
        message = files.CONTENT_MESSAGE
    else:
        message = files.PRESIGN_MESSAGE
    return error_response(400, message)
