# =========================================================================== #
# Textract
#
# Amazon Textract is a fully managed API: there is nothing to create, so this
# file holds only the permission the Lambda needs to call it. The statement is
# merged into the Lambda's inline policy in lambda.tf (source_policy_documents),
# so the deployed IAM policy is identical to the single-file version.
# =========================================================================== #

data "aws_iam_policy_document" "textract" {
  statement {
    sid       = "Textract"
    actions   = ["textract:AnalyzeDocument"]
    resources = ["*"] # Textract does not support resource-level permissions
  }
}
