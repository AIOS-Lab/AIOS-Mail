"""Scheduled send jobs and personalized bulk reply management (P3 / V1.5).

Reuses the `scheduled_jobs`, `bulk_batches`, and `bulk_items` tables defined
in `core/migrations.py`.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Any

import storage


def _now_utc() -> int:
    return int(time.time())


def _normalize_utc_ts(value: int | float | str | datetime) -> int:
    if isinstance(value, bool):
        raise ValueError("send_at_utc must be a timestamp, datetime, or ISO 8601 string")
    if isinstance(value, (int, float)):
        ts = int(value)
    elif isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=dt_timezone.utc)
        ts = int(dt.astimezone(dt_timezone.utc).timestamp())
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_timezone.utc)
        ts = int(dt.astimezone(dt_timezone.utc).timestamp())
    else:
        raise ValueError("send_at_utc must be a timestamp, datetime, or ISO 8601 string")
    if ts <= 0:
        raise ValueError("send_at_utc must be a positive UTC Unix timestamp")
    return ts


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def _decode_batch(row: sqlite3.Row, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data = dict(row)
    raw = data.get("source_query_json")
    try:
        parsed = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    data["source_query"] = parsed
    data["title"] = parsed.get("title", "")
    if items is not None:
        data["items"] = items
    return data


# ---------------------------------------------------------------------------
# Scheduled send jobs (scheduled_jobs)
# ---------------------------------------------------------------------------

def create_scheduled_job(
    conn: sqlite3.Connection,
    draft_id: str,
    send_at_utc: int | float | str | datetime,
    timezone: str = "UTC",
    *,
    job_id: str | None = None,
) -> dict[str, Any]:
    ts = _normalize_utc_ts(send_at_utc)
    now = _now_utc()
    jid = job_id or f"job_{uuid.uuid4().hex}"
    tz = (timezone or "UTC").strip() or "UTC"
    with storage.transaction(conn):
        conn.execute(
            """
            INSERT INTO scheduled_jobs (
                job_id, draft_id, send_at_utc, timezone, status,
                last_error, attempt_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'scheduled', NULL, 0, ?, ?)
            """,
            (jid, draft_id, ts, tz, now, now),
        )
    row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (jid,)).fetchone()
    return _row_to_dict(row)


def list_scheduled_jobs(
    conn: sqlite3.Connection,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        rows = conn.execute(
            "SELECT * FROM scheduled_jobs WHERE status = ? ORDER BY send_at_utc ASC, created_at ASC",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM scheduled_jobs ORDER BY send_at_utc ASC, created_at ASC"
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def update_scheduled_job(
    conn: sqlite3.Connection,
    job_id: str,
    send_at_utc: int | float | str | datetime | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if existing is None:
        raise KeyError(f"scheduled job not found: {job_id}")
    if existing["status"] in ("cancelled", "sent"):
        raise ValueError(f"cannot update scheduled job in status: {existing['status']}")

    new_ts = _normalize_utc_ts(send_at_utc) if send_at_utc is not None else existing["send_at_utc"]
    new_tz = ((timezone or "UTC").strip() or "UTC") if timezone is not None else existing["timezone"]
    now = _now_utc()
    with storage.transaction(conn):
        conn.execute(
            "UPDATE scheduled_jobs SET send_at_utc = ?, timezone = ?, updated_at = ? WHERE job_id = ?",
            (new_ts, new_tz, now, job_id),
        )
    row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_dict(row)


def cancel_scheduled_job(conn: sqlite3.Connection, job_id: str) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if existing is None:
        raise KeyError(f"scheduled job not found: {job_id}")
    now = _now_utc()
    with storage.transaction(conn):
        conn.execute(
            "UPDATE scheduled_jobs SET status = 'cancelled', updated_at = ? WHERE job_id = ?",
            (now, job_id),
        )
    row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_dict(row)


def list_due_jobs(
    conn: sqlite3.Connection,
    now_utc: int | float | str | datetime | None = None,
) -> list[dict[str, Any]]:
    cutoff = _now_utc() if now_utc is None else _normalize_utc_ts(now_utc)
    rows = conn.execute(
        """
        SELECT * FROM scheduled_jobs
        WHERE status = 'scheduled' AND send_at_utc <= ?
        ORDER BY send_at_utc ASC, created_at ASC
        """,
        (cutoff,),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Personalized bulk replies (bulk_batches + bulk_items)
# ---------------------------------------------------------------------------

def create_bulk_batch(
    conn: sqlite3.Connection,
    title: str,
    items: list[dict[str, Any]],
    rate_limit_per_min: int = 10,
    *,
    source_query: dict[str, Any] | None = None,
    batch_id: str | None = None,
) -> dict[str, Any]:
    if rate_limit_per_min < 1:
        raise ValueError("rate_limit_per_min must be >= 1")
    now = _now_utc()
    bid = batch_id or f"bulk_{uuid.uuid4().hex}"
    meta = dict(source_query) if source_query else {}
    meta["title"] = title
    meta_json = json.dumps(meta, ensure_ascii=False)

    with storage.transaction(conn):
        conn.execute(
            """
            INSERT INTO bulk_batches (
                batch_id, source_query_json, rate_limit_per_min, status,
                requires_inspection, inspected_by, inspected_at, created_at, updated_at
            ) VALUES (?, ?, ?, 'pending_inspection', 1, NULL, NULL, ?, ?)
            """,
            (bid, meta_json, int(rate_limit_per_min), now, now),
        )
        for position, item in enumerate(items):
            item_id = item.get("item_id") or f"bitem_{uuid.uuid4().hex}"
            conn.execute(
                """
                INSERT INTO bulk_items (
                    item_id, batch_id, message_id, draft_id, position,
                    status, last_error, sent_at
                ) VALUES (?, ?, ?, ?, ?, 'pending_inspection', NULL, NULL)
                """,
                (item_id, bid, item.get("message_id"), item.get("draft_id"), position),
            )

    return get_bulk_batch(conn, bid)


def list_bulk_batches(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM bulk_batches ORDER BY created_at DESC, rowid DESC"
    ).fetchall()
    return [_decode_batch(r) for r in rows]


def get_bulk_batch(conn: sqlite3.Connection, batch_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM bulk_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if row is None:
        raise KeyError(f"bulk batch not found: {batch_id}")
    item_rows = conn.execute(
        "SELECT * FROM bulk_items WHERE batch_id = ? ORDER BY position ASC",
        (batch_id,),
    ).fetchall()
    return _decode_batch(row, [_row_to_dict(r) for r in item_rows])


def approve_bulk_batch(
    conn: sqlite3.Connection,
    batch_id: str,
    *,
    inspected_by: str = "user",
) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM bulk_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if existing is None:
        raise KeyError(f"bulk batch not found: {batch_id}")
    if existing["status"] != "pending_inspection":
        raise ValueError(f"cannot approve bulk batch in status: {existing['status']}")
    now = _now_utc()
    with storage.transaction(conn):
        conn.execute(
            """
            UPDATE bulk_batches
            SET status = 'queued', requires_inspection = 0,
                inspected_by = ?, inspected_at = ?, updated_at = ?
            WHERE batch_id = ?
            """,
            (inspected_by, now, now, batch_id),
        )
        conn.execute(
            """
            UPDATE bulk_items
            SET status = 'queued'
            WHERE batch_id = ? AND status = 'pending_inspection'
            """,
            (batch_id,),
        )
    return get_bulk_batch(conn, batch_id)


def cancel_bulk_batch(conn: sqlite3.Connection, batch_id: str) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM bulk_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if existing is None:
        raise KeyError(f"bulk batch not found: {batch_id}")
    now = _now_utc()
    with storage.transaction(conn):
        conn.execute(
            "UPDATE bulk_batches SET status = 'cancelled', updated_at = ? WHERE batch_id = ?",
            (now, batch_id),
        )
        conn.execute(
            "UPDATE bulk_items SET status = 'cancelled' WHERE batch_id = ? AND status != 'sent'",
            (batch_id,),
        )
    return get_bulk_batch(conn, batch_id)


def update_bulk_item_status(
    conn: sqlite3.Connection,
    item_id: str,
    status: str,
    error_code: str | None = None,
) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM bulk_items WHERE item_id = ?", (item_id,)).fetchone()
    if existing is None:
        raise KeyError(f"bulk item not found: {item_id}")
    sent_at = _now_utc() if status == "sent" else existing["sent_at"]
    with storage.transaction(conn):
        conn.execute(
            """
            UPDATE bulk_items
            SET status = ?, last_error = ?, sent_at = ?
            WHERE item_id = ?
            """,
            (status, error_code, sent_at, item_id),
        )
    row = conn.execute("SELECT * FROM bulk_items WHERE item_id = ?", (item_id,)).fetchone()
    return _row_to_dict(row)
