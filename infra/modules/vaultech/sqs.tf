data "aws_caller_identity" "current" {}

# Failed messages end up here after too many attempts, so they can be inspected.
resource "aws_sqs_queue" "uploads_dlq" {
  name                      = "${var.name_prefix}-${var.environment}-uploads-dlq"
  message_retention_seconds = 1209600 # 14 days, the maximum
  max_message_size          = 1048576
  sqs_managed_sse_enabled   = true

  lifecycle {
    prevent_destroy = true
  }
}

# S3 sends an "object created" message here for every upload.
resource "aws_sqs_queue" "uploads" {
  name                       = "${var.name_prefix}-${var.environment}-uploads"
  visibility_timeout_seconds = 60
  receive_wait_time_seconds  = 20 # long polling
  max_message_size           = 1048576
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.uploads_dlq.arn
    maxReceiveCount     = 5
  })

  lifecycle {
    prevent_destroy = true
  }
}

# Only this bucket, in this account, may send messages to the queue.
# Resource is the QUEUE; aws:SourceArn is the BUCKET. Swapping them breaks S3's check.
resource "aws_sqs_queue_policy" "uploads" {
  queue_url = aws_sqs_queue.uploads.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowS3ToSendMessages"
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.uploads.arn
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        ArnEquals    = { "aws:SourceArn" = aws_s3_bucket.files.arn }
      }
    }]
  })
}

# Tell S3 to emit an event for each new object under uploads/.
resource "aws_s3_bucket_notification" "uploads" {
  bucket = aws_s3_bucket.files.id

  queue {
    id            = "uploads-created"
    queue_arn     = aws_sqs_queue.uploads.arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "uploads/"
  }

  # S3 checks it can write to the queue when this is created.
  depends_on = [aws_sqs_queue_policy.uploads]
}
