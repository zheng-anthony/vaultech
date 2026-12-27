# Infra (Terraform)

Read `README.md` first. The owner finds infra overwhelming: go slowly, explain each
resource before changing it, and do not introduce new tools (SAM, CDK, Pulumi, etc.).

## Rules

- You may run `terraform fmt`, `validate` and `plan`. **Never run `apply` or `destroy`**;
  show the plan, explain it in plain words, and let the owner apply.
- Flag any plan line with a destroy or replace (`-/+`). Buckets, queues and users also have
  `prevent_destroy`; do not remove it to get past an error.
- Change shared definitions in `modules/vaultech/`; `dev/` and `prod/` only hold
  environment-specific values. Keep dev and prod separate.
- Never read or print `terraform.tfvars` or `*.tfstate` (secrets, sensitive state). Use
  `terraform.tfvars.example` for the shape. Do not commit them.
- Prefer least-privilege IAM: the API policy deliberately omits `s3:DeleteObject`.
- Terraform runs as the `vaultech-terraform` AWS CLI profile, never the app's keys.
