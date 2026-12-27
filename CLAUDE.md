# Vaultech

Document-upload app. Browser uploads files straight to object storage with presigned URLs;
the API keeps one record per file in MongoDB and a queue worker marks uploads as processed.
This is a **learning project**: the owner wants to understand what is written.

## Layout

| Path | What | Details |
|---|---|---|
| `apps/web/` | Next.js (App Router), React, Tailwind 4, pnpm | `apps/web/AGENTS.md` |
| `services/api/` | FastAPI, MongoDB (pymongo), boto3, uv | `services/api/README.md` |
| `infra/` | Terraform for AWS (S3, SQS, IAM), `dev/` and `prod/` | `infra/README.md` |
| `.claude/` | Shared agent config: skills, subagents, settings | below |

Not in Terraform: MongoDB Atlas, Render, Vercel, IAM access keys. Each nested directory has
its own `CLAUDE.md`; it loads when you work there.

## How we work

- **Explain before implementing.** Describe the concept and the decision first, wait for
  agreement on non-trivial choices, then write the code and follow it with a short
  walkthrough of what it does and why.
- **One concept at a time.** Infra and deploy work has overwhelmed the owner before. Do not
  add new infra tools, services or deploy steps without asking.
- Prefer simple, readable code and existing dependencies over new libraries.
- Keep changes scoped to the request; no drive-by refactors.

## Commands

```bash
# API (from services/api)
uv sync
uv run uvicorn main:app --app-dir src --reload --port 3001
uv run python -m unittest discover -s tests

# Web (from apps/web)
pnpm dev          # port 3000; proxies /files/* to the API
pnpm lint
pnpm build
```

## Safety

- Never read or print real secrets: `.env`, `terraform.tfvars`, `*.tfstate`. Use the
  `.example` files for the shape of the config.
- Never run `terraform apply` or `destroy`, or `git push`, without explicit approval.
  (`.claude/settings.json` also asks or denies these; do not rely on that alone.)
- Settings load once at startup: restart uvicorn after `.env` edits.

## Agents and skills (`.claude/`)

Claude Code reads these from `.claude/` only (not `.agents/`).

- `agents/researcher.md`: read-only investigation and web research; returns a report.
- `agents/developer.md`: implements one scoped change and reports what it touched.
- `agents/tester.md`: runs tests, lint and build; reports failures and never edits code.
- `skills/frontend-design/`: design direction for new or reshaped UI.

Typical flow: researcher (if the problem is unclear) -> developer -> tester. Keep each
delegation narrow and give the agent the file paths and the acceptance check up front.
