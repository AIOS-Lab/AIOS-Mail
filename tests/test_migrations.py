import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import migrations
import storage


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "aios-mail.db"

    def tearDown(self):
        self.temp.cleanup()

    def test_all_contract_tables_exist(self):
        migrations.initialize(self.db_path)
        with storage.connect(self.db_path) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue(set(migrations.CORE_TABLES) <= tables)

    def test_initialize_is_idempotent(self):
        first = migrations.initialize(self.db_path)
        second = migrations.initialize(self.db_path)
        self.assertEqual(first["schema_version"], second["schema_version"])
        self.assertEqual(first["status"], "initialized")
        self.assertEqual(second["status"], "already_initialized")

    def test_drafts_db_import_validates_and_reports_attachment(self):
        source = self.root / "drafts.db"
        with sqlite3.connect(source) as connection:
            connection.execute("CREATE TABLE drafts (draft_id TEXT PRIMARY KEY, to_addr TEXT, cc_addr TEXT, subject TEXT, body TEXT, attachments_json TEXT, reply_to_id TEXT, created_at INTEGER)")
            valid = self.root / "ok.txt"
            valid.write_text("hello", encoding="utf-8")
            digest = hashlib.sha256(valid.read_bytes()).hexdigest()
            connection.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?)", ("dr_1", "a@example.test", "", "Subject", "Body", json.dumps([{"path": str(valid), "filename": "ok.txt", "sha256": digest}]), "", 10))
            connection.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?)", ("dr_2", "b@example.test", "", "Bad", "Body", json.dumps([{"path": str(self.root / "missing.txt"), "filename": "missing.txt"}]), "", 11))
        connection.close()
        report = migrations.import_drafts(self.db_path, source, source_root=self.root)
        self.assertEqual(report["imported"], 2)
        self.assertEqual(report["attachments"]["imported"], 1)
        self.assertEqual(report["attachments"]["skipped"], 1)
        with storage.connect(self.db_path) as connection:
            self.assertEqual(connection.execute("SELECT body_text FROM drafts WHERE draft_id='dr_1'").fetchone()[0], "Body")
            self.assertEqual(connection.execute("SELECT count(*) FROM draft_attachments").fetchone()[0], 1)

    def test_old_state_imports_sent_events_and_cursor_without_secret_fields(self):
        source = self.root / "old.db"
        with sqlite3.connect(source) as connection:
            connection.executescript("""
                CREATE TABLE sent(request_id TEXT PRIMARY KEY, message_id TEXT, recipient TEXT, submission TEXT, dsn_requested INTEGER, created INTEGER);
                CREATE TABLE events(seq INTEGER PRIMARY KEY, inbox_id TEXT, kind TEXT, request_id TEXT, observed INTEGER);
                CREATE TABLE cursor(gen TEXT PRIMARY KEY, uid INTEGER);
            """)
            connection.execute("INSERT INTO sent VALUES ('req_1', '<m1>', 'a@example.test', 'accepted', 1, 20)")
            connection.execute("INSERT INTO events VALUES (1, '1:2', 'inbox', 'req_1', 21)")
            connection.execute("INSERT INTO cursor VALUES ('gen-1', 9)")
        connection.close()
        report = migrations.import_legacy_state(self.db_path, source, account_id="acc_1")
        self.assertEqual(report["sent"], 1)
        self.assertEqual(report["events"], 1)
        self.assertEqual(report["cursor"], 1)
        with storage.connect(self.db_path) as connection:
            self.assertEqual(connection.execute("SELECT status FROM send_attempts").fetchone()[0], "accepted")
            self.assertEqual(connection.execute("SELECT last_uid FROM sync_state").fetchone()[0], 9)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(send_attempts)")}
            self.assertNotIn("password", columns)

    def test_triage_import_only_links_known_messages_and_reports_orphans(self):
        cache = self.root / "cache.json"
        cache.write_text(json.dumps({"known": {"summary": "summary", "triage": "action"}, "orphan": {"summary": "secret body", "body": "full body"}}), encoding="utf-8")
        with storage.connect(self.db_path) as connection:
            connection.execute("INSERT INTO accounts(account_id, email, provider_id, created_at, updated_at) VALUES ('acc_1', 'a@example.test', 'generic', 1, 1)")
            connection.execute("INSERT INTO messages(message_id, account_id, subject, created_at, updated_at) VALUES ('known', 'acc_1', 'Subject', 1, 1)")
        report = migrations.import_triage_cache(self.db_path, cache, source_root=self.root)
        self.assertEqual(report["imported"], 1)
        self.assertEqual(report["skipped"], 1)
        with storage.connect(self.db_path) as connection:
            row = connection.execute("SELECT summary, triage FROM message_ai WHERE message_id='known'").fetchone()
            self.assertEqual(tuple(row), ("summary", "action"))

    def test_missing_sources_are_skipped_and_repeated_import_is_idempotent(self):
        report = migrations.import_p1(self.db_path, source_root=self.root, account_id="acc_1")
        self.assertEqual(report["drafts"]["status"], "skipped")
        self.assertEqual(report["legacy_state"]["status"], "skipped")
        self.assertEqual(report["triage_cache"]["status"], "skipped")
        self.assertEqual(migrations.import_p1(self.db_path, source_root=self.root, account_id="acc_1")["drafts"]["status"], "skipped")

    def test_failed_import_rolls_back(self):
        migrations.initialize(self.db_path)
        bad_source = self.root / "bad.db"
        with sqlite3.connect(bad_source) as connection:
            connection.execute("CREATE TABLE drafts (draft_id TEXT PRIMARY KEY, to_addr TEXT)")
            connection.execute("INSERT INTO drafts VALUES ('dr_bad', 'a@example.test')")
        connection.close()
        with self.assertRaises(migrations.MigrationError):
            migrations.import_drafts(self.db_path, bad_source, source_root=self.root)
        with storage.connect(self.db_path) as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM drafts WHERE draft_id='dr_bad'").fetchone())


if __name__ == "__main__":
    unittest.main()
