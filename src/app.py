"""
API Gateway (HTTP API) -> Lambda -> Amazon Textract (AnalyzeDocument, synchronous)

Accepts ONE-PAGE documents only (PNG, JPEG, single-page PDF, single-page TIFF).
Anything with more than one page is rejected with HTTP 422 *before* Textract
is called (so you don't pay for it), and again after the call as a safety net.

Request (either form):
  1) Raw bytes:   POST /extract   Content-Type: application/pdf | image/png | image/jpeg | image/tiff
  2) JSON:        POST /extract   Content-Type: application/json
                  {"document": "<base64 bytes>", "filename": "optional.pdf"}

Response 200:
  {
    "pages": 1,
    "document_type": "pdf",
    "text": "full text, line by line",
    "lines":  [{"text": "...", "confidence": 99.1}],
    "forms":  [{"key": "Name", "value": "Jane Doe", "confidence": 95.2}],
    "tables": [{"rows": [["h1","h2"],["a","b"]], "confidence": 97.0}],
    "metadata": {"bytes": 12345, "features": ["FORMS","TABLES"], "request_id": "..."}
  }
"""

import base64
import io
import json
import logging
import os
import struct

import boto3
from botocore.exceptions import ClientError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

# Textract sync limit is 10 MB, but Lambda's sync payload limit (6 MB) plus
# base64 overhead caps practical uploads at ~4.5 MB raw.
MAX_BYTES = int(os.environ.get("MAX_BYTES", str(4_500_000)))
FEATURES = [f.strip() for f in os.environ.get("FEATURES", "FORMS,TABLES").split(",") if f.strip()]

_textract = None


def textract_client():
    global _textract
    if _textract is None:
        _textract = boto3.client("textract")
    return _textract


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    def __init__(self, status, code, message, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def respond(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def read_document(event):
    """Pull raw document bytes out of an HTTP API (payload v2.0) or REST proxy event."""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    content_type = headers.get("content-type", "").split(";")[0].strip().lower()
    body = event.get("body")
    if not body:
        raise ApiError(400, "EMPTY_BODY", "Request body is empty.")

    if content_type == "application/json":
        raw = base64.b64decode(body) if event.get("isBase64Encoded") else body
        try:
            payload = json.loads(raw)
            doc_b64 = payload["document"]
            return base64.b64decode(doc_b64, validate=True)
        except (ValueError, KeyError, TypeError):
            raise ApiError(400, "BAD_JSON", 'Expected JSON body {"document": "<base64>"}.')

    # Raw binary upload. HTTP APIs base64-encode non-text bodies automatically.
    if event.get("isBase64Encoded"):
        return base64.b64decode(body)
    return body.encode("latin-1")


# --------------------------------------------------------------------------- #
# Validation: type + page count
# --------------------------------------------------------------------------- #
def detect_type(data: bytes) -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    raise ApiError(415, "UNSUPPORTED_TYPE", "Only PDF, PNG, JPEG and TIFF are supported.")


def _tiff_page_count(data: bytes, stop_after: int = 2) -> int:
    """Walk the TIFF IFD chain; each IFD is one page. Stops early once >1 is known."""
    endian = "<" if data[:2] == b"II" else ">"
    offset = struct.unpack(endian + "I", data[4:8])[0]
    seen, count = set(), 0
    while offset and offset not in seen:
        if offset + 2 > len(data):
            raise ApiError(400, "BAD_DOCUMENT", "Corrupt TIFF.")
        seen.add(offset)
        count += 1
        if count >= stop_after:
            break
        n_entries = struct.unpack(endian + "H", data[offset:offset + 2])[0]
        nxt = offset + 2 + n_entries * 12
        if nxt + 4 > len(data):
            raise ApiError(400, "BAD_DOCUMENT", "Corrupt TIFF.")
        offset = struct.unpack(endian + "I", data[nxt:nxt + 4])[0]
    return count


def count_pages(data: bytes, doc_type: str) -> int:
    if doc_type in ("png", "jpeg"):
        return 1
    if doc_type == "tiff":
        return _tiff_page_count(data)
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ApiError(400, "ENCRYPTED_PDF", "Password-protected PDFs are not supported.")
        return len(reader.pages)
    except PdfReadError:
        raise ApiError(400, "BAD_DOCUMENT", "Could not parse PDF.")


def validate(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise ApiError(413, "TOO_LARGE", f"Document exceeds {MAX_BYTES} bytes.", bytes=len(data))
    doc_type = detect_type(data)
    pages = count_pages(data, doc_type)
    if pages != 1:
        raise ApiError(
            422, "NOT_ONE_PAGE",
            "Only one-page documents are accepted.",
            page_count=pages if doc_type == "pdf" else f">={pages}",
        )
    return doc_type


# --------------------------------------------------------------------------- #
# Transform: Textract block graph -> clean JSON
# --------------------------------------------------------------------------- #
def transform(resp: dict) -> dict:
    blocks = resp.get("Blocks", [])
    by_id = {b["Id"]: b for b in blocks}

    def related(block, rel_type):
        for rel in block.get("Relationships", []):
            if rel["Type"] == rel_type:
                for i in rel["Ids"]:
                    if i in by_id:
                        yield by_id[i]

    def text_of(block):
        parts = []
        for child in related(block, "CHILD"):
            if child["BlockType"] == "WORD":
                parts.append(child["Text"])
            elif child["BlockType"] == "SELECTION_ELEMENT":
                parts.append("[X]" if child.get("SelectionStatus") == "SELECTED" else "[ ]")
        return " ".join(parts)

    page_count = sum(1 for b in blocks if b["BlockType"] == "PAGE")

    # Lines, in reading order as returned by Textract
    lines = [
        {"text": b["Text"], "confidence": round(b.get("Confidence", 0.0), 2)}
        for b in blocks if b["BlockType"] == "LINE"
    ]

    # Form key/value pairs
    forms = []
    for b in blocks:
        if b["BlockType"] == "KEY_VALUE_SET" and "KEY" in b.get("EntityTypes", []):
            value_blocks = list(related(b, "VALUE"))
            value = " ".join(text_of(v) for v in value_blocks).strip()
            conf = min([b.get("Confidence", 0.0)] + [v.get("Confidence", 0.0) for v in value_blocks])
            forms.append({"key": text_of(b).rstrip(":").strip(), "value": value, "confidence": round(conf, 2)})

    # Tables -> 2D arrays (merged cells repeat their text across the span)
    tables = []
    for b in blocks:
        if b["BlockType"] != "TABLE":
            continue
        cells = [c for c in related(b, "CHILD") if c["BlockType"] == "CELL"]
        if not cells:
            continue
        n_rows = max(c["RowIndex"] + c.get("RowSpan", 1) - 1 for c in cells)
        n_cols = max(c["ColumnIndex"] + c.get("ColumnSpan", 1) - 1 for c in cells)
        grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
        for c in cells:
            txt = text_of(c)
            for r in range(c["RowIndex"] - 1, c["RowIndex"] - 1 + c.get("RowSpan", 1)):
                for col in range(c["ColumnIndex"] - 1, c["ColumnIndex"] - 1 + c.get("ColumnSpan", 1)):
                    grid[r][col] = txt
        tables.append({"rows": grid, "confidence": round(b.get("Confidence", 0.0), 2)})

    return {
        "pages": page_count,
        "text": "\n".join(l["text"] for l in lines),
        "lines": lines,
        "forms": forms,
        "tables": tables,
    }


# --------------------------------------------------------------------------- #
# Handler
# --------------------------------------------------------------------------- #
TEXTRACT_ERRORS = {
    "UnsupportedDocumentException": (422, "UNSUPPORTED_DOCUMENT", "Textract rejected the document (multi-page or unsupported format)."),
    "BadDocumentException": (400, "BAD_DOCUMENT", "Textract could not read the document."),
    "DocumentTooLargeException": (413, "TOO_LARGE", "Document is too large for Textract."),
    "InvalidParameterException": (400, "INVALID_PARAMETER", "Invalid request to Textract."),
    "ProvisionedThroughputExceededException": (429, "THROTTLED", "Textract is throttling; retry later."),
    "ThrottlingException": (429, "THROTTLED", "Textract is throttling; retry later."),
    "LimitExceededException": (429, "THROTTLED", "Textract limit exceeded; retry later."),
}


def handler(event, context):
    request_id = getattr(context, "aws_request_id", None)
    try:
        data = read_document(event)
        doc_type = validate(data)

        try:
            resp = textract_client().analyze_document(
                Document={"Bytes": data}, FeatureTypes=FEATURES
            )
        except ClientError as e:
            code = e.response["Error"]["Code"]
            status, api_code, msg = TEXTRACT_ERRORS.get(code, (502, "TEXTRACT_ERROR", "Textract call failed."))
            logger.warning("Textract error %s: %s", code, e)
            raise ApiError(status, api_code, msg)

        result = transform(resp)

        # Safety net: never return a multi-page result.
        if result["pages"] != 1:
            raise ApiError(422, "NOT_ONE_PAGE", "Only one-page documents are accepted.", page_count=result["pages"])

        result["document_type"] = doc_type
        result["metadata"] = {"bytes": len(data), "features": FEATURES, "request_id": request_id}
        return respond(200, result)

    except ApiError as e:
        return respond(e.status, {"error": e.code, "message": e.message, **e.extra, "request_id": request_id})
    except Exception:
        logger.exception("Unhandled error")
        return respond(500, {"error": "INTERNAL", "message": "Unexpected error.", "request_id": request_id})
