import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import storage
from service import MailService, ServiceError


class CoreServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "aios-mail.db"
        self.service = MailService(self.db_path)
        now = int(time.time())
        with storage.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO accounts(account_id, email, provider_id, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                ("acc_1", "owner@example.test", "generic", "ready", now, now),
            )
            db.execute(
                "INSERT INTO messages(message_id, account_id, sender_name, sender_address, recipients_json, subject, received_at, body_text, body_html_sanitized, snippet, is_read, is_important, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("msg_1", "acc_1", "Sender", "sender@example.test", "[\"owner@example.test\"]", "Hello", now, "safe body", "<p>safe body</p>", "safe body", 0, 0, now, now),
            )
            db.execute(
                "INSERT INTO message_attachments(attachment_id, message_id, remote_index, filename, content_type, size_bytes, content_hash, created_at) VALUES (?,?,?,?,?,?,?,?)",
                ("att_1", "msg_1", 0, "note.txt", "text/plain", 12, "hash", now),
            )

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def test_ping_and_status_report_local_database(self):
        self.assertEqual(self.service.handle("core.ping", {}), {"status": "ready"})
        status = self.service.handle("mail.status", {})
        self.assertEqual(status["accounts"][0]["account_id"], "acc_1")
        self.assertEqual(status["accounts"][0]["unread_count"], 1)

    def test_list_and_read_apply_filters_and_return_safe_message_data(self):
        listed = self.service.handle("mail.list", {"sender": "sender@example", "subject": "Hell", "unread": True, "limit": 10, "offset": 0})
        self.assertEqual([row["message_id"] for row in listed["messages"]], ["msg_1"])
        read = self.service.handle("mail.read", {"message_id": "msg_1"})
        self.assertEqual(read["body_text"], "safe body")
        self.assertNotIn("body_html", read)
        self.assertEqual(read["attachments"][0]["filename"], "note.txt")

    def test_mark_read_and_set_important_update_message_state(self):
        self.assertEqual(self.service.handle("mail.mark_read", {"message_id": "msg_1", "read": True})["is_read"], True)
        self.assertEqual(self.service.handle("mail.set_important", {"message_id": "msg_1", "important": True})["is_important"], True)
        row = self.service.handle("mail.read", {"message_id": "msg_1"})
        self.assertTrue(row["is_read"])
        self.assertTrue(row["is_important"])

    def test_mail_classify_and_always_apply_rule(self):
        res = self.service.handle("mail.classify", {"message_id": "msg_1", "category": "folded"})
        self.assertEqual(res, {
            "message_id": "msg_1",
            "category": "folded",
            "rule_saved": False,
            "sender_address": "sender@example.test",
        })
        rules_count = self.service.connection.execute("SELECT count(*) FROM sender_rules").fetchone()[0]
        self.assertEqual(rules_count, 0)

        res2 = self.service.handle("mail.classify", {"message_id": "msg_1", "category": "junk", "always_apply": True})
        self.assertEqual(res2["category"], "junk")
        self.assertTrue(res2["rule_saved"])
        rule = self.service.connection.execute(
            "SELECT sender_pattern, category, enabled FROM sender_rules WHERE account_id='acc_1'"
        ).fetchone()
        self.assertEqual(rule["sender_pattern"], "sender@example.test")
        self.assertEqual(rule["category"], "junk")
        self.assertEqual(rule["enabled"], 1)

        with self.assertRaises(ServiceError) as bad_cat:
            self.service.handle("mail.classify", {"message_id": "msg_1", "category": "unknown"})
        self.assertEqual(bad_cat.exception.code, "invalid_category")

    def test_draft_lifecycle_and_attachment_metadata(self):
        attachment = self.root / "hello.txt"
        attachment.write_text("hello", encoding="utf-8")
        created = self.service.handle("mail.draft.create", {
            "account_id": "acc_1", "to": ["to@example.test"], "subject": "Draft", "body": "body",
            "request_id": "draft-request-1", "attachments": [str(attachment)],
        })
        self.assertEqual(created["status"], "draft")
        self.assertEqual(created["attachments"][0]["sha256"], hashlib.sha256(b"hello").hexdigest())
        listed = self.service.handle("mail.draft.list", {})
        self.assertEqual(listed["drafts"][0]["draft_id"], created["draft_id"])
        read = self.service.handle("mail.draft.read", {"draft_id": created["draft_id"]})
        self.assertEqual(read["body_text"], "body")
        updated = self.service.handle("mail.draft.update", {"draft_id": created["draft_id"], "subject": "Updated", "body": "changed"})
        self.assertEqual(updated["subject"], "Updated")
        self.assertEqual(self.service.handle("mail.draft.read", {"draft_id": created["draft_id"]})["body_text"], "changed")
        with self.assertRaises(ServiceError) as duplicate:
            self.service.handle("mail.draft.create", {"to": ["to@example.test"], "subject": "Again", "body": "x", "request_id": "draft-request-1"})
        self.assertEqual(duplicate.exception.code, "duplicate_request_id")

    def test_attachment_validation_rejects_missing_file(self):
        with self.assertRaises(ServiceError) as error:
            self.service.handle("mail.draft.create", {"to": ["to@example.test"], "subject": "Draft", "body": "body", "attachments": [str(self.root / "missing")]})
        self.assertEqual(error.exception.code, "attachment_missing")

    def test_send_requires_confirmation_and_existing_draft(self):
        with self.assertRaises(ServiceError) as unconfirmed:
            self.service.handle("mail.send_draft", {"draft_id": "missing", "confirmed": False, "request_id": "send-1"})
        self.assertEqual(unconfirmed.exception.code, "confirmation_required")
        with self.assertRaises(ServiceError) as missing:
            self.service.handle("mail.send_draft", {"draft_id": "missing", "confirmed": True, "request_id": "send-1"})
        self.assertEqual(missing.exception.code, "draft_missing")
        self.assertEqual(self.service.handle("core.cancel", {"task_id": "missing"})["status"], "cancelled")
        self.assertEqual(self.service.handle("mail.task_status", {"request_id": "send-1"})["status"], "unknown")

    def test_unknown_command_and_bad_arguments_are_structured_errors(self):
        with self.assertRaises(ServiceError) as unknown:
            self.service.handle("mail.nope", {})
        self.assertEqual(unknown.exception.code, "unknown_command")
        with self.assertRaises(ServiceError) as bad:
            self.service.handle("mail.list", {"limit": 0})
        self.assertEqual(bad.exception.code, "invalid_limit")

    def test_settings_get_and_set_persist_and_reject_credentials(self):
        saved = self.service.handle("settings.set", {"values": {"theme": "dark", "page_size": 50}})
        self.assertEqual(saved["settings"], {"theme": "dark", "page_size": 50})
        self.service.handle("settings.set", {"key": "language", "value": "zh-CN"})
        subset = self.service.handle("settings.get", {"keys": ["theme", "language"]})
        self.assertEqual(subset["settings"], {"theme": "dark", "language": "zh-CN"})
        all_settings = self.service.handle("settings.get", {})
        self.assertEqual(all_settings["settings"]["page_size"], 50)
        for bad_key in ("smtp_password", "api_key", "oauth_token", "client_secret", "auth_code"):
            with self.assertRaises(ServiceError) as error:
                self.service.handle("settings.set", {"key": bad_key, "value": "nope"})
            self.assertEqual(error.exception.code, "credential_forbidden")

    def test_accounts_upsert_and_delete_metadata_only(self):
        created = self.service.handle("accounts.upsert", {"email": "Alice@Gmail.com", "display_name": "Alice"})
        account = created["account"]
        self.assertEqual(account["email"], "alice@gmail.com")
        self.assertEqual(account["display_name"], "Alice")
        self.assertEqual(account["provider_id"], "gmail")
        again = self.service.handle("accounts.upsert", {"email": "Alice@Gmail.com", "display_name": "Alice Updated"})
        self.assertEqual(again["account"]["account_id"], account["account_id"])
        self.assertEqual(again["account"]["display_name"], "Alice Updated")
        with self.assertRaises(ServiceError) as forbidden:
            self.service.handle("accounts.upsert", {"email": "bob@example.test", "password": "secret"})
        self.assertEqual(forbidden.exception.code, "credential_forbidden")
        deleted = self.service.handle("accounts.delete", {"account_id": account["account_id"]})
        self.assertEqual(deleted, {"deleted": True, "account_id": account["account_id"]})
        with self.assertRaises(ServiceError) as missing:
            self.service.handle("accounts.delete", {"account_id": account["account_id"]})
        self.assertEqual(missing.exception.code, "account_missing")

    def test_provider_detect_reuses_presets(self):
        matched = self.service.handle("provider.detect", {"email": "user@gmail.com"})
        self.assertTrue(matched["matched"])
        self.assertEqual(matched["provider"]["id"], "gmail")
        unknown = self.service.handle("provider.detect", {"email": "user@unknown.invalid"})
        self.assertFalse(unknown["matched"])
        self.assertEqual(unknown["status"], "unknown")

    def test_mcp_targets_lists_supported_hosts(self):
        result = self.service.handle("mcp.targets", {})
        names = [item["name"] for item in result["targets"]]
        for expected in ("codex", "claude_code", "cursor", "workbuddy", "antigravity"):
            self.assertIn(expected, names)

    def test_mcp_install_writes_to_temp_config_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "mcp.json"
            config_path.write_text(json.dumps({"mcpServers": {"existing": {"command": "echo"}}}), encoding="utf-8")
            result = self.service.handle("mcp.install", {"target": "cursor", "config_path": str(config_path)})
            self.assertEqual(result["target"], "cursor")
            self.assertEqual(result["config_path"], str(config_path))
            self.assertIsNotNone(result["backup_path"])
            self.assertTrue(Path(result["backup_path"]).exists())
            data = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertIn("existing", data["mcpServers"])
            entry = data["mcpServers"]["aios-mail"]
            self.assertEqual(entry["args"][0], "-B")
            self.assertTrue(entry["args"][1].endswith("server.py"))

    def test_mcp_install_rejects_invalid_target_and_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "mcp.json"
            with self.assertRaises(ServiceError) as bad_target:
                self.service.handle("mcp.install", {"target": "unknown_host", "config_path": str(config_path)})
            self.assertEqual(bad_target.exception.code, "invalid_mcp_config")
            with self.assertRaises(ServiceError) as bad_args:
                self.service.handle("mcp.install", {"target": "cursor", "config_path": str(config_path), "args": [123]})
            self.assertEqual(bad_args.exception.code, "invalid_args")

    def test_credentials_backend_returns_safe_metadata_only(self):
        session = self.service.handle("credentials.backend", {"session_only": True})
        self.assertEqual(session, {"backend": "memory"})
        default = self.service.handle("credentials.backend", {})
        self.assertIn(default["backend"], ("keyring", "windows_cred", "memory"))
        with self.assertRaises(ServiceError) as bad:
            self.service.handle("credentials.backend", {"session_only": "yes"})
        self.assertEqual(bad.exception.code, "invalid_session_only")

    def test_screening_run_and_export(self):
        result = self.service.handle("screening.run", {"keywords": ["safe", "missing"], "account_id": "acc_1", "limit": 10})
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["message_id"], "msg_1")
        self.assertEqual(row["matched_keywords"], ["safe"])
        export_path = self.root / "screening.md"
        exported = self.service.handle("screening.export", {"rows": result["rows"], "output_path": str(export_path), "fmt": "md"})
        self.assertEqual(exported["format"], "md")
        self.assertEqual(exported["row_count"], 1)
        self.assertTrue(export_path.exists())
        self.assertIn("msg_1", export_path.read_text(encoding="utf-8"))

    def test_schedule_lifecycle_via_service(self):
        draft = self.service.handle("mail.draft.create", {"account_id": "acc_1", "to": ["to@example.test"], "subject": "Later", "body": "send later"})
        created = self.service.handle("schedule.create", {"draft_id": draft["draft_id"], "send_at_utc": 1700000000, "timezone": "Asia/Shanghai"})
        job_id = created["job_id"]
        self.assertEqual(created["status"], "scheduled")
        listed = self.service.handle("schedule.list", {"status": "scheduled"})
        self.assertEqual([j["job_id"] for j in listed["jobs"]], [job_id])
        updated = self.service.handle("schedule.update", {"job_id": job_id, "send_at_utc": 1700000500})
        self.assertEqual(updated["send_at_utc"], 1700000500)
        due = self.service.handle("schedule.due", {"now_utc": 1700000600})
        self.assertEqual([j["job_id"] for j in due["jobs"]], [job_id])
        cancelled = self.service.handle("schedule.cancel", {"job_id": job_id})
        self.assertEqual(cancelled["status"], "cancelled")
        with self.assertRaises(ServiceError) as missing:
            self.service.handle("schedule.cancel", {"job_id": "missing_job"})
        self.assertEqual(missing.exception.code, "job_missing")

    def test_bulk_lifecycle_via_service(self):
        draft = self.service.handle("mail.draft.create", {"account_id": "acc_1", "to": ["to@example.test"], "subject": "Bulk", "body": "bulk body"})
        created = self.service.handle("bulk.create", {"title": "Follow-up", "items": [{"message_id": "msg_1", "draft_id": draft["draft_id"]}], "rate_limit_per_min": 5})
        batch_id = created["batch_id"]
        item_id = created["items"][0]["item_id"]
        self.assertEqual(created["status"], "pending_inspection")
        self.assertEqual(len(self.service.handle("bulk.list", {})["batches"]), 1)
        fetched = self.service.handle("bulk.get", {"batch_id": batch_id})
        self.assertEqual(fetched["title"], "Follow-up")
        approved = self.service.handle("bulk.approve", {"batch_id": batch_id, "inspected_by": "qa"})
        self.assertEqual(approved["status"], "queued")
        item_updated = self.service.handle("bulk.item_status", {"item_id": item_id, "status": "sent"})
        self.assertEqual(item_updated["status"], "sent")
        cancelled = self.service.handle("bulk.cancel", {"batch_id": batch_id})
        self.assertEqual(cancelled["status"], "cancelled")
        with self.assertRaises(ServiceError) as missing:
            self.service.handle("bulk.get", {"batch_id": "missing_batch"})
        self.assertEqual(missing.exception.code, "batch_missing")

    def test_knowledge_and_playbooks_via_service(self):
        imported = self.service.handle("knowledge.import", {"path_or_text": "Refund policy allows returns within 30 days.", "title": "FAQ"})
        doc_id = imported["doc_id"]
        self.assertEqual(imported["status"], "imported")
        docs = self.service.handle("knowledge.list", {})["documents"]
        self.assertEqual([d["doc_id"] for d in docs], [doc_id])
        search = self.service.handle("knowledge.search", {"query": "refund", "limit": 3})
        self.assertEqual(len(search["results"]), 1)
        self.assertEqual(search["results"][0]["doc_id"], doc_id)
        deleted = self.service.handle("knowledge.delete", {"doc_id": doc_id})
        self.assertTrue(deleted["deleted"])
        playbooks = self.service.handle("playbook.list", {})["playbooks"]
        self.assertEqual(len(playbooks), 5)
        pb = self.service.handle("playbook.get", {"playbook_id": "hr_recruiting"})
        self.assertEqual(pb["id"], "hr_recruiting")
        with self.assertRaises(ServiceError) as missing:
            self.service.handle("playbook.get", {"playbook_id": "nope"})
        self.assertEqual(missing.exception.code, "playbook_missing")

    def test_accounts_connect_and_test_with_mocked_imap(self):
        from unittest import mock
        import imaplib

        fake_client = mock.MagicMock()
        fake_client.login.return_value = ("OK", [b"logged in"])
        fake_client.select.return_value = ("OK", [b"1"])
        fake_client.logout.return_value = ("BYE", [b"ok"])

        with mock.patch("service.imaplib.IMAP4_SSL", return_value=fake_client), \
             mock.patch("service.credentials.set_secret") as mock_set, \
             mock.patch("service.credentials.storage_backend", return_value="memory"), \
             mock.patch("service.credentials.get_secret", return_value="fake-auth-code"):
            res = self.service.handle("accounts.connect", {
                "email": "NewUser@Gmail.com",
                "password": "fake-auth-code",
                "display_name": "New User",
                "save_credential": False,
            })
            self.assertEqual(res["account"]["email"], "newuser@gmail.com")
            self.assertEqual(res["account"]["status"], "ready")
            self.assertEqual(res["credential_backend"], "memory")
            mock_set.assert_called_once()
            # Ensure password never appears in accounts table
            db_dump = str(self.service.connection.execute("SELECT * FROM accounts").fetchall())
            self.assertNotIn("fake-auth-code", db_dump)

            test_res = self.service.handle("accounts.test", {"account_id": res["account"]["account_id"]})
            self.assertEqual(test_res, {"ok": True, "error": None})

        # Auth failure returns sanitized auth_failed
        bad_client = mock.MagicMock()
        bad_client.login.side_effect = imaplib.IMAP4.error("bad creds")
        with mock.patch("service.imaplib.IMAP4_SSL", return_value=bad_client):
            with self.assertRaises(ServiceError) as err:
                self.service.handle("accounts.connect", {
                    "email": "fail@gmail.com",
                    "password": "wrong",
                })
            self.assertEqual(err.exception.code, "auth_failed")

    def test_ai_config_and_translate_with_mocked_http(self):
        from unittest import mock

        store: dict[tuple[str, str], str] = {}

        def fake_set(acc, kind, val, session_only=False):
            store[(acc, kind)] = val
            return f"memory://AIOS-Mail:{acc}:{kind}"

        def fake_get(acc, kind, session_only=False):
            return store.get((acc, kind))

        with mock.patch("service.credentials.set_secret", side_effect=fake_set), \
             mock.patch("service.credentials.get_secret", side_effect=fake_get), \
             mock.patch("service.credentials.storage_backend", return_value="memory"):
            # Initially not configured
            with self.assertRaises(ServiceError) as err:
                self.service.handle("mail.translate", {"message_id": "msg_1"})
            self.assertEqual(err.exception.code, "ai_not_configured")

            cfg = self.service.handle("ai.config_set", {
                "base_url": "https://api.example.test/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-test-secret-key",
            })
            self.assertTrue(cfg["has_api_key"])
            self.assertNotIn("api_key", cfg)

            got = self.service.handle("ai.config_get", {})
            self.assertEqual(got, {
                "base_url": "https://api.example.test/v1",
                "model": "gpt-4o-mini",
                "has_api_key": True,
            })
            # Verify api_key is never stored in SQLite app_settings
            rows = self.service.connection.execute("SELECT key, value_json FROM app_settings").fetchall()
            for r in rows:
                self.assertNotIn("sk-test-secret-key", r["value_json"])

            fake_resp_body = json.dumps({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "translated_subject": "你好",
                            "translated_body": "安全正文",
                            "summary": "简短要点",
                        }, ensure_ascii=False)
                    }
                }]
            }).encode("utf-8")

            fake_http_resp = mock.MagicMock()
            fake_http_resp.read.return_value = fake_resp_body
            fake_http_resp.__enter__.return_value = fake_http_resp

            with mock.patch("service.urllib.request.urlopen", return_value=fake_http_resp):
                test_res = self.service.handle("ai.test", {})
                self.assertEqual(test_res, {"ok": True, "error": None})

                tr = self.service.handle("mail.translate", {"message_id": "msg_1"})
                self.assertEqual(tr["translated_subject"], "你好")
                self.assertEqual(tr["translated_body"], "安全正文")
                self.assertEqual(tr["summary"], "简短要点")

            read = self.service.handle("mail.read", {"message_id": "msg_1"})
            self.assertEqual(read["translated_subject"], "你好")
            self.assertEqual(read["translated_body"], "安全正文")
            self.assertEqual(read["summary"], "简短要点")

            listed = self.service.handle("mail.list", {"account_id": "acc_1"})
            item = listed["messages"][0]
            self.assertEqual(item["translated_subject"], "你好")
            self.assertEqual(item["translated_body"], "安全正文")
            self.assertEqual(item["summary"], "简短要点")
            self.assertEqual(item["attachment_count"], 1)

    def test_download_attachment_sanitizes_and_avoids_overwrite(self):
        from email.message import EmailMessage
        from unittest import mock

        self.service.connection.execute(
            "UPDATE accounts SET email='owner@gmail.com', provider_id='gmail' WHERE account_id='acc_1'"
        )
        self.service.connection.execute(
            "UPDATE messages SET remote_uid='42', category='inbox' WHERE message_id='msg_1'"
        )
        self.service.connection.commit()

        mime = EmailMessage()
        mime["From"] = "sender@example.test"
        mime["To"] = "owner@gmail.com"
        mime["Subject"] = "With Attachment"
        mime.set_content("see attached")
        mime.add_attachment(b"hello attachment", maintype="text", subtype="plain", filename="../evil/report.txt")
        raw_rfc822 = mime.as_bytes()

        fake_client = mock.MagicMock()
        fake_client.login.return_value = ("OK", [b"ok"])
        fake_client.list.return_value = ("OK", [])
        fake_client.select.return_value = ("OK", [b"1"])
        fake_client.uid.return_value = ("OK", [(b"42 (RFC822 {10})", raw_rfc822)])
        fake_client.logout.return_value = ("BYE", [b"ok"])

        save_dir = self.root / "downloads"
        with mock.patch("service.imaplib.IMAP4_SSL", return_value=fake_client), \
             mock.patch("service.credentials.get_secret", return_value="fake-auth"):
            first = self.service.handle("mail.download_attachment", {
                "message_id": "msg_1",
                "remote_index": 0,
                "save_dir": str(save_dir),
            })
            self.assertEqual(first["filename"], "report.txt")
            self.assertEqual(first["size_bytes"], len(b"hello attachment"))
            self.assertEqual(Path(first["saved_path"]).read_bytes(), b"hello attachment")

            second = self.service.handle("mail.download_attachment", {
                "message_id": "msg_1",
                "remote_index": 0,
                "save_dir": str(save_dir),
            })
            self.assertEqual(second["filename"], "report (1).txt")

            custom_path = self.root / "nested" / "custom" / "my-report.txt"
            custom = self.service.handle("mail.download_attachment", {
                "message_id": "msg_1",
                "remote_index": 0,
                "save_path": str(custom_path),
            })
            self.assertEqual(Path(custom["saved_path"]), custom_path.resolve())
            self.assertEqual(custom["filename"], "my-report.txt")
            self.assertEqual(custom["size_bytes"], len(b"hello attachment"))
            self.assertEqual(custom_path.read_bytes(), b"hello attachment")

        with mock.patch("service.credentials.get_secret", return_value=None):
            with self.assertRaises(ServiceError) as err:
                self.service.handle("mail.download_attachment", {"message_id": "msg_1"})
            self.assertEqual(err.exception.code, "setup_required")

    def test_send_draft_via_smtp_and_idempotency(self):
        import smtplib
        from unittest import mock

        self.service.connection.execute(
            "UPDATE accounts SET email='owner@gmail.com', provider_id='gmail' WHERE account_id='acc_1'"
        )
        self.service.connection.commit()

        draft = self.service.handle("mail.draft.create", {
            "account_id": "acc_1",
            "to": ["recipient@example.test"],
            "subject": "Real Send",
            "body": "Hello from SMTP test",
        })

        # Missing credentials returns setup_required safely
        with mock.patch("service.credentials.get_secret", return_value=None):
            with self.assertRaises(ServiceError) as err:
                self.service.handle("mail.send_draft", {
                    "draft_id": draft["draft_id"],
                    "confirmed": True,
                    "request_id": "req-no-cred",
                })
            self.assertEqual(err.exception.code, "setup_required")

        fake_smtp = mock.MagicMock()
        svc = MailService(self.db_path, smtp_factory=lambda host, port: fake_smtp)
        try:
            with mock.patch("service.credentials.get_secret", return_value="fake-auth"):
                sent = svc.handle("mail.send_draft", {
                    "draft_id": draft["draft_id"],
                    "confirmed": True,
                    "request_id": "req-send-1",
                })
                self.assertEqual(sent["status"], "accepted")
                self.assertEqual(sent["from"], "owner@gmail.com")
                self.assertEqual(sent["to"], ["recipient@example.test"])
                fake_smtp.login.assert_called_once_with("owner@gmail.com", "fake-auth")
                fake_smtp.send_message.assert_called_once()

                # Idempotent replay must NOT call SMTP again
                replay = svc.handle("mail.send_draft", {
                    "draft_id": draft["draft_id"],
                    "confirmed": True,
                    "request_id": "req-send-1",
                })
                self.assertTrue(replay["idempotent_replay"])
                self.assertEqual(replay["status"], "accepted")
                self.assertEqual(fake_smtp.send_message.call_count, 1)

            self.assertEqual(svc.handle("mail.draft.read", {"draft_id": draft["draft_id"]})["status"], "sent")

            # Auth failure records failed attempt and raises auth_failed
            bad_smtp = mock.MagicMock()
            bad_smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"auth failed")
            svc2 = MailService(self.db_path, smtp_factory=lambda host, port: bad_smtp)
            try:
                with mock.patch("service.credentials.get_secret", return_value="bad-auth"):
                    with self.assertRaises(ServiceError) as auth_err:
                        svc2.handle("mail.send_draft", {
                            "draft_id": draft["draft_id"],
                            "confirmed": True,
                            "request_id": "req-send-fail",
                        })
                    self.assertEqual(auth_err.exception.code, "auth_failed")
            finally:
                svc2.close()
        finally:
            svc.close()

    def test_send_draft_includes_attachments_and_rejects_missing(self):
        from unittest import mock

        self.service.connection.execute(
            "UPDATE accounts SET email='owner@gmail.com', provider_id='gmail' WHERE account_id='acc_1'"
        )
        self.service.connection.commit()

        att_bytes = b"hello smtp attachment\n"
        att_file = self.root / "report.txt"
        att_file.write_bytes(att_bytes)

        draft = self.service.handle("mail.draft.create", {
            "account_id": "acc_1",
            "to": ["recipient@example.test"],
            "subject": "With Attachment",
            "body": "Please find attached.",
            "attachments": [str(att_file)],
        })

        fake_smtp = mock.MagicMock()
        svc = MailService(self.db_path, smtp_factory=lambda host, port: fake_smtp)
        try:
            with mock.patch("service.credentials.get_secret", return_value="fake-auth"):
                sent = svc.handle("mail.send_draft", {
                    "draft_id": draft["draft_id"],
                    "confirmed": True,
                    "request_id": "req-send-att-1",
                })
                self.assertEqual(sent["status"], "accepted")
                fake_smtp.send_message.assert_called_once()
                sent_msg = fake_smtp.send_message.call_args.args[0]
                attachments = list(sent_msg.iter_attachments())
                self.assertEqual(len(attachments), 1)
                self.assertEqual(attachments[0].get_filename(), "report.txt")
                self.assertEqual(attachments[0].get_content_type(), "text/plain")
                self.assertEqual(attachments[0].get_payload(decode=True), att_bytes)

            # Removing the file after draft creation must fail with attachment_missing
            att_file.unlink()
            with mock.patch("service.credentials.get_secret", return_value="fake-auth"):
                with self.assertRaises(ServiceError) as err:
                    svc.handle("mail.send_draft", {
                        "draft_id": draft["draft_id"],
                        "confirmed": True,
                        "request_id": "req-send-att-missing",
                    })
                self.assertEqual(err.exception.code, "attachment_missing")
        finally:
            svc.close()

    def test_assistant_chat_with_mocked_llm(self):
        from unittest import mock

        with mock.patch("service.credentials.get_secret", return_value=None):
            with self.assertRaises(ServiceError) as err:
                self.service.handle("assistant.chat", {"text": "帮我总结这封邮件"})
            self.assertEqual(err.exception.code, "ai_not_configured")

        store = {("__llm__", "api_key"): "sk-test-key"}
        self.service.connection.execute(
            "INSERT OR REPLACE INTO app_settings(key, value_json, updated_at) VALUES (?,?,?)",
            ("ai.base_url", json.dumps("https://api.example.test/v1"), int(time.time())),
        )
        self.service.connection.execute(
            "INSERT OR REPLACE INTO app_settings(key, value_json, updated_at) VALUES (?,?,?)",
            ("ai.model", json.dumps("gpt-4o-mini"), int(time.time())),
        )
        self.service.connection.commit()

        fake_resp_body = json.dumps({
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "reply": "已为你起草回复。",
                        "suggestions": ["调整语气", "补充附件", "直接发送"],
                        "draft_suggestion": {
                            "to": "sender@example.test",
                            "subject": "Re: Hello",
                            "body": "收到，谢谢！",
                        },
                    }, ensure_ascii=False)
                }
            }]
        }).encode("utf-8")

        fake_http_resp = mock.MagicMock()
        fake_http_resp.read.return_value = fake_resp_body
        fake_http_resp.__enter__.return_value = fake_http_resp

        with mock.patch("service.credentials.get_secret", side_effect=lambda a, k, session_only=False: store.get((a, k))), \
             mock.patch("service.urllib.request.urlopen", return_value=fake_http_resp):
            res = self.service.handle("assistant.chat", {
                "text": "帮我起草回复",
                "message_id": "msg_1",
                "history": [{"role": "user", "content": "这封邮件说了什么？"}],
            })
            self.assertEqual(res["reply"], "已为你起草回复。")
            self.assertEqual(len(res["suggestions"]), 3)
            self.assertEqual(res["draft_suggestion"]["to"], "sender@example.test")


if __name__ == "__main__":
    unittest.main()
