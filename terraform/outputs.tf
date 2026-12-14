output "extract_endpoint" {
  description = "POST one-page documents here"
  value       = "${aws_apigatewayv2_stage.this.invoke_url}/extract"
}

output "lambda_function_name" {
  value = aws_lambda_function.extract.function_name
}

output "lambda_log_group" {
  value = aws_cloudwatch_log_group.lambda.name
}
