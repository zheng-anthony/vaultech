# API (services/api)

FastAPI service. Setup, env vars and storage details are in `README.md`; do not duplicate
them here.

## Shape

- `src/main.py`: app, lifespan (optionally runs the queue worker as a thread when
  `RUN_WORKER=true`), routers mounted at `/auth` and `/files`.
- `src/handlers/`: route handlers (`auth.py`, `files.py`).
- `src/config.py`: pydantic-settings; `src/db.py`: MongoDB; `src/responses.py`: error shape.
- `src/worker.py` + `src/processing.py`: read upload events from SQS, mark files `uploaded`, then extract text from
  TXT/PDF files into the `file_text` collection and mark them `processed` (or `failed`).
- Upload flow: presign (insert `pending` record, return signed PUT URL) -> browser PUTs to
  storage -> queue event or `POST /files/confirm` -> record becomes `uploaded`.

## Conventions

- Users sign in with Google. `current_user()` in `handlers/auth.py` reads the signed session
  cookie and returns the user's UUID; take `userId` only from it, never from the request.
- Worker updates must stay idempotent (the queue can redeliver).
- Return errors through `responses.error_response`; log the exception before a 503.
- Settings are read at startup: restart uvicorn after `.env` changes.

## Testing

From `services/api`: `uv run python -m unittest discover -s tests`. Tests use `unittest`
with `fastapi.testclient` and mocks; no real AWS or MongoDB is touched. Add a test next
to the behavior you change, and mock `boto3` and `pymongo` the way existing tests do.
