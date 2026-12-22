"""P3 / V1.5 attachment text extraction, rule-based screening, and evidence export."""

from __future__ import annotations

import csv
import html
import re
from pathlib import Path
from typing import Any

from docx import Document
from openpyxl import Workbook
from pypdf import PdfReader

TEXT_EXTENSIONS = {".txt", ".md"}
HTML_EXTENSIONS = {".html", ".htm"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".gif"}

DEFAULT_EXPORT_COLUMNS = [
    "message_id",
    "sender",
    "subject",
    "matched_keywords",
    "evidence",
    "score",
    "confidence",
    "review_status",
]

_HTML_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_text(raw: str) -> str:
    return _WHITESPACE_RE.sub(" ", raw).strip()


def _read_text_file(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _strip_html(raw: str) -> str:
    cleaned = _HTML_SCRIPT_STYLE_RE.sub(" ", raw)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    return _normalize_text(html.unescape(cleaned))


def _extract_pdf(path: Path) -> str:
    reader = PdfReader(str(path))
    parts: list[str] = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        if page_text.strip():
            parts.append(page_text)
    return "\n".join(parts).strip()


def _extract_docx(path: Path) -> str:
    doc = Document(str(path))
    parts: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip()


def extract_text_from_file(path: str | Path) -> dict[str, Any]:
    """Extract plain text from a file without OCR.

    Returns a dict with keys: text, status, char_count, source.
    status is one of: "ok", "manual_review_required", "unsupported".
    """
    file_path = Path(path)
    source = str(file_path)
    if not file_path.exists() or not file_path.is_file():
        return {
            "text": "",
            "status": "manual_review_required",
            "char_count": 0,
            "source": source,
        }

    suffix = file_path.suffix.lower()

    if suffix in IMAGE_EXTENSIONS:
        # Strict no-OCR policy: image scans always require manual review.
        return {
            "text": "",
            "status": "manual_review_required",
            "char_count": 0,
            "source": source,
        }

    if suffix in TEXT_EXTENSIONS:
        text = _read_text_file(file_path).strip()
    elif suffix in HTML_EXTENSIONS:
        text = _strip_html(_read_text_file(file_path))
    elif suffix == ".pdf":
        text = _extract_pdf(file_path)
    elif suffix == ".docx":
        text = _extract_docx(file_path)
    else:
        return {
            "text": "",
            "status": "unsupported",
            "char_count": 0,
            "source": source,
        }

    if not text:
        return {
            "text": "",
            "status": "manual_review_required",
            "char_count": 0,
            "source": source,
        }

    return {
        "text": text,
        "status": "ok",
        "char_count": len(text),
        "source": source,
    }


def _extract_snippet(text: str, keyword: str, window: int = 40) -> str:
    lower_text = text.lower()
    lower_kw = keyword.lower()
    idx = lower_text.find(lower_kw)
    if idx == -1:
        return ""
    start = max(0, idx - window)
    end = min(len(text), idx + len(keyword) + window)
    return _normalize_text(text[start:end])


def _resolve_attachment_path(att: Any) -> str | Path | None:
    if isinstance(att, (str, Path)):
        return att
    if isinstance(att, dict):
        return att.get("path") or att.get("local_path") or att.get("file_path")
    return None


def screen_messages(
    messages: list[dict[str, Any]],
    keywords: list[str],
    *,
    extract_attachments: bool = True,
) -> list[dict[str, Any]]:
    """Run deterministic keyword screening on messages and optional attachments."""
    clean_keywords = [kw.strip() for kw in keywords if kw and kw.strip()]
    results: list[dict[str, Any]] = []

    for msg in messages:
        message_id = str(msg.get("message_id") or msg.get("id") or "")
        sender = str(msg.get("sender") or msg.get("from") or "")
        subject = str(msg.get("subject") or "")
        body = str(msg.get("body") or msg.get("text") or "")

        text_parts = [p for p in (subject, body) if p.strip()]
        review_status = "ok"

        if extract_attachments:
            for att in msg.get("attachments") or []:
                att_path = _resolve_attachment_path(att)
                if not att_path:
                    continue
                extracted = extract_text_from_file(att_path)
                if extracted["status"] == "ok" and extracted["text"]:
                    text_parts.append(extracted["text"])
                elif extracted["status"] == "manual_review_required":
                    review_status = "manual_review_required"

        combined_text = "\n".join(text_parts)
        combined_lower = combined_text.lower()

        matched_keywords: list[str] = []
        evidence_snippets: list[str] = []
        for kw in clean_keywords:
            if kw.lower() in combined_lower:
                matched_keywords.append(kw)
                snippet = _extract_snippet(combined_text, kw)
                if snippet and snippet not in evidence_snippets:
                    evidence_snippets.append(snippet)

        score = (
            round(len(matched_keywords) / len(clean_keywords), 4)
            if clean_keywords
            else 0.0
        )

        results.append(
            {
                "message_id": message_id,
                "sender": sender,
                "subject": subject,
                "matched_keywords": matched_keywords,
                "evidence": " | ".join(evidence_snippets),
                "score": score,
                "confidence": score,
                "review_status": review_status,
            }
        )

    return results


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return str(value)


def _escape_md_cell(value: Any) -> str:
    return _format_cell(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def export_screening_rows(
    rows: list[dict[str, Any]],
    output_path: str | Path,
    fmt: str = "xlsx",
    columns: list[str] | None = None,
) -> dict[str, Any]:
    """Export screening rows to .xlsx, .csv (UTF-8 BOM), or .md table."""
    normalized_fmt = fmt.lower().lstrip(".")
    if normalized_fmt not in {"xlsx", "csv", "md"}:
        raise ValueError(f"Unsupported export format: {fmt}")

    cols = list(columns) if columns else list(DEFAULT_EXPORT_COLUMNS)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    if normalized_fmt == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws.title = "screening"
        ws.append(cols)
        for row in rows:
            ws.append([_format_cell(row.get(col)) for col in cols])
        wb.save(out)
    elif normalized_fmt == "csv":
        with out.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(cols)
            for row in rows:
                writer.writerow([_format_cell(row.get(col)) for col in cols])
    else:  # md
        lines = [
            "| " + " | ".join(cols) + " |",
            "| " + " | ".join("---" for _ in cols) + " |",
        ]
        for row in rows:
            lines.append("| " + " | ".join(_escape_md_cell(row.get(col)) for col in cols) + " |")
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "path": str(out),
        "format": normalized_fmt,
        "row_count": len(rows),
    }
