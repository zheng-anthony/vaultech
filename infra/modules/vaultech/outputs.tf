output "api_url" {
  value = aws_apigatewayv2_stage.default.invoke_url
}

output "files_bucket_name" {
  value = aws_s3_bucket.files.bucket
}

output "uploads_queue_url" {
  value = aws_sqs_queue.uploads.id
}

output "uploads_dlq_url" {
  value = aws_sqs_queue.uploads_dlq.id
}
