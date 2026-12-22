"""Unit tests for core.sync IMAP synchronization."""
from __future__ import annotations

import imaplib
import sys
from email.header import Header
from email.message import EmailMessage
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

import credentials  # noqa: E402
import service  # noqa: E402
import storage  # noqa: E402
import sync  # noqa: E402


def _make_email_bytes(
    *,
    subject: str,
    sender: str,
    to: str,
    body_text: str | None = None,
    body_html: str | None = None,
    message_id: str = "<msg1@example.com>",
    attachment: tuple[str, bytes, str] | None = None,
) -> bytes:
    msg = EmailMessage()
    msg["Subject"] = Header(subject, "utf-8").encode()
    msg["From"] = sender
    msg["To"] = to
    msg["Message-ID"] = message_id
    msg["Date"] = "Tue, 22 Dec 2026 10:00:00 +0800"
    if body_text is not None:
        msg.set_content(body_text, charset="utf-8")
    if body_html is not None:
        if body_text is not None:
            msg.add_alternative(body_html, subtype="html", charset="utf-8")
        else:
            msg.set_content(body_html, subtype="html", charset="utf-8")
    if attachment is not None:
        filename, data, mime = attachment
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return msg.as_bytes()


class FakeIMAP:
    def __init__(self, messages: dict[int, tuple[bytes, bytes]], *, uidvalidity: str = "42", fail_login: bool = False):
        self.messages = messages
        self.uidvalidity = uidvalidity
        self.fail_login = fail_login
        self.logged_out = False

    def login(self, user: str, password: str):
        if self.fail_login:
            raise imaplib.IMAP4.error(b"LOGIN failed")
        return "OK", [b"logged in"]

    def select(self, mailbox: str, readonly: bool = True):
        return "OK", [str(len(self.messages)).encode("ascii")]

    def response(self, code: str):
        if code == "UIDVALIDITY":
            return "UIDVALIDITY", [self.uidvalidity.encode("ascii")]
        return code, [None]

    def uid(self, command: str, *args):
        cmd = command.upper()
        if cmd == "SEARCH":
            uids = " ".join(str(u) for u in sorted(self.messages.keys())).encode("ascii")
            return "OK", [uids]
        if cmd == "FETCH":
            uid = int(args[0])
            flags, raw = self.messages[uid]
            meta = f"{uid} (UID {uid} FLAGS ({flags.decode('ascii')}) RFC822 {{{len(raw)}}})".encode("ascii")
            return "OK", [(meta, raw), b")"]
        raise AssertionError(f"unexpected uid command: {command}")

    def logout(self):
        self.logged_out = True
        return "BYE", [b"logout"]


@pytest.fixture
def conn(tmp_path: Path):
    c = storage.connect(tmp_path / "mail.db")
    c.execute(
        "INSERT INTO accounts(account_id, email, provider_id, display_name, status, created_at, updated_at) "
        "VALUES ('acc_1', 'alice@aliyun.com', 'aliyun_personal', 'Alice', 'new', 1000, 1000)"
    )
    c.commit()
    try:
        yield c
    finally:
        c.close()


def test_sync_missing_credentials_returns_setup_required(conn, monkeypatch):
    monkeypatch.setattr(credentials, "get_secret", lambda account_id, kind: None)
    result = sync.sync_account(conn, "acc_1")
    assert result == {"account_id": "acc_1", "ok": False, "error": "setup_required", "fetched": 0}
    row = conn.execute("SELECT status, last_error_code FROM accounts WHERE account_id='acc_1'").fetchone()
    assert row["status"] == "auth_required"
    assert row["last_error_code"] == "setup_required"


def test_sync_auth_failed_updates_account_status(conn, monkeypatch):
    monkeypatch.setattr(credentials, "get_secret", lambda account_id, kind: "dummy-secret")
    fake = FakeIMAP({}, fail_login=True)
    result = sync.sync_account(conn, "acc_1", imap_factory=lambda h, p: fake)
    assert result == {"account_id": "acc_1", "ok": False, "error": "auth_failed", "fetched": 0}
    row = conn.execute("SELECT status, last_error_code FROM accounts WHERE account_id='acc_1'").fetchone()
    assert row["status"] == "auth_required"
    assert row["last_error_code"] == "auth_failed"
    assert fake.logged_out is True


def test_sync_parses_zh_en_flags_security_attachments_and_is_idempotent(conn, monkeypatch):
    monkeypatch.setattr(credentials, "get_secret", lambda account_id, kind: "dummy-secret")
    raw_security = _make_email_bytes(
        subject="登录验证码通知",
        sender="Security <sec@example.com>",
        to="alice@aliyun.com",
        body_text="您的验证码是 123456，请勿泄露。",
        message_id="<sec@example.com>",
    )
    raw_en_html = _make_email_bytes(
        subject="Weekly Report",
        sender="Bob <bob@example.com>",
        to="alice@aliyun.com",
        body_html="<html><body><style>.x{}</style><script>alert(1)</script><p>Hello <b>world</b></p></body></html>",
        message_id="<bob@example.com>",
        attachment=("report.txt", b"hello report", "text/plain"),
    )
    fake = FakeIMAP(
        {
            10: (b"\\Seen", raw_security),
            11: (b"\\Flagged", raw_en_html),
        },
        uidvalidity="77",
    )

    res1 = sync.sync_account(conn, "acc_1", limit=25, imap_factory=lambda h, p: fake)
    assert res1 == {"account_id": "acc_1", "ok": True, "error": None, "fetched": 2}
    assert fake.logged_out is True

    rows = conn.execute(
        "SELECT remote_uid, subject, body_text, is_read, is_important, category FROM messages ORDER BY remote_uid"
    ).fetchall()
    assert len(rows) == 2
    assert rows[0]["subject"] == "登录验证码通知"
    assert rows[0]["is_read"] == 1
    assert rows[0]["is_important"] == 0
    assert rows[0]["category"] == "security"

    assert rows[1]["subject"] == "Weekly Report"
    assert "Hello world" in rows[1]["body_text"]
    assert "alert(1)" not in rows[1]["body_text"]
    assert rows[1]["is_read"] == 0
    assert rows[1]["is_important"] == 1
    assert rows[1]["category"] == "inbox"

    atts = conn.execute("SELECT filename, size_bytes FROM message_attachments").fetchall()
    assert len(atts) == 1
    assert atts[0]["filename"] == "report.txt"
    assert atts[0]["size_bytes"] == len(b"hello report")

    # Mark UID 11 as read locally, re-sync, verify idempotency and preserved local flag.
    conn.execute("UPDATE messages SET is_read=1 WHERE remote_uid=11")
    conn.commit()
    fake2 = FakeIMAP(
        {
            10: (b"\\Seen", raw_security),
            11: (b"\\Flagged", raw_en_html),
        },
        uidvalidity="77",
    )
    res2 = sync.sync_account(conn, "acc_1", limit=25, imap_factory=lambda h, p: fake2)
    assert res2["ok"] is True
    assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM message_attachments").fetchone()[0] == 1
    assert conn.execute("SELECT is_read FROM messages WHERE remote_uid=11").fetchone()[0] == 1


def test_service_mail_sync_registered(tmp_path: Path, monkeypatch):
    svc = service.MailService(tmp_path / "svc.db")
    try:
        svc.handle("accounts.upsert", {"account_id": "acc_s", "email": "bob@aliyun.com"})
        monkeypatch.setattr(credentials, "get_secret", lambda account_id, kind: None)
        res = svc.handle("mail.sync", {"account_id": "acc_s", "limit": 10})
        assert res["ok"] is False
        assert res["error"] == "setup_required"
    finally:
        svc.close()


class MultiFolderFakeIMAP:
    def __init__(
        self,
        folders: dict[str, dict[int, tuple[bytes, bytes]]],
        list_entries: list[bytes],
        uidvalidities: dict[str, str] | None = None,
    ):
        self.folders = folders
        self.list_entries = list_entries
        self.uidvalidities = uidvalidities or {}
        self.current = "INBOX"
        self.logged_out = False
        self.selected_calls: list[tuple[str, bool]] = []

    def login(self, user: str, password: str):
        return "OK", [b"logged in"]

    def list(self):
        return "OK", self.list_entries

    def select(self, mailbox: str, readonly: bool = True):
        self.selected_calls.append((mailbox, readonly))
        if mailbox not in self.folders:
            return "NO", [b"no such mailbox"]
        self.current = mailbox
        return "OK", [str(len(self.folders[mailbox])).encode("ascii")]

    def response(self, code: str):
        if code == "UIDVALIDITY":
            return "UIDVALIDITY", [self.uidvalidities.get(self.current, "99").encode("ascii")]
        return code, [None]

    def uid(self, command: str, *args):
        cmd = command.upper()
        msgs = self.folders[self.current]
        if cmd == "SEARCH":
            uids = " ".join(str(u) for u in sorted(msgs.keys())).encode("ascii")
            return "OK", [uids]
        if cmd == "FETCH":
            uid = int(args[0])
            flags, raw = msgs[uid]
            meta = f"{uid} (UID {uid} FLAGS ({flags.decode('ascii')}) RFC822 {{{len(raw)}}})".encode("ascii")
            return "OK", [(meta, raw), b")"]
        raise AssertionError(f"unexpected uid command: {command}")

    def logout(self):
        self.logged_out = True
        return "BYE", [b"logout"]


def test_sync_junk_folder_and_classification_rules(conn, monkeypatch):
    monkeypatch.setattr(credentials, "get_secret", lambda account_id, kind: "dummy-secret")
    junk_name = "&V4NXPpCuTvY-"
    raw_order = _make_email_bytes(
        subject="订单发货通知",
        sender="Shop <orders@shop.example>",
        to="alice@aliyun.com",
        body_text="您的订单已发货，请注意账户安全并谨防诈骗。",
        message_id="<order@shop.example>",
    )
    raw_vip_in_junk = _make_email_bytes(
        subject="Important Invoice",
        sender="VIP <vip@partner.example>",
        to="alice@aliyun.com",
        body_text="Please review the attached invoice.",
        message_id="<vip@partner.example>",
    )
    raw_spam = _make_email_bytes(
        subject="Win a prize now",
        sender="Spam <spam@bad.example>",
        to="alice@aliyun.com",
        body_text="Click here to claim.",
        message_id="<spam@bad.example>",
    )
    # Persist a sender rule that overrides the Junk folder default for vip@partner.example.
    conn.execute(
        "INSERT INTO sender_rules(rule_id, account_id, sender_pattern, category, action, priority, enabled, created_at, updated_at) "
        "VALUES ('rule_1', 'acc_1', 'vip@partner.example', 'inbox', 'classify', 100, 1, 1000, 1000)"
    )
    conn.commit()

    fake = MultiFolderFakeIMAP(
        folders={
            "INBOX": {1: (b"", raw_order)},
            junk_name: {
                2: (b"", raw_vip_in_junk),
                3: (b"", raw_spam),
            },
        },
        list_entries=[
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Junk) "/" "&V4NXPpCuTvY-"',
        ],
        uidvalidities={"INBOX": "10", junk_name: "20"},
    )
    res = sync.sync_account(conn, "acc_1", limit=25, imap_factory=lambda h, p: fake)
    assert res == {"account_id": "acc_1", "ok": True, "error": None, "fetched": 3}
    assert ("INBOX", True) in fake.selected_calls
    assert (junk_name, True) in fake.selected_calls

    by_subj = {
        r["subject"]: r["category"]
        for r in conn.execute("SELECT subject, category FROM messages").fetchall()
    }
    assert by_subj["订单发货通知"] == "folded"
    assert by_subj["Important Invoice"] == "inbox"
    assert by_subj["Win a prize now"] == "junk"

    # Re-sync must not overwrite a user's manual classification.
    conn.execute("UPDATE messages SET category='inbox' WHERE subject='Win a prize now'")
    conn.commit()
    res2 = sync.sync_account(conn, "acc_1", limit=25, imap_factory=lambda h, p: fake)
    assert res2["ok"] is True
    cat = conn.execute("SELECT category FROM messages WHERE subject='Win a prize now'").fetchone()[0]
    assert cat == "inbox"
