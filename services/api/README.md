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

Uploads are marked `uploaded` by a queue worker, which then extracts the text and marks
them `processed`. Either:

- set `RUN_WORKER=true` in `.env`, and the API starts the worker as a background thread
  (one command, and the setup used on the free Render web service), or
- leave it false and run the worker as its own process in a second terminal:

  ```bash
  cd src
  uv run python -m worker
  ```

Without a worker, uploads stay `pending` and the web app shows "Processing…" until it
gives up. Don't run both against the same queue. It is safe, since updates are
idempotent, but redundant. If a web service sleeps (free hosting), queued messages wait
in SQS and are processed when it wakes.

- `--reload` restarts the server when code changes. There is no build step.
- Interactive API docs: http://127.0.0.1:3001/docs
- The frontend (`apps/web`) proxies `/files/*` to `http://127.0.0.1:3001` by default.
  You can change this with `API_BASE_URL`.

## Storage setup (AWS S3, managed by Terraform)

> The bucket, queues and IAM user below are defined in [`infra/`](../../infra/README.md). Change them there, not in the console. The steps below describe what Terraform creates and are kept as reference (the access key is still created by hand).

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

## Queue setup (AWS SQS, managed by Terraform)

> Defined in [`infra/`](../../infra/README.md). The steps below are reference for what it creates.

S3 sends an event to a queue for every new object under `uploads/`, and the worker reads
the queue. Create these in the same region as the bucket, one set per environment
(`vaultech-dev-...`, `vaultech-prod-...`), in this order:

1. **Dead-letter queue** `vaultech-<env>-uploads-dlq`: Standard, message retention 14 days.
2. **Queue** `vaultech-<env>-uploads`: Standard, visibility timeout 60 seconds, receive
   message wait time 20 seconds (long polling), dead-letter queue enabled with the DLQ's
   ARN and maximum receives 5.
3. **Queue access policy** (queue > Access policy > Edit), so only your bucket can send:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "AllowS3ToSendMessages",
         "Effect": "Allow",
         "Principal": { "Service": "s3.amazonaws.com" },
         "Action": "sqs:SendMessage",
         "Resource": "QUEUE_ARN",
         "Condition": {
           "ArnEquals": { "aws:SourceArn": "arn:aws:s3:::BUCKET" },
           "StringEquals": { "aws:SourceAccount": "ACCOUNT_ID" }
         }
       }
     ]
   }
   ```

4. **Bucket event notification** (bucket > Properties > Event notifications > Create):
   prefix `uploads/`, event type "All object create events", destination the queue. S3
   rejects this step if the access policy from step 3 is missing. Events are not sent for
   files uploaded before the notification existed.
5. **IAM**: add this statement to the environment's IAM policy so the worker can read the
   queue:

   ```json
   {
     "Effect": "Allow",
     "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"],
     "Resource": "QUEUE_ARN"
   }
   ```

Never write anything under `uploads/` from the worker. It would trigger new events.

## Why the worker can run inside the API

The usual design is a separate worker service. On Render that costs money (background
workers have no free tier), so with `RUN_WORKER=true` the API runs the same worker as a
background thread and one free web service does both jobs. This is a deliberate
compromise, not the ideal layout:

- It shares the API's process: a deploy or crash stops both, and the thread only runs
  while the service is awake. Free Render services sleep after about 15 minutes without
  incoming requests.
- That is fine for uploads made through the app, because presigning wakes the API and the
  browser keeps polling until the upload is processed. Messages that arrive while the
  service sleeps wait safely in SQS, and so do retries.
- The worker loop catches and logs every error and keeps going, so a failure doesn't end
  the thread quietly.
- The handler code is the same either way. To move to a separate worker or to a Lambda
  trigger later, set `RUN_WORKER=false` and run `python -m worker` (or call
  `processing.handle_message` from the new consumer). Nothing else changes.

## Configuration (`.env`, git-ignored)

| Variable | Purpose |
|---|---|
| `FILES_BUCKET` | Name of the storage bucket |
| `S3_REGION` | Region of the bucket, such as `us-east-1`. Needed for AWS S3 because presigned URLs are signed for one region. |
| `S3_ENDPOINT_URL` | Only for S3-compatible services, such as `https://<account-id>.r2.cloudflarestorage.com`. Leave unset for AWS S3. |
| `API_ACCESS_KEY_ID`, `API_SECRET_ACCESS_KEY` | The IAM user's access key. Leave unset to use AWS's normal credential lookup. |
| `SQS_QUEUE_URL` | URL of the queue S3 sends upload events to. Only the worker needs it. |
| `RUN_WORKER` | `true` runs the queue worker as a thread inside the API (default `false`) |
| `SQS_WAIT_SECONDS` | Long-poll wait per receive call (default 20) |
| `MONGODB_URI` | MongoDB connection string |
| `MONGODB_DB` | Database name (default `vaultech`) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | The Google OAuth client used for sign-in |
| `SESSION_SECRET` | Long random value that signs the session cookie. Changing it signs everyone out. |
| `PUBLIC_BASE_URL` | Origin of the web app (default `http://localhost:3000`). Google sends users back here. |

## Access

Users sign in with Google. `GET /auth/google/login` sends the browser to Google, and
Google returns it to `GET /auth/google/callback` with a one-time code. The API swaps the
code for a signed ID token (using the client secret), saves the user in the `users`
collection keyed on Google's `sub`, and sets a signed, expiring, HTTP-only cookie that
holds the user's random UUID. That UUID is the `userId` on every record and in every
storage key, and every `/files` route requires the cookie (401 otherwise).

`GET /auth/me` returns the signed-in user's name, email and picture, and
`POST /auth/logout` clears the cookie. The redirect URI registered in Google Cloud must be
`PUBLIC_BASE_URL/auth/google/callback`: the web app proxies `/auth/*` to the API, so the
cookie stays on the web origin.

Files saved before accounts existed belong to the user `owner`. After signing in once, run
`uv run python scripts/claim_owner_files.py you@gmail.com --dry-run` to count them, then
without `--dry-run` to move them to your account.

## Upload flow

1. `POST /files/presign` with `{ "filename": "report.pdf", "contentType": "application/pdf", "sizeBytes": 2048 }`.
   Only PDF and TXT files from 1 byte to 10 MiB are accepted. The API inserts a
   `pending` record and returns `uploadUrl`, `key`, `expiresIn` (300 s) and
   `requiredHeaders`. The URL is returned only if the record was saved.
2. The browser sends the file in a `PUT` to `uploadUrl`, with the returned headers.
   Content-Length and Content-Type are signed.
3. S3 sends an event to the queue, and the worker (`src/worker.py`) marks the record
   `uploaded`. If the object's size differs from the declared size, the record becomes
   `failed` with a `failedReason`. The worker then downloads the file and extracts its text
   (TXT as UTF-8, PDF with `pypdf`, up to 200 pages and 1,000,000 characters). The text goes
   into the `file_text` collection and the record becomes `processed` with `wordCount` and
   `textPreview`. Encrypted, damaged or too-long PDFs become `failed` with a readable
   `failedReason`. Events can arrive twice, so every change is a
   conditional update, and a repeat does nothing. A message that keeps failing moves to
   the dead-letter queue after 5 tries.
4. `GET /files/status?key=...` returns `{ "key", "status", "failedReason"?, "wordCount"? }` for the
   caller's own upload (404 for any other key). The web app polls it until the status is
   `uploaded` or `failed`.

`GET /files/` lists the user's files from MongoDB, newest first (by `createdAt`), 24 per
page, with `?continuationToken=` for the next page (an opaque cursor, so uploads between
pages never repeat or skip a file). Uploads still `pending` after an hour are hidden, and
records without a `createdAt` are skipped. Each item has `key`, `filename`, `contentType`,
`status`, `sizeBytes` and `lastModified` (when the upload finished, else when it started).
Files in storage without a database record are not listed.

`GET /files/search?q=...` searches the caller's `uploaded` and `processed` files by extracted
text (MongoDB `$text`, whole words with stemming) and by filename (case-insensitive substring).
`q` is trimmed and must be 2 to 100 characters, else 400. It returns at most 20 results,
`{ "results": [{ ...file fields, "snippet", "matchedIn" }] }`: content matches first by
relevance, then filename-only matches. `snippet` is a list of `{ "text", "match" }` segments
(about 160 characters around the first match) or `null` for filename-only matches, and
`matchedIn` is `["content"]`, `["filename"]` or both.

`GET /files/content?key=...&disposition=inline|attachment` redirects (302) to a signed
S3 URL that works for 60 seconds. `inline` shows the file in the browser and
`attachment` downloads it under its original name. It returns 404 unless the caller owns
the key and the upload is `uploaded`. A file in storage with no database record is listed with
status `unknown` and can't be opened or downloaded.

Errors always have the shape `{ "message": "..." }`. Presigned URLs work until they
expire, so treat them as temporary credentials and don't log them.

## Deploy with Docker (Docker Hub and Render)

`Dockerfile` packages the API and its locked dependencies. The image runs one process,
uvicorn. With `RUN_WORKER=true` the worker runs as a thread inside it, so one container
does both jobs. `.dockerignore` keeps `.env` out of the image: settings come from
environment variables set in Render.

Build and run it locally (the container listens on `PORT`, default 10000):

```bash
docker build -t vaultech-api .
docker run --rm -p 3001:10000 --env-file .env vaultech-api
```

On every push to `main` that changes `services/api/`, `.github/workflows/deploy-api.yml`
builds the image, pushes it to the public Docker Hub repository
`antonez/vaultech-api-server` (tagged with the commit SHA and `latest`), then calls the
Render deploy hook. Render pulls the image from Docker Hub and restarts the service.

Setup that lives outside the repo:

- Docker Hub: create the public repository `antonez/vaultech-api-server`, and an access
  token with Read & Write permission (Account settings > Personal access tokens).
- GitHub repository secrets: `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` (that token), and
  `RENDER_DEPLOY_HOOK_URL` (the service's deploy hook URL from Render, Settings >
  Deploy Hook).
- Render service type "Existing image" pointing at `antonez/vaultech-api-server:latest`,
  with the same environment variables as in `.env` (including `RUN_WORKER=true`). The
  image is public, so Render needs no registry credential. The image name in Render must
  match the workflow exactly, or the deploy hook returns 400.

The image is public, so it must never contain secrets. Settings come only from Render's
environment variables.

## Tests

The tests run offline, with S3 and MongoDB mocked:

```bash
uv run python -m unittest discover -s tests -v
```
