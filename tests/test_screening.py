"""Unit tests for core.screening."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from openpyxl import load_workbook
from pypdf import PdfWriter

from core.screening import (
    export_screening_rows,
    extract_text_from_file,
    screen_messages,
)


def test_extract_text_from_txt_md_html(tmp_path: Path) -> None:
    txt = tmp_path / "note.txt"
    txt.write_text("合同金额为 100 万元", encoding="utf-8")
    res_txt = extract_text_from_file(txt)
    assert res_txt["status"] == "ok"
    assert "100 万元" in res_txt["text"]
    assert res_txt["char_count"] == len(res_txt["text"])

    md = tmp_path / "readme.md"
    md.write_text("# 标题\n\n发票已开具", encoding="utf-8")
    res_md = extract_text_from_file(md)
    assert res_md["status"] == "ok"
    assert "发票已开具" in res_md["text"]

    html_file = tmp_path / "mail.html"
    html_file.write_text(
        "<html><style>body{color:red}</style><body><p>报价单&nbsp;V2</p></body></html>",
        encoding="utf-8",
    )
    res_html = extract_text_from_file(html_file)
    assert res_html["status"] == "ok"
    assert "报价单 V2" in res_html["text"]
    assert "color:red" not in res_html["text"]


def test_extract_text_from_docx(tmp_path: Path) -> None:
    docx_path = tmp_path / "contract.docx"
    doc = Document()
    doc.add_paragraph("甲方：测试公司")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "条款"
    table.cell(0, 1).text = "保密协议"
    doc.save(docx_path)

    res = extract_text_from_file(docx_path)
    assert res["status"] == "ok"
    assert "甲方：测试公司" in res["text"]
    assert "保密协议" in res["text"]


def test_extract_text_blank_pdf_requires_manual_review(tmp_path: Path) -> None:
    pdf_path = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_path.open("wb") as fh:
        writer.write(fh)

    res = extract_text_from_file(pdf_path)
    assert res["status"] == "manual_review_required"
    assert res["text"] == ""
    assert res["char_count"] == 0


def test_extract_text_unsupported_and_image(tmp_path: Path) -> None:
    img = tmp_path / "scan.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert extract_text_from_file(img)["status"] == "manual_review_required"

    unknown = tmp_path / "data.bin"
    unknown.write_bytes(b"1234")
    assert extract_text_from_file(unknown)["status"] == "unsupported"


def test_screen_messages_with_attachments(tmp_path: Path) -> None:
    att_ok = tmp_path / "offer.txt"
    att_ok.write_text("附件内容包含报价单和交付周期说明", encoding="utf-8")

    att_scan = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with att_scan.open("wb") as fh:
        writer.write(fh)

    messages = [
        {
            "message_id": "m1",
            "sender": "alice@example.com",
            "subject": "项目合作",
            "body": "请查收附件中的最新文件。",
            "attachments": [str(att_ok)],
        },
        {
            "message_id": "m2",
            "sender": "bob@example.com",
            "subject": "扫描件",
            "body": "这是盖章版合同扫描件。",
            "attachments": [{"path": str(att_scan)}],
        },
    ]

    rows = screen_messages(messages, ["报价单", "合同"])
    assert len(rows) == 2

    assert rows[0]["message_id"] == "m1"
    assert rows[0]["matched_keywords"] == ["报价单"]
    assert "报价单" in rows[0]["evidence"]
    assert rows[0]["score"] == 0.5
    assert rows[0]["review_status"] == "ok"

    assert rows[1]["message_id"] == "m2"
    assert rows[1]["matched_keywords"] == ["合同"]
    assert rows[1]["review_status"] == "manual_review_required"


def test_export_screening_rows_all_formats(tmp_path: Path) -> None:
    rows = [
        {
            "message_id": "m1",
            "sender": "alice@example.com",
            "subject": "报价|V1",
            "matched_keywords": ["报价单"],
            "evidence": "附件包含报价单",
            "score": 1.0,
            "confidence": 1.0,
            "review_status": "ok",
        }
    ]

    xlsx_out = tmp_path / "out.xlsx"
    res_xlsx = export_screening_rows(rows, xlsx_out, fmt="xlsx")
    assert res_xlsx == {"path": str(xlsx_out), "format": "xlsx", "row_count": 1}
    wb = load_workbook(xlsx_out)
    ws = wb.active
    assert ws.cell(1, 1).value == "message_id"
    assert ws.cell(2, 1).value == "m1"
    assert ws.cell(2, 4).value == "报价单"

    csv_out = tmp_path / "out.csv"
    res_csv = export_screening_rows(rows, csv_out, fmt="csv")
    assert res_csv == {"path": str(csv_out), "format": "csv", "row_count": 1}
    raw_bytes = csv_out.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    assert "报价单" in csv_out.read_text(encoding="utf-8-sig")

    md_out = tmp_path / "out.md"
    res_md = export_screening_rows(rows, md_out, fmt="md")
    assert res_md == {"path": str(md_out), "format": "md", "row_count": 1}
    md_text = md_out.read_text(encoding="utf-8")
    assert "| message_id |" in md_text
    assert "报价\\|V1" in md_text

    with pytest.raises(ValueError):
        export_screening_rows(rows, tmp_path / "out.json", fmt="json")
