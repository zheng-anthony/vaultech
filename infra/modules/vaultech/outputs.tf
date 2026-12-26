output "files_bucket" {
  value = aws_s3_bucket.files.id
}

# The value for SQS_QUEUE_URL in the API's environment.
output "uploads_queue_url" {
  value = aws_sqs_queue.uploads.id
}

output "api_user" {
  value = aws_iam_user.api.name
}
