# The identity the API and the worker thread run as. Its access key is created by
# hand in the console, because the secret must not end up in Terraform state.
resource "aws_iam_user" "api" {
  name = "${var.name_prefix}-${var.environment}-api"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_iam_policy" "files_rw" {
  name = "${var.name_prefix}-files-rw-${var.environment}"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.files.arn}/uploads/*"
      },
      {
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.files.arn
        Condition = { StringLike = { "s3:prefix" = ["uploads/*"] } }
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = aws_sqs_queue.uploads.arn
      },
    ]
  })
}

resource "aws_iam_user_policy_attachment" "files_rw" {
  user       = aws_iam_user.api.name
  policy_arn = aws_iam_policy.files_rw.arn
}
