import unittest
from unittest.mock import patch
from inbox_view import view, local_ownership
import sqlite3
from types import SimpleNamespace


class DesktopInbox(unittest.TestCase):
    def test_listing(self):
        rows = [{"id": f"4:{uid}"} for uid in range(16, 0, -1)]
        with patch("inbox_view.listing", return_value={"messages":rows}) as listing:
            page = view(None, "", True, 17)
            self.assertTrue(page["more"])
            self.assertEqual(len(page["messages"]),15)
            args = listing.call_args.args[1]
            self.assertTrue(args.unread)
            self.assertEqual(args.before_uid,17)

    def test_preview_is_text_only(self):
        msg = {"html": '<head><style>hidden</style></head><body><img src="https://example.org/">'
                       '<script>alert(1)</script><p>你好 &amp; hello</p></body>',
               "attachments":[{"name":"附件.pdf"}]}
        with patch("inbox_view.read",return_value=msg):
            data=view(None,"1:1",False,0)
            self.assertEqual(data["body"],"你好 & hello")
            self.assertEqual(data["attachments"],["附件.pdf"])
            self.assertNotIn("html",data)
            msg["plain"]="x"*120001
            self.assertTrue(view(None,"1:1",False,0)["truncated"])


class LocalOwnership(unittest.TestCase):
    def test_actual_connection_and_safe_metadata(self):
        db = sqlite3.connect(":memory:")
        payload = {"ok": True, "seq": 9, "tasks": [{
            "task_id": "t1", "owner": "codex:session", "status": "active",
            "claimed_at": 123, "updated_at": 124, "inbox_ids": ["1:2"],
            "context": {"private": "secret"}, "progress": "private", "version": 2}]}
        def snapshot(connection):
            self.assertIs(connection, db)
            connection.execute("SELECT 1")
            return payload
        with patch("agent_mail.database", return_value=db), patch.dict(
                "sys.modules", {"nexus": SimpleNamespace(snapshot=snapshot)}):
            result = local_ownership()
        self.assertEqual(result["seq"], 9)
        self.assertEqual(result["tasks"][0]["owner"], "codex:session")
        self.assertEqual(result["tasks"][0]["inbox_ids"], ["1:2"])
        self.assertNotIn("context", result["tasks"][0])
        self.assertNotIn("progress", result["tasks"][0])
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_snapshot_failure_not_reported_as_empty(self):
        db = sqlite3.connect(":memory:")
        with patch("agent_mail.database", return_value=db), patch.dict(
                "sys.modules", {"nexus": SimpleNamespace(snapshot=lambda _: {"ok": False})}):
            self.assertEqual(local_ownership(), {"ok": False, "error": "nexus_unavailable"})
