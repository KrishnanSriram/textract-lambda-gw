import base64
import io
import json
import os
import sys

import pytest
from botocore.exceptions import ClientError
from PIL import Image
from pypdf import PdfWriter

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import app  # noqa: E402


# ---------- fixtures ----------
def pdf_bytes(pages):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def tiff_bytes(pages):
    imgs = [Image.new("L", (20, 20), 255) for _ in range(pages)]
    buf = io.BytesIO()
    imgs[0].save(buf, format="TIFF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(buf, format="PNG")
    return buf.getvalue()


def raw_event(data, ctype):
    return {"headers": {"Content-Type": ctype}, "isBase64Encoded": True,
            "body": base64.b64encode(data).decode()}


def json_event(data):
    return {"headers": {"content-type": "application/json"}, "isBase64Encoded": False,
            "body": json.dumps({"document": base64.b64encode(data).decode()})}


FAKE_RESPONSE = {
    "Blocks": [
        {"Id": "p", "BlockType": "PAGE"},
        {"Id": "l1", "BlockType": "LINE", "Text": "Invoice #42", "Confidence": 99.5},
        {"Id": "l2", "BlockType": "LINE", "Text": "Name: Jane Doe", "Confidence": 98.0},
        {"Id": "w1", "BlockType": "WORD", "Text": "Name:"},
        {"Id": "w2", "BlockType": "WORD", "Text": "Jane"},
        {"Id": "w3", "BlockType": "WORD", "Text": "Doe"},
        {"Id": "k1", "BlockType": "KEY_VALUE_SET", "EntityTypes": ["KEY"], "Confidence": 95.0,
         "Relationships": [{"Type": "VALUE", "Ids": ["v1"]}, {"Type": "CHILD", "Ids": ["w1"]}]},
        {"Id": "v1", "BlockType": "KEY_VALUE_SET", "EntityTypes": ["VALUE"], "Confidence": 93.0,
         "Relationships": [{"Type": "CHILD", "Ids": ["w2", "w3"]}]},
        {"Id": "s1", "BlockType": "SELECTION_ELEMENT", "SelectionStatus": "SELECTED"},
        {"Id": "tw1", "BlockType": "WORD", "Text": "Item"},
        {"Id": "tw2", "BlockType": "WORD", "Text": "Qty"},
        {"Id": "tw3", "BlockType": "WORD", "Text": "Widget"},
        {"Id": "t1", "BlockType": "TABLE", "Confidence": 97.0,
         "Relationships": [{"Type": "CHILD", "Ids": ["c11", "c12", "c21", "c22"]}]},
        {"Id": "c11", "BlockType": "CELL", "RowIndex": 1, "ColumnIndex": 1, "Relationships": [{"Type": "CHILD", "Ids": ["tw1"]}]},
        {"Id": "c12", "BlockType": "CELL", "RowIndex": 1, "ColumnIndex": 2, "Relationships": [{"Type": "CHILD", "Ids": ["tw2"]}]},
        {"Id": "c21", "BlockType": "CELL", "RowIndex": 2, "ColumnIndex": 1, "Relationships": [{"Type": "CHILD", "Ids": ["tw3"]}]},
        {"Id": "c22", "BlockType": "CELL", "RowIndex": 2, "ColumnIndex": 2, "Relationships": [{"Type": "CHILD", "Ids": ["s1"]}]},
    ]
}


class FakeTextract:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, 0

    def analyze_document(self, **kwargs):
        self.calls += 1
        if self.error:
            raise ClientError({"Error": {"Code": self.error, "Message": "x"}}, "AnalyzeDocument")
        return self.response


@pytest.fixture
def fake(monkeypatch):
    f = FakeTextract(FAKE_RESPONSE)
    monkeypatch.setattr(app, "_textract", f)
    return f


def call(event):
    r = app.handler(event, None)
    return r["statusCode"], json.loads(r["body"])


# ---------- tests ----------
def test_single_page_pdf_ok(fake):
    status, body = call(raw_event(pdf_bytes(1), "application/pdf"))
    assert status == 200 and body["pages"] == 1 and body["document_type"] == "pdf"
    assert body["forms"] == [{"key": "Name", "value": "Jane Doe", "confidence": 93.0}]
    assert body["tables"][0]["rows"] == [["Item", "Qty"], ["Widget", "[X]"]]
    assert body["text"] == "Invoice #42\nName: Jane Doe"


def test_json_png_ok(fake):
    status, body = call(json_event(png_bytes()))
    assert status == 200 and body["document_type"] == "png"


def test_multi_page_pdf_rejected_without_calling_textract(fake):
    status, body = call(raw_event(pdf_bytes(3), "application/pdf"))
    assert status == 422 and body["error"] == "NOT_ONE_PAGE" and body["page_count"] == 3
    assert fake.calls == 0


def test_tiff_single_ok_multi_rejected(fake):
    assert call(raw_event(tiff_bytes(1), "image/tiff"))[0] == 200
    status, body = call(raw_event(tiff_bytes(2), "image/tiff"))
    assert status == 422 and fake.calls == 1


def test_unsupported_type(fake):
    status, body = call(raw_event(b"GIF89a....", "image/gif"))
    assert status == 415


def test_too_large(fake, monkeypatch):
    monkeypatch.setattr(app, "MAX_BYTES", 10)
    assert call(raw_event(pdf_bytes(1), "application/pdf"))[0] == 413


def test_bad_json(fake):
    ev = {"headers": {"content-type": "application/json"}, "body": '{"nope": 1}'}
    assert call(ev)[0] == 400


def test_textract_error_mapping(monkeypatch):
    monkeypatch.setattr(app, "_textract", FakeTextract(error="ThrottlingException"))
    assert call(raw_event(png_bytes(), "image/png"))[0] == 429


def test_post_call_page_guard(monkeypatch):
    two_pages = {"Blocks": [{"Id": "a", "BlockType": "PAGE"}, {"Id": "b", "BlockType": "PAGE"}]}
    monkeypatch.setattr(app, "_textract", FakeTextract(two_pages))
    assert call(raw_event(png_bytes(), "image/png"))[0] == 422
