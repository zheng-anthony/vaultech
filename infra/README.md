# Infrastructure (Terraform)

Manages the AWS side of Vaultech for `dev` and `prod`: S3 bucket (CORS, encryption, upload
events), SQS queue + dead-letter queue, and the API's IAM user and policy.

Not managed here (secrets or other platforms): IAM access keys (create by hand in the
console), MongoDB Atlas, Render, Vercel.

## Layout
- `modules/vaultech/`: the shared definition of one environment.
- `dev/`, `prod/`: one per environment, each with its own local state.

## Running
Terraform runs as the `vaultech-terraform` AWS CLI profile, never the app's keys.

    cd infra/dev            # or infra/prod
    cp terraform.tfvars.example terraform.tfvars   # first time; fill in real values
    terraform init
    terraform plan
    terraform apply

## Rules
- **Never apply a plan that shows a destroy or replace** (`-/+`) unless you meant it.
  Buckets, queues and users also have `prevent_destroy`.
- Change AWS through Terraform. A console edit shows up as drift in the next plan.
- `terraform.tfstate` and `terraform.tfvars` are git-ignored. State holds sensitive data and
  is local only: back it up outside the repo (copies live in `~/vaultech-tf-backup/`).
  Losing it means re-importing.
- `imports.tf` was a one-time import and can be deleted.
