# =========================================================================== #
# Lambda: package, logs, IAM role and the function itself
# =========================================================================== #

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

# --------------------------------------------------------------------------- #
# Lambda package
# Run ../build.sh first: it installs pypdf + app.py into ../build/package
# --------------------------------------------------------------------------- #
data "archive_file" "lambda_zip" {
  type        = "zip"
  source_dir  = "${path.module}/../build/package"
  output_path = "${path.module}/../build/lambda.zip"
  excludes    = ["**/__pycache__/**"]
}

# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #
resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.name}"
  retention_in_days = var.log_retention_days
}

# --------------------------------------------------------------------------- #
# IAM (least privilege: Textract AnalyzeDocument + write to its own log group)
# The Textract statement lives in textract.tf and is merged in below.
# --------------------------------------------------------------------------- #
data "aws_iam_policy_document" "assume_lambda" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.name}-lambda"
  assume_role_policy = data.aws_iam_policy_document.assume_lambda.json
}

data "aws_iam_policy_document" "lambda" {
  source_policy_documents = [data.aws_iam_policy_document.textract.json]

  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda.arn}:*"]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "${var.name}-lambda"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# --------------------------------------------------------------------------- #
# Function
# --------------------------------------------------------------------------- #
resource "aws_lambda_function" "extract" {
  function_name    = var.name
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "app.handler"
  filename         = data.archive_file.lambda_zip.output_path
  source_code_hash = data.archive_file.lambda_zip.output_base64sha256
  memory_size      = var.lambda_memory_mb
  timeout          = var.lambda_timeout_s

  environment {
    variables = {
      MAX_BYTES = tostring(var.max_bytes)
      FEATURES  = var.features
      LOG_LEVEL = "INFO"
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy.lambda,
  ]
}
