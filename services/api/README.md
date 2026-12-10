# Vaultech API

A FastAPI server for document uploads. Files go straight from the browser to S3 with
presigned URLs. Each upload has a record in MongoDB (`vaultech.files`).

## Run locally

From this directory:

```bash
cp .env.example .env      # then fill in FILES_BUCKET and MONGODB_URI
uv sync
uv run uvicorn main:app --app-dir src --reload --port 3001
```

- `--reload` restarts the server when code changes. There is no build step.
- Interactive API docs: http://127.0.0.1:3001/docs
- The frontend (`apps/web`) proxies `/files/*` to `http://127.0.0.1:3001` by default.
  You can change this with `API_BASE_URL`.

S3 calls use your normal AWS credentials (for example the `default` profile). That
user needs `s3:PutObject`, `s3:GetObject` (used by confirm's size check) and
`s3:ListBucket` on the bucket's `uploads/` prefix. The bucket's CORS rules must allow
`PUT` from the frontend origin.

## Configuration (`.env`, git-ignored)

| Variable | Purpose |
|---|---|
| `FILES_BUCKET` | S3 bucket for uploads |
| `MONGODB_URI` | MongoDB connection string |
| `MONGODB_DB` | Database name (default `vaultech`) |
| `DEV_USER_ID` | Fixed user for local development. Without it every request gets 401. |

## Identity

There is no login yet. `current_user()` in `src/handlers/files.py` returns
`DEV_USER_ID`, and a real auth provider will replace only that function. Clients can
never choose a user ID, and every key and query is scoped to the current user.

## Upload flow

1. `POST /files/presign` with `{ "filename": "report.pdf", "contentType": "application/pdf", "sizeBytes": 2048 }`.
   Only PDF and TXT files from 1 byte to 10 MiB are accepted. The API inserts a
   `pending` record and returns `uploadUrl`, `key`, `expiresIn` (300 s) and
   `requiredHeaders`. The URL is returned only if the record was saved.
2. The browser sends the file in a `PUT` to `uploadUrl`, with the returned headers.
   Content-Length and Content-Type are signed.
3. `POST /files/confirm` with `{ "key": "..." }`. The API checks that the object
   exists and has the declared size, then marks the record `uploaded`. Confirming
   twice is harmless. An unknown key or another user's key gets 404, and an
   unfinished or mismatched upload gets 409.

`GET /files/` lists up to 100 objects under the user's prefix, with
`?continuationToken=` for the next page.

Errors always have the shape `{ "message": "..." }`. Presigned URLs work until they
expire, so treat them as temporary credentials and don't log them.

## Tests

The tests run offline, with S3 and MongoDB mocked:

```bash
uv run python -m unittest discover -s tests -v
```
