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

## Storage setup (AWS S3, done by hand in the console)

There is no infrastructure-as-code, so this checklist is the record of what exists.

1. **Budget.** In AWS Budgets, create a monthly cost budget (about $5) with an email alert
   before creating anything else.
2. **Bucket.** Create a bucket in one region (the same value goes in `S3_REGION`).
   Leave ACLs disabled and **Block all public access on**. Default encryption (SSE-S3)
   is already on.
3. **CORS.** On the bucket, Permissions > Cross-origin resource sharing, so the browser
   can `PUT` straight to S3. Replace the origins with your own:

   ```json
   [
     {
       "AllowedOrigins": ["http://localhost:3000", "https://your-web-origin.example"],
       "AllowedMethods": ["PUT", "GET", "HEAD"],
       "AllowedHeaders": ["*"],
       "ExposeHeaders": ["ETag"],
       "MaxAgeSeconds": 300
     }
   ]
   ```

4. **IAM user.** Create a dedicated user with no console access and this inline policy
   (replace `BUCKET`). It can only touch the `uploads/` prefix:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["s3:PutObject", "s3:GetObject"],
         "Resource": "arn:aws:s3:::BUCKET/uploads/*"
       },
       {
         "Effect": "Allow",
         "Action": "s3:ListBucket",
         "Resource": "arn:aws:s3:::BUCKET",
         "Condition": { "StringLike": { "s3:prefix": ["uploads/*"] } }
       }
     ]
   }
   ```

   Create an access key for the user and put it in `.env`. Presigned URLs are signed
   with this user's permissions, and `GetObject` is also what `head_object` needs.

Any S3-compatible service also works (for example Cloudflare R2 or MinIO): set
`S3_ENDPOINT_URL` and the matching keys.

## Configuration (`.env`, git-ignored)

| Variable | Purpose |
|---|---|
| `FILES_BUCKET` | Name of the storage bucket |
| `S3_REGION` | Region of the bucket, such as `us-east-1`. Needed for AWS S3 because presigned URLs are signed for one region. |
| `S3_ENDPOINT_URL` | Only for S3-compatible services, such as `https://<account-id>.r2.cloudflarestorage.com`. Leave unset for AWS S3. |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | The IAM user's access key. Leave unset to use AWS's normal credential lookup. |
| `MONGODB_URI` | MongoDB connection string |
| `MONGODB_DB` | Database name (default `vaultech`) |
| `APP_PASSWORD` | Shared password for the whole app. Unset means no password screen. |
| `DEFAULT_USER_ID` | The single user everyone acts as (default `owner`). Old name: `DEV_USER_ID`. |

## Access

There are no user accounts. Everyone acts as one user, `DEFAULT_USER_ID`, so every
key and query is scoped to that user.

If `APP_PASSWORD` is set, `POST /auth/login` with `{ "password": "..." }` sets a
signed, expiring, HTTP-only cookie, and every `/files` route requires it (401
otherwise). `GET /auth/session` reports whether the cookie is valid, and
`POST /auth/logout` clears it. Set `APP_PASSWORD` to a long random value wherever the
API is reachable from the internet. Leave it unset locally and the gate is off.
Changing the password signs everyone out. Real accounts would replace `current_user()`
in `src/handlers/auth.py`.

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
