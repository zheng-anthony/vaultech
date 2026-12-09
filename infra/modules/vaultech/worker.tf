# The worker gets its own role: it needs the queue, not the bucket.
resource "aws_iam_role" "worker_exec" {
  name = "${var.name_prefix}-worker-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "worker_logs" {
  role       = aws_iam_role.worker_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "worker_sqs" {
  name = "${var.name_prefix}-worker-sqs-policy"
  role = aws_iam_role.worker_exec.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
      Resource = aws_sqs_queue.uploads.arn
    }]
  })
}

# Same code package as the API, different entry point.
resource "aws_lambda_function" "worker" {
  function_name = "${var.name_prefix}-worker"

  filename         = var.lambda_zip_path
  source_code_hash = filebase64sha256(var.lambda_zip_path)

  role    = aws_iam_role.worker_exec.arn
  handler = "src.worker.handler"
  runtime = "python3.12"

  memory_size = 256
  timeout     = 15

  environment {
    variables = {
      MONGODB_URI = var.mongodb_uri
      PYTHONPATH  = "/var/task/src"
    }
  }
}

# Lambda polls the queue and deletes messages the function handles successfully.
resource "aws_lambda_event_source_mapping" "uploads" {
  event_source_arn = aws_sqs_queue.uploads.arn
  function_name    = aws_lambda_function.worker.arn
  batch_size       = 10

  # Lets the worker report which messages failed, so only those are retried.
  function_response_types = ["ReportBatchItemFailures"]
}
