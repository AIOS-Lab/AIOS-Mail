"""Schema initialization and P1 migration routines for AIOS-Mail."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import storage

SCHEMA_VERSION = 1
MAX_ATTACHMENT_BYTES = 40 * 1024 * 1024
CORE_TABLES = (
    "schema_meta", "app_settings", "accounts", "sync_state", "messages",
    "message_attachments", "message_ai", "sender_rules", "drafts",
    "draft_attachments", "send_attempts", "scheduled_jobs", "bulk_batches",
    "bulk_items", "knowledge_docs", "knowledge_chunks", "assistant_profile",
    "assistant_messages", "assistant_memory", "usage_logs", "audit_events",
)

_SCHEMA = """
CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE accounts (
 account_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, provider_id TEXT NOT NULL,
 display_name TEXT, auth_mode TEXT, status TEXT, last_error_code TEXT, last_sync_at INTEGER,
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE sync_state (
 account_id TEXT PRIMARY KEY REFERENCES accounts(account_id) ON DELETE CASCADE,
 uidvalidity TEXT, last_uid INTEGER, cursor_state TEXT, last_sync_at INTEGER,
 last_error_code TEXT, updated_at INTEGER NOT NULL
);
CREATE TABLE messages (
 message_id TEXT PRIMARY KEY, account_id TEXT REFERENCES accounts(account_id) ON DELETE CASCADE,
 remote_uid INTEGER, uidvalidity TEXT, rfc_message_id TEXT, thread_key TEXT, sender_name TEXT,
 sender_address TEXT, recipients_json TEXT, subject TEXT, received_at INTEGER, body_text TEXT,
 body_html_sanitized TEXT, snippet TEXT, is_read INTEGER NOT NULL DEFAULT 0,
 is_important INTEGER NOT NULL DEFAULT 0, is_muted INTEGER NOT NULL DEFAULT 0, category TEXT,
 fold_group TEXT, custom_tags_json TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 UNIQUE(account_id, uidvalidity, remote_uid)
);
CREATE TABLE message_attachments (
 attachment_id TEXT PRIMARY KEY, message_id TEXT NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
 remote_index INTEGER, filename TEXT, content_type TEXT, size_bytes INTEGER, content_hash TEXT,
 local_path TEXT, text_extracted TEXT, extraction_status TEXT, created_at INTEGER NOT NULL
);
CREATE TABLE message_ai (
 message_id TEXT PRIMARY KEY REFERENCES messages(message_id) ON DELETE CASCADE, language TEXT,
 subject_zh TEXT, translated_body TEXT, summary TEXT, key_requests_json TEXT, risk_level TEXT,
 verification_code TEXT, links_json TEXT, triage TEXT, status TEXT, model_id TEXT,
 prompt_version TEXT, token_input INTEGER, token_output INTEGER, analyzed_at INTEGER, error_code TEXT
);
CREATE TABLE sender_rules (
 rule_id TEXT PRIMARY KEY, account_id TEXT REFERENCES accounts(account_id) ON DELETE CASCADE,
 sender_pattern TEXT, subject_pattern TEXT, category TEXT, action TEXT, priority INTEGER,
 enabled INTEGER, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE drafts (
 draft_id TEXT PRIMARY KEY, account_id TEXT REFERENCES accounts(account_id) ON DELETE SET NULL,
 reply_to_message_id TEXT REFERENCES messages(message_id) ON DELETE SET NULL, to_json TEXT,
 cc_json TEXT, bcc_json TEXT, subject TEXT, body_text TEXT, body_html TEXT, status TEXT,
 request_id TEXT UNIQUE, confirmed_at INTEGER, last_error TEXT, created_at INTEGER NOT NULL,
 updated_at INTEGER NOT NULL
);
CREATE TABLE draft_attachments (
 attachment_id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(draft_id) ON DELETE CASCADE,
 local_path TEXT, filename TEXT, content_type TEXT, size_bytes INTEGER, sha256 TEXT, created_at INTEGER NOT NULL
);
CREATE TABLE send_attempts (
 attempt_id TEXT PRIMARY KEY, draft_id TEXT REFERENCES drafts(draft_id) ON DELETE SET NULL,
 request_id TEXT UNIQUE NOT NULL, confirmed INTEGER, status TEXT, provider_message_id TEXT,
 smtp_code TEXT, error_code TEXT, started_at INTEGER, finished_at INTEGER
);
CREATE TABLE scheduled_jobs (
 job_id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(draft_id) ON DELETE CASCADE,
 send_at_utc INTEGER, timezone TEXT, status TEXT, last_error TEXT, attempt_count INTEGER,
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE bulk_batches (
 batch_id TEXT PRIMARY KEY, source_query_json TEXT, rate_limit_per_min INTEGER, status TEXT,
 requires_inspection INTEGER, inspected_by TEXT, inspected_at INTEGER, created_at INTEGER NOT NULL,
 updated_at INTEGER NOT NULL
);
CREATE TABLE bulk_items (
 item_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES bulk_batches(batch_id) ON DELETE CASCADE,
 message_id TEXT REFERENCES messages(message_id) ON DELETE SET NULL, draft_id TEXT REFERENCES drafts(draft_id) ON DELETE SET NULL,
 position INTEGER, status TEXT, last_error TEXT, sent_at INTEGER, UNIQUE(batch_id, position)
);
CREATE TABLE knowledge_docs (
 doc_id TEXT PRIMARY KEY, source_path TEXT, title TEXT, mime_type TEXT, content_hash TEXT,
 extraction_status TEXT, ocr_required INTEGER, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE knowledge_chunks (
 chunk_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES knowledge_docs(doc_id) ON DELETE CASCADE,
 ordinal INTEGER, content TEXT, char_start INTEGER, char_end INTEGER, retrieval_key TEXT,
 UNIQUE(doc_id, ordinal)
);
CREATE TABLE assistant_profile (
 profile_id INTEGER PRIMARY KEY CHECK(profile_id = 1), personal_text TEXT, company_text TEXT,
 industry_text TEXT, default_identity TEXT, updated_at INTEGER NOT NULL
);
CREATE TABLE assistant_messages (
 message_id TEXT PRIMARY KEY, role TEXT, content TEXT, anchor_json TEXT, token_count INTEGER,
 created_at INTEGER NOT NULL
);
CREATE TABLE assistant_memory (
 memory_id TEXT PRIMARY KEY, memory_type TEXT, content TEXT, source_message_ids_json TEXT,
 pinned INTEGER, enabled INTEGER, updated_at INTEGER NOT NULL
);
CREATE TABLE usage_logs (
 usage_id TEXT PRIMARY KEY, operation TEXT, provider TEXT, model TEXT, input_tokens INTEGER,
 output_tokens INTEGER, latency_ms INTEGER, status TEXT, created_at INTEGER NOT NULL
);
CREATE TABLE audit_events (
 event_id TEXT PRIMARY KEY, event_type TEXT, entity_type TEXT, entity_id TEXT, request_id TEXT,
 payload_redacted_json TEXT, created_at INTEGER NOT NULL
);
CREATE INDEX idx_messages_account_received ON messages(account_id, received_at DESC);
CREATE INDEX idx_messages_sender ON messages(sender_address);
CREATE INDEX idx_drafts_status_updated ON drafts(status, updated_at DESC);
CREATE INDEX idx_audit_created ON audit_events(created_at DESC);
CREATE INDEX idx_bulk_items_batch ON bulk_items(batch_id, position);
"""


class MigrationError(RuntimeError):
    pass


def _now() -> int:
    return int(time.time())


def _statements() -> list[str]:
    return [statement.strip() for statement in _SCHEMA.split(";") if statement.strip()]


def initialize(db_path: str | Path | None = None, connection: sqlite3.Connection | None = None) -> dict[str, Any]:
    owns_connection = connection is None
    connection = connection or storage._connect_raw(db_path)
    try:
        existing = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_meta'"
        ).fetchone()
        if existing:
            version_row = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
            if version_row and int(version_row[0]) > SCHEMA_VERSION:
                raise MigrationError("database_schema_is_newer")
            return {"status": "already_initialized", "schema_version": int(version_row[0]) if version_row else SCHEMA_VERSION}
        with storage.transaction(connection):
            for statement in _statements():
                connection.execute(statement)
            connection.execute("INSERT INTO schema_meta VALUES ('schema_version', ?, ?)", (str(SCHEMA_VERSION), _now()))
            connection.execute("INSERT INTO schema_meta VALUES ('migration_started_at', ?, ?)", (str(_now()), _now()))
        return {"status": "initialized", "schema_version": SCHEMA_VERSION}
    finally:
        if owns_connection:
            connection.close()


def _open_initialized(db_path: str | Path) -> sqlite3.Connection:
    connection = storage._connect_raw(db_path)
    initialize(connection=connection)
    return connection


def _ensure_account(connection: sqlite3.Connection, account_id: str) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO accounts(account_id, email, provider_id, status, created_at, updated_at) VALUES (?, ?, 'migrated', 'new', ?, ?)",
        (account_id, f"migrated+{account_id}@invalid.local", _now(), _now()),
    )


def _report(status: str = "imported", **values: Any) -> dict[str, Any]:
    return {"status": status, **values}


def _source_or_skip(path: Path, label: str) -> dict[str, Any] | None:
    if not path.is_file():
        return _report("skipped", reason=f"{label}_source_missing")
    return None


def _safe_attachment(path_value: str, source_root: Path, expected_hash: str | None) -> tuple[Path, int, str] | tuple[None, str]:
    path = Path(path_value).expanduser()
    try:
        resolved = path.resolve()
        resolved.relative_to(source_root.resolve())
    except (OSError, ValueError):
        return None, "attachment_outside_source_root"
    if not resolved.is_file():
        return None, "attachment_missing"
    size = resolved.stat().st_size
    if size > MAX_ATTACHMENT_BYTES:
        return None, "attachment_too_large"
    digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
    if expected_hash and digest.casefold() != str(expected_hash).casefold():
        return None, "attachment_hash_mismatch"
    return resolved, size, digest


def import_drafts(db_path: str | Path, source_path: str | Path, *, source_root: str | Path) -> dict[str, Any]:
    root = Path(source_root).resolve()
    source = Path(source_path)
    missing = _source_or_skip(source, "drafts")
    if missing:
        return missing
    target = _open_initialized(db_path)
    try:
        old = sqlite3.connect(source)
        try:
            old.row_factory = sqlite3.Row
            columns = {row[1] for row in old.execute("PRAGMA table_info(drafts)")}
            required = {"draft_id", "to_addr", "cc_addr", "subject", "body", "attachments_json", "reply_to_id", "created_at"}
            if not required <= columns:
                raise MigrationError("drafts_source_schema_invalid")
            rows = old.execute("SELECT * FROM drafts").fetchall()
        finally:
            old.close()
        report: dict[str, Any] = {"status": "imported", "imported": 0, "attachments": {"imported": 0, "skipped": 0, "reasons": {}}}
        with storage.transaction(target):
            for row in rows:
                created = int(row["created_at"] or _now())
                target.execute(
                    "INSERT OR IGNORE INTO drafts(draft_id, to_json, cc_json, subject, body_text, status, reply_to_message_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (row["draft_id"], json.dumps([row["to_addr"]] if row["to_addr"] else [], ensure_ascii=False), json.dumps([row["cc_addr"]] if row["cc_addr"] else [], ensure_ascii=False), row["subject"], row["body"], "draft", row["reply_to_id"] or None, created, created),
                )
                report["imported"] += 1
                try:
                    attachments = json.loads(row["attachments_json"] or "[]")
                except (TypeError, ValueError):
                    attachments = []
                    report["attachments"]["skipped"] += 1
                    report["attachments"]["reasons"]["invalid_attachment_json"] = report["attachments"]["reasons"].get("invalid_attachment_json", 0) + 1
                if not isinstance(attachments, list):
                    attachments = []
                for item in attachments:
                    if isinstance(item, str):
                        item = {"path": item, "filename": Path(item).name}
                    if not isinstance(item, dict) or not item.get("path"):
                        reason = "invalid_attachment_entry"
                        report["attachments"]["skipped"] += 1
                        report["attachments"]["reasons"][reason] = report["attachments"]["reasons"].get(reason, 0) + 1
                        continue
                    checked = _safe_attachment(str(item["path"]), root, item.get("sha256") or item.get("hash"))
                    if checked[0] is None:
                        reason = checked[1]
                        report["attachments"]["skipped"] += 1
                        report["attachments"]["reasons"][reason] = report["attachments"]["reasons"].get(reason, 0) + 1
                        continue
                    resolved, size, digest = checked
                    attachment_id = f"{row['draft_id']}:{digest[:16]}"
                    target.execute(
                        "INSERT OR IGNORE INTO draft_attachments VALUES (?,?,?,?,?,?,?,?)",
                        (attachment_id, row["draft_id"], str(resolved), item.get("filename") or resolved.name, mimetypes.guess_type(resolved.name)[0] or "application/octet-stream", size, digest, created),
                    )
                    report["attachments"]["imported"] += 1
        return report
    finally:
        target.close()


def import_legacy_state(db_path: str | Path, source_path: str | Path, *, account_id: str) -> dict[str, Any]:
    source = Path(source_path)
    missing = _source_or_skip(source, "legacy_state")
    if missing:
        return missing
    target = _open_initialized(db_path)
    try:
        old = sqlite3.connect(source)
        try:
            old.row_factory = sqlite3.Row
            tables = {row[0] for row in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = {"sent", "events", "cursor"}
            if not required <= tables:
                raise MigrationError("legacy_state_source_schema_invalid")
            sent = old.execute("SELECT * FROM sent").fetchall()
            events = old.execute("SELECT * FROM events").fetchall()
            cursors = old.execute("SELECT * FROM cursor").fetchall()
        finally:
            old.close()
        report = _report(sent=0, events=0, cursor=0)
        with storage.transaction(target):
            _ensure_account(target, account_id)
            for row in sent:
                target.execute(
                    "INSERT OR IGNORE INTO send_attempts(attempt_id, request_id, confirmed, status, provider_message_id, started_at, finished_at) VALUES (?,?,?,?,?,?,?)",
                    (f"legacy:{row['request_id']}", row["request_id"], 0, row["submission"] or "unknown", row["message_id"], row["created"], row["created"]),
                )
                report["sent"] += 1
            for row in events:
                payload = json.dumps({"inbox_id": row["inbox_id"], "kind": row["kind"]}, ensure_ascii=False)
                target.execute(
                    "INSERT OR IGNORE INTO audit_events(event_id, event_type, entity_type, entity_id, request_id, payload_redacted_json, created_at) VALUES (?,?,?,?,?,?,?)",
                    (f"legacy:event:{row['seq']}", "legacy_event", "message", row["inbox_id"], row["request_id"], payload, row["observed"] or _now()),
                )
                report["events"] += 1
            for row in cursors:
                target.execute(
                    "INSERT INTO sync_state(account_id, uidvalidity, last_uid, cursor_state, updated_at) VALUES (?,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET uidvalidity=excluded.uidvalidity, last_uid=max(sync_state.last_uid, excluded.last_uid), cursor_state=excluded.cursor_state, updated_at=excluded.updated_at",
                    (account_id, row["gen"], row["uid"], "legacy", _now()),
                )
                report["cursor"] += 1
        return report
    finally:
        target.close()


def import_triage_cache(db_path: str | Path, source_path: str | Path, *, source_root: str | Path) -> dict[str, Any]:
    del source_root
    source = Path(source_path)
    missing = _source_or_skip(source, "triage_cache")
    if missing:
        return missing
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MigrationError("triage_cache_source_invalid") from exc
    if not isinstance(payload, dict):
        raise MigrationError("triage_cache_source_invalid")
    target = _open_initialized(db_path)
    try:
        report = _report(imported=0, skipped=0, reasons={})
        with storage.transaction(target):
            for message_id, item in payload.items():
                if not isinstance(item, dict):
                    reason = "invalid_triage_record"
                elif not target.execute("SELECT 1 FROM messages WHERE message_id=?", (str(message_id),)).fetchone():
                    reason = "orphan_message_id"
                else:
                    target.execute(
                        "INSERT INTO message_ai(message_id, language, subject_zh, translated_body, summary, key_requests_json, links_json, triage, status, analyzed_at, error_code) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(message_id) DO UPDATE SET language=excluded.language, subject_zh=excluded.subject_zh, translated_body=excluded.translated_body, summary=excluded.summary, key_requests_json=excluded.key_requests_json, links_json=excluded.links_json, triage=excluded.triage, status=excluded.status, analyzed_at=excluded.analyzed_at, error_code=excluded.error_code",
                        (str(message_id), item.get("language"), item.get("subject_zh"), item.get("translated_body"), item.get("summary"), json.dumps(item.get("key_requests", []), ensure_ascii=False), json.dumps(item.get("key_links", []), ensure_ascii=False), item.get("triage"), "ready", item.get("cached_at") or _now(), item.get("analysis_error")),
                    )
                    report["imported"] += 1
                    continue
                report["skipped"] += 1
                report["reasons"][reason] = report["reasons"].get(reason, 0) + 1
        return report
    finally:
        target.close()


def import_p1(db_path: str | Path, *, source_root: str | Path, account_id: str, drafts_path: str | Path | None = None, legacy_state_path: str | Path | None = None, triage_cache_path: str | Path | None = None) -> dict[str, Any]:
    root = Path(source_root).resolve()
    if not root.is_dir():
        raise MigrationError("source_root_missing")
    initialize(db_path)
    drafts = Path(drafts_path) if drafts_path is not None else root / "drafts.db"
    legacy = Path(legacy_state_path) if legacy_state_path is not None else root / "legacy.db"
    cache = Path(triage_cache_path) if triage_cache_path is not None else root / "mail-triage-cache.json"
    return {
        "schema": {"status": "ready", "schema_version": SCHEMA_VERSION},
        "drafts": import_drafts(db_path, drafts, source_root=root),
        "legacy_state": import_legacy_state(db_path, legacy, account_id=account_id),
        "triage_cache": import_triage_cache(db_path, cache, source_root=root),
    }
