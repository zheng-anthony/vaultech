data "aws_caller_identity" "current" {}

# Failed messages end up here after too many attempts, so they can be inspected.
resource "aws_sqs_queue" "uploads_dlq" {
  name                      = "${var.name_prefix}-uploads-dlq"
  message_retention_seconds = 1209600 # 14 days, the maximum
  sqs_managed_sse_enabled   = true
}

# S3 sends an "object created" message here for every upload.
resource "aws_sqs_queue" "uploads" {
  name = "${var.name_prefix}-uploads"

  # How long a received message stays hidden while the worker handles it. AWS
  # recommends at least 6x the worker's timeout (15 s) for Lambda consumers.
  visibility_timeout_seconds = 90
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.uploads_dlq.arn
    maxReceiveCount     = 3
  })
}

# Only this bucket, in this account, may send messages to the queue.
resource "aws_sqs_queue_policy" "uploads" {
  queue_url = aws_sqs_queue.uploads.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.uploads.arn
      Condition = {
        ArnLike      = { "aws:SourceArn" = aws_s3_bucket.files.arn }
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })
}

# Tell S3 to emit an event for each new object under uploads/.
resource "aws_s3_bucket_notification" "uploads" {
  bucket = aws_s3_bucket.files.id

  queue {
    queue_arn     = aws_sqs_queue.uploads.arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "uploads/"
  }

  # S3 checks it can write to the queue when this is created.
  depends_on = [aws_sqs_queue_policy.uploads]
}
