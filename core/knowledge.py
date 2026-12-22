"""Local business knowledge base, 5-scene playbooks, and safe FAQ whitelist evaluation."""
from __future__ import annotations

import hashlib
import mimetypes
import re
import sqlite3
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

try:
    import storage
except ImportError:  # pragma: no cover
    from . import storage

_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")

_PLAYBOOKS: dict[str, dict[str, Any]] = {
    "hr_recruiting": {
        "id": "hr_recruiting",
        "name": "HR 招聘",
        "description": "简历筛查、面试邀约与候选人沟通草拟。",
        "extract_fields": [
            "candidate_name",
            "position",
            "years_experience",
            "contact_email",
            "availability",
        ],
        "export_columns": [
            "candidate_name",
            "position",
            "years_experience",
            "contact_email",
            "availability",
            "received_at",
            "status",
        ],
        "reply_tone": "礼貌、专业、简洁，明确面试时间与后续流程。",
        "automation_level": "draft_only",
    },
    "foreign_trade": {
        "id": "foreign_trade",
        "name": "外贸 B2B",
        "description": "询盘识别、报价要素提取与商务跟进草拟。",
        "extract_fields": [
            "company_name",
            "product",
            "quantity",
            "incoterm",
            "target_price",
            "destination",
        ],
        "export_columns": [
            "company_name",
            "product",
            "quantity",
            "incoterm",
            "target_price",
            "destination",
            "received_at",
            "status",
        ],
        "reply_tone": "商务、严谨、响应迅速，保留交期与贸易条款占位符。",
        "automation_level": "draft_only",
    },
    "ecommerce_support": {
        "id": "ecommerce_support",
        "name": "电商客服",
        "description": "订单查询、物流跟进、退换货与售后安抚。",
        "extract_fields": [
            "order_id",
            "issue_type",
            "sku",
            "tracking_number",
            "customer_sentiment",
        ],
        "export_columns": [
            "order_id",
            "issue_type",
            "sku",
            "tracking_number",
            "customer_sentiment",
            "received_at",
            "status",
        ],
        "reply_tone": "共情、清晰、解决问题优先，避免承诺未经核实的退款或赔偿。",
        "automation_level": "draft_only",
    },
    "procurement_finance": {
        "id": "procurement_finance",
        "name": "采购财务",
        "description": "发票核对、对账单提取、付款确认与供应商沟通。",
        "extract_fields": [
            "vendor_name",
            "invoice_number",
            "amount",
            "currency",
            "due_date",
        ],
        "export_columns": [
            "vendor_name",
            "invoice_number",
            "amount",
            "currency",
            "due_date",
            "received_at",
            "status",
        ],
        "reply_tone": "准确、克制、留痕明确，涉及金额与账号务必人工复核。",
        "automation_level": "draft_only",
    },
    "dev_ops": {
        "id": "dev_ops",
        "name": "开发者运营",
        "description": "GitHub/告警/Issue 通知归类、故障摘要与社区回复。",
        "extract_fields": [
            "repository",
            "severity",
            "error_summary",
            "issue_url",
            "environment",
        ],
        "export_columns": [
            "repository",
            "severity",
            "error_summary",
            "issue_url",
            "environment",
            "received_at",
            "status",
        ],
        "reply_tone": "技术准确、直奔根因、附复现步骤与排查状态。",
        "automation_level": "draft_only",
    },
}


def _now() -> int:
    return int(time.time())


def _tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens: list[str] = []
    tokens.extend(_ASCII_TOKEN_RE.findall(lowered))
    for seq in _CJK_SEQ_RE.findall(lowered):
        tokens.extend(list(seq))
        if len(seq) >= 2:
            tokens.extend(seq[i : i + 2] for i in range(len(seq) - 1))
    return tokens


def chunk_text(text: str, max_chars: int = 500, overlap: int = 60) -> list[str]:
    if max_chars <= 0:
        raise ValueError("max_chars must be > 0")
    if overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap must satisfy 0 <= overlap < max_chars")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    step = max_chars - overlap
    chunks: list[str] = []
    start = 0
    length = len(normalized)
    while start < length:
        end = min(start + max_chars, length)
        part = normalized[start:end].strip()
        if part:
            chunks.append(part)
        if end >= length:
            break
        start += step
    return chunks


def _extract_from_path(path: Path) -> tuple[str, str, str, int]:
    suffix = path.suffix.lower()
    mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if suffix in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".md":
            mime_type = "text/markdown"
        elif suffix == ".txt":
            mime_type = "text/plain"
        return text, mime_type, "ready", 0
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(pages).strip()
        ocr_required = 1 if not text else 0
        status = "ocr_required" if ocr_required else "ready"
        return text, "application/pdf", status, ocr_required
    if suffix == ".docx":
        from docx import Document

        doc = Document(str(path))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        return (
            text,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "ready",
            0,
        )
    raise ValueError(f"Unsupported document extension: {suffix or '<none>'}")


def _is_existing_file(path_or_text: str | Path) -> bool:
    if isinstance(path_or_text, Path):
        return path_or_text.is_file()
    if not isinstance(path_or_text, str) or "\n" in path_or_text or "\r" in path_or_text:
        return False
    if len(path_or_text) > 512:
        return False
    try:
        return Path(path_or_text).is_file()
    except OSError:
        return False


def import_document(
    conn: sqlite3.Connection,
    path_or_text: str | Path,
    *,
    title: str | None = None,
    doc_type: str = "text",
    source_path: str | None = None,
    max_chars: int = 500,
    overlap: int = 60,
) -> dict[str, Any]:
    if _is_existing_file(path_or_text):
        path = Path(path_or_text)
        text, mime_type, extraction_status, ocr_required = _extract_from_path(path)
        doc_title = title or path.stem
        resolved_source = str(path.resolve())
    else:
        text = str(path_or_text)
        mime_type = "text/markdown" if doc_type in {"md", "markdown"} else "text/plain"
        extraction_status = "ready"
        ocr_required = 0
        doc_title = title or "Untitled"
        resolved_source = source_path

    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    existing = conn.execute(
        "SELECT doc_id, title, mime_type, extraction_status, ocr_required "
        "FROM knowledge_docs WHERE content_hash = ?",
        (content_hash,),
    ).fetchone()
    if existing:
        chunk_count = conn.execute(
            "SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ?",
            (existing["doc_id"],),
        ).fetchone()[0]
        return {
            "status": "duplicate",
            "doc_id": existing["doc_id"],
            "title": existing["title"],
            "mime_type": existing["mime_type"],
            "content_hash": content_hash,
            "extraction_status": existing["extraction_status"],
            "ocr_required": existing["ocr_required"],
            "chunk_count": int(chunk_count),
        }

    chunks = chunk_text(text, max_chars=max_chars, overlap=overlap)
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    now = _now()
    step = max_chars - overlap
    with storage.transaction(conn):
        conn.execute(
            "INSERT INTO knowledge_docs("
            "doc_id, source_path, title, mime_type, content_hash, "
            "extraction_status, ocr_required, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                doc_id,
                resolved_source,
                doc_title,
                mime_type,
                content_hash,
                extraction_status,
                ocr_required,
                now,
                now,
            ),
        )
        for idx, chunk in enumerate(chunks):
            char_start = idx * step
            char_end = char_start + len(chunk)
            chunk_id = f"{doc_id}:c{idx}"
            retrieval_key = " ".join(sorted(set(_tokenize(chunk))))[:512]
            conn.execute(
                "INSERT INTO knowledge_chunks("
                "chunk_id, doc_id, ordinal, content, char_start, char_end, retrieval_key"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chunk_id, doc_id, idx, chunk, char_start, char_end, retrieval_key),
            )

    return {
        "status": "imported",
        "doc_id": doc_id,
        "title": doc_title,
        "mime_type": mime_type,
        "content_hash": content_hash,
        "extraction_status": extraction_status,
        "ocr_required": ocr_required,
        "chunk_count": len(chunks),
    }


def list_documents(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT d.doc_id, d.source_path, d.title, d.mime_type, d.content_hash, "
        "d.extraction_status, d.ocr_required, d.created_at, d.updated_at, "
        "COUNT(c.chunk_id) AS chunk_count "
        "FROM knowledge_docs d "
        "LEFT JOIN knowledge_chunks c ON c.doc_id = d.doc_id "
        "GROUP BY d.doc_id "
        "ORDER BY d.created_at DESC, d.doc_id ASC"
    ).fetchall()
    return [dict(row) for row in rows]


def delete_document(conn: sqlite3.Connection, doc_id: str) -> dict[str, Any]:
    with storage.transaction(conn):
        cur = conn.execute("DELETE FROM knowledge_docs WHERE doc_id = ?", (doc_id,))
    return {"doc_id": doc_id, "deleted": cur.rowcount > 0}


def search_chunks(conn: sqlite3.Connection, query: str, limit: int = 5) -> list[dict[str, Any]]:
    q = query.strip()
    if not q or limit <= 0:
        return []
    q_lower = q.lower()
    q_tokens = set(_tokenize(q_lower))
    if not q_tokens:
        return []

    rows = conn.execute(
        "SELECT c.chunk_id, c.doc_id, c.ordinal, c.content, d.title "
        "FROM knowledge_chunks c "
        "JOIN knowledge_docs d ON d.doc_id = c.doc_id"
    ).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        content = row["content"] or ""
        c_lower = content.lower()
        c_tokens = set(_tokenize(c_lower))
        overlap = len(q_tokens & c_tokens)
        exact_bonus = 1.0 if q_lower in c_lower else 0.0
        if overlap == 0 and exact_bonus == 0.0:
            continue
        score = (overlap / len(q_tokens)) + exact_bonus
        results.append(
            {
                "doc_id": row["doc_id"],
                "title": row["title"],
                "chunk_id": row["chunk_id"],
                "chunk_index": int(row["ordinal"] or 0),
                "text": content,
                "score": round(score, 4),
            }
        )

    results.sort(key=lambda item: (-item["score"], item["doc_id"], item["chunk_index"]))
    return results[:limit]


def list_playbooks() -> list[dict[str, Any]]:
    return [deepcopy(item) for item in _PLAYBOOKS.values()]


def get_playbook(playbook_id: str) -> dict[str, Any] | None:
    item = _PLAYBOOKS.get(playbook_id)
    return deepcopy(item) if item is not None else None


def evaluate_faq_whitelist(message_meta: dict[str, Any], rules: dict[str, Any] | None) -> dict[str, Any]:
    if not rules or not rules.get("enabled", False):
        return {"allowed": False, "reason": "whitelist_disabled", "matched_rule": None}

    risk_level = str(message_meta.get("risk_level") or "unknown").lower()
    if risk_level != "low":
        return {"allowed": False, "reason": "risk_not_low", "matched_rule": None}

    allowed_categories = {str(x).lower() for x in (rules.get("allowed_categories") or [])}
    allowed_senders = {str(x).lower() for x in (rules.get("allowed_senders") or [])}
    allowed_keywords = [str(x).lower() for x in (rules.get("allowed_keywords") or []) if str(x).strip()]

    category = str(message_meta.get("category") or "").lower()
    sender = str(message_meta.get("sender_address") or "").lower()
    subject = str(message_meta.get("subject") or "").lower()

    if allowed_categories and category in allowed_categories:
        return {"allowed": True, "reason": "matched_low_risk_category", "matched_rule": f"category:{category}"}
    if allowed_senders and sender in allowed_senders:
        return {"allowed": True, "reason": "matched_low_risk_sender", "matched_rule": f"sender:{sender}"}
    for kw in allowed_keywords:
        if kw in subject:
            return {"allowed": True, "reason": "matched_low_risk_keyword", "matched_rule": f"keyword:{kw}"}

    return {"allowed": False, "reason": "not_in_whitelist", "matched_rule": None}
