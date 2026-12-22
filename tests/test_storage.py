import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import storage


class StorageTests(unittest.TestCase):
    def test_data_directory_prefers_environment_and_explicit_path(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"AGENT_MAIL_HOME": directory}):
                self.assertEqual(storage.data_directory(), Path(directory))
            explicit = Path(directory) / "custom.db"
            self.assertEqual(storage.database_path(explicit), explicit)

    def test_connection_applies_sqlite_pragmas_and_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "aios-mail.db"
            with storage.connect(db_path) as connection:
                self.assertIsInstance(connection.row_factory, type(sqlite3.Row))
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertGreater(connection.execute("PRAGMA busy_timeout").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], "1")

    def test_transaction_rolls_back_on_exception(self):
        with tempfile.TemporaryDirectory() as directory:
            with storage.connect(Path(directory) / "db.sqlite") as connection:
                with self.assertRaises(RuntimeError):
                    with storage.transaction(connection):
                        connection.execute("INSERT INTO app_settings VALUES ('x', '{}', 1)")
                        raise RuntimeError("rollback")
                self.assertIsNone(connection.execute("SELECT 1 FROM app_settings WHERE key='x'").fetchone())

    def test_foreign_key_and_unique_constraints_are_enforced(self):
        with tempfile.TemporaryDirectory() as directory:
            with storage.connect(Path(directory) / "db.sqlite") as connection:
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("INSERT INTO sync_state(account_id, updated_at) VALUES ('missing', 1)")
                connection.execute("INSERT INTO accounts(account_id, email, provider_id, created_at, updated_at) VALUES ('a', 'a@example.test', 'generic', 1, 1)")
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("INSERT INTO accounts(account_id, email, provider_id, created_at, updated_at) VALUES ('b', 'a@example.test', 'generic', 1, 1)")


if __name__ == "__main__":
    unittest.main()
