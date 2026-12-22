"""Real IMAP inbox synchronization for AIOS-Mail (standard library only)."""
from __future__ import annotations

import email
import email.header
import email.utils
import hashlib
import html
import imaplib
import json
import re
import socket
import sqlite3
import ssl
import time
from typing import Any, Callable

import credentials
import provider_config
import storage

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_BLOCK_TAG_RE = re.compile(r"<(?:br|/p|/div|/tr|/li|h[1-6])\b[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"[ \t]+")
_NEWLINES_RE = re.compile(r"\n{3,}")
_FLAGS_RE = re.compile(rb"FLAGS\s*\(([^)]*)\)", re.IGNORECASE)
_LIST_LINE_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL|\S+)\s+(?P<name>.+)$', re.IGNORECASE)

_SECURITY_SUBJECT_KEYWORDS = (
    "password",
    "密码",
    "验证码",
    "校验码",
    "动态码",
    "verification code",
    "otp",
    "2fa",
    "one-time",
    "security alert",
    "reset your",
    "登录异常",
)

_FOLDED_KEYWORDS = (
    "订单",
    "发货",
    "order shipped",
    "物流",
    "快递",
    "运单",
)


def _now() -> int:
    return int(time.time())


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, charset in email.header.decode_header(raw):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _strip_html(raw_html: str) -> str:
    cleaned = _SCRIPT_STYLE_RE.sub("", raw_html)
    cleaned = _BLOCK_TAG_RE.sub("\n", cleaned)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned)
    cleaned = _NEWLINES_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _parse_received_at(date_header: str | None, fallback: int) -> int:
    if not date_header:
        return fallback
    try:
        dt = email.utils.parsedate_to_datetime(date_header)
        return int(dt.timestamp())
    except (TypeError, ValueError, OverflowError):
        return fallback


def _lookup_sender_rule(conn: sqlite3.Connection | None, account_id: str | None, sender_address: str) -> str | None:
    if conn is None or not sender_address:
        return None
    normalized = sender_address.strip().casefold()
    if account_id:
        row = conn.execute(
            "SELECT category FROM sender_rules "
            "WHERE enabled=1 AND (account_id=? OR account_id IS NULL) "
            "AND LOWER(sender_pattern)=? "
            "ORDER BY (account_id IS NOT NULL) DESC, COALESCE(priority, 0) DESC, updated_at DESC "
            "LIMIT 1",
            (account_id, normalized),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT category FROM sender_rules "
            "WHERE enabled=1 AND LOWER(sender_pattern)=? "
            "ORDER BY COALESCE(priority, 0) DESC, updated_at DESC "
            "LIMIT 1",
            (normalized,),
        ).fetchone()
    if row and row["category"]:
        return str(row["category"])
    return None


def _classify_category(
    subject: str,
    body_text: str = "",
    *,
    sender_address: str = "",
    is_junk_folder: bool = False,
    conn: sqlite3.Connection | None = None,
    account_id: str | None = None,
) -> str:
    rule_category = _lookup_sender_rule(conn, account_id, sender_address)
    if rule_category:
        return rule_category
    if is_junk_folder:
        return "junk"
    subject_cf = (subject or "").casefold()
    for keyword in _SECURITY_SUBJECT_KEYWORDS:
        if keyword in subject_cf:
            return "security"
    haystack = f"{subject}\n{body_text}".casefold()
    for keyword in _FOLDED_KEYWORDS:
        if keyword in haystack:
            return "folded"
    return "inbox"


def _classify_message(subject: str, body_text: str) -> str:
    return _classify_category(subject, body_text)


def _find_junk_folder(client: Any) -> str | None:
    try:
        status, data = client.list()
    except Exception:
        return None
    if status != "OK" or not isinstance(data, list):
        return None
    for entry in data:
        if isinstance(entry, (bytes, bytearray)):
            line = entry.decode("utf-8", errors="ignore").strip()
        elif isinstance(entry, str):
            line = entry.strip()
        else:
            continue
        match = _LIST_LINE_RE.match(line)
        if not match:
            continue
        flags = match.group("flags").casefold()
        if "\\junk" in flags or "\\spam" in flags:
            name = match.group("name").strip()
            if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
                name = name[1:-1]
            return name or None
    return None


def _decode_part_payload(part: email.message.Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return raw if isinstance(raw, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _extract_body_and_attachments(msg: email.message.Message) -> tuple[str, str, list[dict[str, Any]]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []
    remote_index = 0

    for part in msg.walk():
        if part.is_multipart():
            continue
        disposition = (part.get_content_disposition() or "").lower()
        filename_raw = part.get_filename()
        filename = _decode_header_value(filename_raw) if filename_raw else ""
        content_type = (part.get_content_type() or "application/octet-stream").lower()

        if disposition == "attachment" or filename:
            data = part.get_payload(decode=True) or b""
            attachments.append(
                {
                    "remote_index": remote_index,
                    "filename": filename or f"attachment-{remote_index}",
                    "content_type": content_type,
                    "size_bytes": len(data),
                    "content_hash": hashlib.sha256(data).hexdigest(),
                }
            )
            remote_index += 1
            continue

        if content_type == "text/plain":
            plain_parts.append(_decode_part_payload(part))
        elif content_type == "text/html":
            html_parts.append(_decode_part_payload(part))

    body_html = "\n".join(p for p in html_parts if p).strip()
    body_text = "\n".join(p for p in plain_parts if p).strip()
    if not body_text and body_html:
        body_text = _strip_html(body_html)
    return body_text, body_html, attachments


def _parse_flags(meta: bytes) -> tuple[bool, bool]:
    match = _FLAGS_RE.search(meta)
    if not match:
        return False, False
    flags_blob = match.group(1).lower()
    return (b"\\seen" in flags_blob, b"\\flagged" in flags_blob)


def _extract_fetch_item(fetch_data: Any) -> tuple[bytes, bytes] | None:
    if not isinstance(fetch_data, list):
        return None
    for item in fetch_data:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0] if isinstance(item[0], (bytes, bytearray)) else b""
            raw = item[1] if isinstance(item[1], (bytes, bytearray)) else b""
            if raw:
                return bytes(meta), bytes(raw)
    return None


def _read_uidvalidity(client: Any) -> str:
    try:
        resp_type, resp_data = client.response("UIDVALIDITY")
        if resp_type == "UIDVALIDITY" and resp_data and resp_data[0]:
            value = resp_data[0]
            return value.decode("ascii", errors="ignore") if isinstance(value, (bytes, bytearray)) else str(value)
    except Exception:
        pass
    return "0"


def _resolve_imap_endpoint(email_addr: str) -> tuple[str, int] | None:
    cfg = provider_config.load_provider_config(email_addr)
    provider = cfg.get("provider")
    if not isinstance(provider, dict):
        return None
    imap_cfg = provider.get("imap")
    if not isinstance(imap_cfg, dict):
        return None
    host = imap_cfg.get("host")
    port = imap_cfg.get("port", 993)
    if not isinstance(host, str) or not host.strip():
        return None
    return host.strip(), int(port)


def _update_account_status(
    conn: sqlite3.Connection,
    account_id: str,
    status: str,
    error_code: str | None,
    now: int,
    *,
    last_sync_at: int | None = None,
) -> None:
    with storage.transaction(conn):
        if last_sync_at is not None:
            conn.execute(
                "UPDATE accounts SET status=?, last_error_code=?, last_sync_at=?, updated_at=? WHERE account_id=?",
                (status, error_code, last_sync_at, now, account_id),
            )
        else:
            conn.execute(
                "UPDATE accounts SET status=?, last_error_code=?, updated_at=? WHERE account_id=?",
                (status, error_code, now, account_id),
            )


def _default_imap_factory(host: str, port: int) -> imaplib.IMAP4_SSL:
    context = ssl.create_default_context()
    return imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=30)


def _sync_mailbox(
    conn: sqlite3.Connection,
    client: Any,
    account_id: str,
    mailbox: str,
    *,
    limit: int,
    now: int,
    is_junk_folder: bool = False,
) -> tuple[int, str, int]:
    """Read-only sync of a single IMAP mailbox. Returns (fetched, uidvalidity, max_uid)."""
    select_status, _ = client.select(mailbox, readonly=True)
    if select_status != "OK":
        return 0, "0", 0
    uidvalidity = _read_uidvalidity(client)
    status, search_data = client.uid("SEARCH", None, "ALL")
    if status != "OK" or not search_data or not search_data[0]:
        return 0, uidvalidity, 0

    raw_uids = search_data[0].split()
    uids: list[int] = []
    for token in raw_uids:
        try:
            uids.append(int(token))
        except ValueError:
            continue
    uids.sort(reverse=True)
    selected_uids = uids[: max(1, int(limit))]
    max_uid = max(selected_uids) if selected_uids else 0
    fetched = 0

    with storage.transaction(conn):
        for uid in selected_uids:
            fetch_status, fetch_data = client.uid("FETCH", str(uid), "(FLAGS RFC822)")
            if fetch_status != "OK":
                continue
            extracted = _extract_fetch_item(fetch_data)
            if extracted is None:
                continue
            meta_bytes, raw_bytes = extracted
            is_read, is_important = _parse_flags(meta_bytes)
            msg = email.message_from_bytes(raw_bytes)

            subject = _decode_header_value(msg.get("Subject"))
            sender_name, sender_address = email.utils.parseaddr(msg.get("From") or "")
            sender_name = _decode_header_value(sender_name)
            recipients = [
                addr
                for _, addr in email.utils.getaddresses(msg.get_all("To", []))
                if addr
            ]
            rfc_message_id = (msg.get("Message-ID") or "").strip() or None
            received_at = _parse_received_at(msg.get("Date"), now)
            body_text, body_html, attachments = _extract_body_and_attachments(msg)
            snippet = " ".join(body_text.split())[:200]
            category = _classify_category(
                subject,
                body_text,
                sender_address=sender_address,
                is_junk_folder=is_junk_folder,
                conn=conn,
                account_id=account_id,
            )
            message_id = "msg_" + hashlib.sha256(
                f"{account_id}:{uidvalidity}:{uid}".encode("utf-8")
            ).hexdigest()[:20]

            conn.execute(
                "INSERT INTO messages("
                "message_id, account_id, remote_uid, uidvalidity, rfc_message_id, thread_key, "
                "sender_name, sender_address, recipients_json, subject, received_at, body_text, "
                "body_html_sanitized, snippet, is_read, is_important, is_muted, category, "
                "fold_group, custom_tags_json, created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(account_id, uidvalidity, remote_uid) DO UPDATE SET "
                "subject=excluded.subject, body_text=excluded.body_text, "
                "body_html_sanitized=excluded.body_html_sanitized, snippet=excluded.snippet, "
                "updated_at=excluded.updated_at",
                (
                    message_id,
                    account_id,
                    uid,
                    uidvalidity,
                    rfc_message_id,
                    rfc_message_id or message_id,
                    sender_name,
                    sender_address,
                    json.dumps(recipients, ensure_ascii=False),
                    subject,
                    received_at,
                    body_text,
                    body_html or None,
                    snippet,
                    int(is_read),
                    int(is_important),
                    0,
                    category,
                    None,
                    json.dumps([], ensure_ascii=False),
                    now,
                    now,
                ),
            )

            for att in attachments:
                attachment_id = f"{message_id}:att:{att['remote_index']}"
                conn.execute(
                    "INSERT OR IGNORE INTO message_attachments("
                    "attachment_id, message_id, remote_index, filename, content_type, "
                    "size_bytes, content_hash, local_path, text_extracted, extraction_status, created_at"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        attachment_id,
                        message_id,
                        att["remote_index"],
                        att["filename"],
                        att["content_type"],
                        att["size_bytes"],
                        att["content_hash"],
                        None,
                        None,
                        "metadata_only",
                        now,
                    ),
                )
            fetched += 1
    return fetched, uidvalidity, max_uid


def sync_account(
    conn: sqlite3.Connection,
    account_id: str,
    *,
    limit: int = 25,
    imap_factory: Callable[[str, int], Any] | None = None,
) -> dict[str, Any]:
    """Synchronize the latest inbox (and optional junk/spam) messages for a single account over IMAP."""
    now = _now()
    row = conn.execute(
        "SELECT account_id, email, provider_id FROM accounts WHERE account_id=?",
        (account_id,),
    ).fetchone()
    if row is None:
        return {"account_id": account_id, "ok": False, "error": "account_missing", "fetched": 0}

    email_addr = row["email"]
    endpoint = _resolve_imap_endpoint(email_addr)
    if endpoint is None:
        _update_account_status(conn, account_id, "error", "provider_not_configured", now)
        return {"account_id": account_id, "ok": False, "error": "provider_not_configured", "fetched": 0}

    secret = credentials.get_secret(account_id, "password")
    if not secret:
        _update_account_status(conn, account_id, "auth_required", "setup_required", now)
        return {"account_id": account_id, "ok": False, "error": "setup_required", "fetched": 0}

    imap_host, imap_port = endpoint
    factory = imap_factory or _default_imap_factory
    client: Any = None

    try:
        client = factory(imap_host, imap_port)
        client.login(email_addr, secret)
        inbox_fetched, uidvalidity, max_uid = _sync_mailbox(
            conn, client, account_id, "INBOX", limit=limit, now=now, is_junk_folder=False
        )
        junk_fetched = 0
        junk_folder = _find_junk_folder(client)
        if junk_folder and junk_folder.casefold() != "inbox":
            junk_fetched, _, _ = _sync_mailbox(
                conn, client, account_id, junk_folder, limit=limit, now=now, is_junk_folder=True
            )
        fetched = inbox_fetched + junk_fetched

        with storage.transaction(conn):
            conn.execute(
                "INSERT INTO sync_state(account_id, uidvalidity, last_uid, cursor_state, last_sync_at, last_error_code, updated_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(account_id) DO UPDATE SET "
                "uidvalidity=excluded.uidvalidity, last_uid=max(COALESCE(sync_state.last_uid, 0), excluded.last_uid), "
                "cursor_state=excluded.cursor_state, last_sync_at=excluded.last_sync_at, "
                "last_error_code=NULL, updated_at=excluded.updated_at",
                (account_id, uidvalidity, max_uid, "ready", now, None, now),
            )
            conn.execute(
                "UPDATE accounts SET status='ready', last_sync_at=?, last_error_code=NULL, updated_at=? WHERE account_id=?",
                (now, now, account_id),
            )
        return {"account_id": account_id, "ok": True, "error": None, "fetched": fetched}
    except imaplib.IMAP4.error:
        _update_account_status(conn, account_id, "auth_required", "auth_failed", now)
        return {"account_id": account_id, "ok": False, "error": "auth_failed", "fetched": 0}
    except (OSError, socket.timeout, TimeoutError, ssl.SSLError):
        _update_account_status(conn, account_id, "error", "network_error", now)
        return {"account_id": account_id, "ok": False, "error": "network_error", "fetched": 0}
    finally:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass


def sync_all(
    conn: sqlite3.Connection,
    *,
    limit: int = 25,
    imap_factory: Callable[[str, int], Any] | None = None,
) -> dict[str, Any]:
    """Synchronize all configured accounts sequentially."""
    rows = conn.execute("SELECT account_id FROM accounts ORDER BY account_id").fetchall()
    results = [
        sync_account(conn, row["account_id"], limit=limit, imap_factory=imap_factory)
        for row in rows
    ]
    total_fetched = sum(item.get("fetched", 0) for item in results)
    return {"accounts": results, "total_fetched": total_fetched}
