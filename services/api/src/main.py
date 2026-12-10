from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from handlers import files

app = FastAPI(title="Vaultech API")
app.include_router(files.router, prefix="/files")


# Keep every error in the {"message": ...} shape the frontend reads.
@app.exception_handler(HTTPException)
def http_error(request: Request, exc: HTTPException):
    return files.error_response(exc.status_code, str(exc.detail))


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, exc: RequestValidationError):
    # Bad request bodies are 400s with a readable message, not FastAPI's default 422.
    return files.error_response(400, files.validation_message(request.url.path))
