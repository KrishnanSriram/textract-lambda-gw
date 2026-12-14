# One-page Textract extractor

API Gateway (HTTP API) → Lambda (Python 3.12) → Amazon Textract `AnalyzeDocument` → clean JSON.

Only **one-page** documents are accepted. Multi-page PDFs/TIFFs are rejected with `422 NOT_ONE_PAGE`
before Textract is called, so they cost nothing.

## Deploy with Terraform
```bash
./build.sh                                  # bundles app.py + pypdf for Lambda (py3.12, arm64)
cd terraform
cp terraform.tfvars.example terraform.tfvars   # edit region/name/etc.
terraform init
terraform apply
terraform output extract_endpoint
```
Re-run `./build.sh` before `terraform apply` whenever `src/` changes; Terraform redeploys
the Lambda when the zip hash changes. `terraform destroy` removes everything.

Set `enable_iam_auth = true` to require SigV4-signed requests (e.g. `awscurl`).

## Call it
```bash
# raw bytes
curl -X POST "$ENDPOINT" -H "Content-Type: application/pdf" --data-binary @invoice.pdf

# JSON
curl -X POST "$ENDPOINT" -H "Content-Type: application/json" \
  -d "{\"document\": \"$(base64 -w0 receipt.png)\"}"
```

## Responses
| Status | error           | When |
|-------:|-----------------|------|
| 200    | —               | `{pages, document_type, text, lines[], forms[], tables[], metadata}` |
| 400    | EMPTY_BODY / BAD_JSON / BAD_DOCUMENT / ENCRYPTED_PDF | Bad input |
| 413    | TOO_LARGE       | Over `MaxBytes` (default 4.5 MB) |
| 415    | UNSUPPORTED_TYPE| Not PDF / PNG / JPEG / TIFF |
| 422    | NOT_ONE_PAGE    | More than one page (`page_count` included) |
| 429    | THROTTLED       | Textract throttling |

## Test
```bash
pip install pypdf boto3 pillow pytest
pytest -q tests
```

## Notes
- Default features are `FORMS,TABLES`. Change the `Features` parameter (e.g. `FORMS,TABLES,LAYOUT`) as needed (each feature adds per-page cost).
- The endpoint is unauthenticated by default — enable the authorizer block in `template.yaml` before production.
- Lambda's 6 MB synchronous payload limit is the real ceiling. For larger files, upload to S3 with a
  presigned URL and pass `Document={"S3Object": ...}` instead of bytes.
