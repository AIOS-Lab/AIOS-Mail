"""Unit tests for core.scheduler (scheduled jobs & bulk reply batches)."""
from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

CORE_DIR = Path(__file__).resolve().parent.parent / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

import scheduler  # noqa: E402
import storage  # noqa: E402


def _make_draft(conn, draft_id: str = "draft_1") -> str:
    now = int(time.time())
    with storage.transaction(conn):
        conn.execute(
            """
            INSERT INTO drafts (draft_id, subject, body_text, status, created_at, updated_at)
            VALUES (?, 'Test', 'Hello', 'draft', ?, ?)
            """,
            (draft_id, now, now),
        )
    return draft_id


def test_scheduled_job_lifecycle_and_recovery(tmp_path: Path) -> None:
    db = tmp_path / "mail.db"
    conn = storage.connect(db)
    try:
        _make_draft(conn, "d1")
        _make_draft(conn, "d2")

        job1 = scheduler.create_scheduled_job(conn, "d1", "2026-12-25T08:00:00Z", timezone="Asia/Shanghai")
        job2 = scheduler.create_scheduled_job(conn, "d2", datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc))
        assert job1["status"] == "scheduled"
        assert job1["timezone"] == "Asia/Shanghai"
        assert job1["attempt_count"] == 0
        assert job1["send_at_utc"] == int(datetime(2026, 12, 25, 8, 0, tzinfo=timezone.utc).timestamp())
        assert job2["send_at_utc"] < job1["send_at_utc"]
    finally:
        conn.close()

    # Reopen DB to verify persistence/recovery across restarts
    conn = storage.connect(db)
    try:
        jobs = scheduler.list_scheduled_jobs(conn)
        assert [j["draft_id"] for j in jobs] == ["d2", "d1"]

        due = scheduler.list_due_jobs(conn, now_utc="2026-12-24T12:00:00Z")
        assert [j["draft_id"] for j in due] == ["d2"]

        updated = scheduler.update_scheduled_job(
            conn, job1["job_id"], send_at_utc="2026-12-24T10:00:00Z", timezone="UTC"
        )
        assert updated["timezone"] == "UTC"
        due_after = scheduler.list_due_jobs(conn, now_utc="2026-12-24T12:00:00Z")
        assert [j["draft_id"] for j in due_after] == ["d1", "d2"]

        cancelled = scheduler.cancel_scheduled_job(conn, job1["job_id"])
        assert cancelled["status"] == "cancelled"
        assert [j["draft_id"] for j in scheduler.list_scheduled_jobs(conn, status="scheduled")] == ["d2"]

        with pytest.raises(ValueError):
            scheduler.update_scheduled_job(conn, job1["job_id"], timezone="UTC")
    finally:
        conn.close()


def test_bulk_batch_inspection_and_item_updates(tmp_path: Path) -> None:
    db = tmp_path / "mail.db"
    conn = storage.connect(db)
    try:
        _make_draft(conn, "d1")
        _make_draft(conn, "d2")

        batch = scheduler.create_bulk_batch(
            conn,
            "Follow-up batch",
            [{"draft_id": "d1"}, {"draft_id": "d2"}],
            rate_limit_per_min=5,
        )
        assert batch["title"] == "Follow-up batch"
        assert batch["status"] == "pending_inspection"
        assert batch["requires_inspection"] == 1
        assert batch["rate_limit_per_min"] == 5
        assert len(batch["items"]) == 2
        assert all(it["status"] == "pending_inspection" for it in batch["items"])

        listed = scheduler.list_bulk_batches(conn)
        assert len(listed) == 1
        assert listed[0]["batch_id"] == batch["batch_id"]

        approved = scheduler.approve_bulk_batch(conn, batch["batch_id"])
        assert approved["status"] == "queued"
        assert approved["requires_inspection"] == 0
        assert approved["inspected_at"] is not None
        assert all(it["status"] == "queued" for it in approved["items"])

        first_item = approved["items"][0]["item_id"]
        second_item = approved["items"][1]["item_id"]

        sent_item = scheduler.update_bulk_item_status(conn, first_item, "sent")
        assert sent_item["status"] == "sent"
        assert sent_item["sent_at"] is not None

        failed_item = scheduler.update_bulk_item_status(conn, second_item, "failed", error_code="smtp_timeout")
        assert failed_item["status"] == "failed"
        assert failed_item["last_error"] == "smtp_timeout"

        cancelled = scheduler.cancel_bulk_batch(conn, batch["batch_id"])
        assert cancelled["status"] == "cancelled"
        statuses = {it["item_id"]: it["status"] for it in cancelled["items"]}
        assert statuses[first_item] == "sent"
        assert statuses[second_item] == "cancelled"
    finally:
        conn.close()
