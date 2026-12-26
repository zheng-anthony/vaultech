# Each block says: "the real resource with this ID is the one in my code".
# They only record state; they never change AWS. Once applied they can be deleted.

locals {
  bucket    = module.vaultech.files_bucket
  queue_url = "https://sqs.us-east-1.amazonaws.com/${var.aws_account_id}/vaultech-prod-uploads"
  dlq_url   = "https://sqs.us-east-1.amazonaws.com/${var.aws_account_id}/vaultech-prod-uploads-dlq"
  policy    = "arn:aws:iam::${var.aws_account_id}:policy/vaultech-files-rw-prod"
}

import {
  to = module.vaultech.aws_s3_bucket.files
  id = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
}
import {
  to = module.vaultech.aws_s3_bucket_ownership_controls.files
  id = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
}
import {
  to = module.vaultech.aws_s3_bucket_public_access_block.files
  id = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
}
import {
  to = module.vaultech.aws_s3_bucket_server_side_encryption_configuration.files
  id = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
}
import {
  to = module.vaultech.aws_s3_bucket_cors_configuration.files
  id = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
}
import {
  to = module.vaultech.aws_s3_bucket_notification.uploads
  id = "vaultech-prod-files-${var.aws_account_id}-us-east-1-an"
}
import {
  to = module.vaultech.aws_sqs_queue.uploads_dlq
  id = local.dlq_url
}
import {
  to = module.vaultech.aws_sqs_queue.uploads
  id = local.queue_url
}
import {
  to = module.vaultech.aws_sqs_queue_policy.uploads
  id = local.queue_url
}
import {
  to = module.vaultech.aws_iam_user.api
  id = "vaultech-prod-api"
}
import {
  to = module.vaultech.aws_iam_policy.files_rw
  id = local.policy
}
import {
  to = module.vaultech.aws_iam_user_policy_attachment.files_rw
  id = "vaultech-prod-api/${local.policy}"
}
