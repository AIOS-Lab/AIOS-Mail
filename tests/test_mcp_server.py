import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from service import MailService  # noqa: E402

_SERVER_SPEC = importlib.util.spec_from_file_location("aios_mail_mcp_server", ROOT / "mcp" / "server.py")
server = importlib.util.module_from_spec(_SERVER_SPEC)
assert _SERVER_SPEC.loader is not None
_SERVER_SPEC.loader.exec_module(server)


class MCPServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.db_path = self.home / "aios-mail.db"
        self.service = MailService(self.db_path)

    def tearDown(self):
        if self.service is not None:
            self.service.close()
        self.temp.cleanup()

    def test_tool_schemas_cover_required_v1_tools(self):
        tools = {tool["name"]: tool for tool in server.TOOLS}
        expected = {
            "mail_provider_detect",
            "mail_status",
            "mail_list",
            "mail_read",
            "mail_mark_read",
            "mail_draft_create",
            "mail_draft_list",
            "mail_draft_read",
            "mail_draft_update",
            "mail_send_draft",
            "mail_task_status",
        }
        self.assertEqual(set(tools), expected)
        for tool in tools.values():
            self.assertEqual(tool["inputSchema"]["type"], "object")
        self.assertEqual(tools["mail_draft_create"]["inputSchema"]["required"], ["to", "subject", "body"])
        self.assertEqual(
            tools["mail_send_draft"]["inputSchema"]["required"],
            ["draft_id", "confirmed", "request_id"],
        )

    def test_mcp_drafts_use_core_database_and_never_create_legacy_drafts_db(self):
        created = server._handle_call(self.service, "mail_draft_create", {
            "to": "to@example.test",
            "subject": "Subject",
            "body": "Body",
            "request_id": "draft-1",
        })
        listed = server._handle_call(self.service, "mail_draft_list", {})
        self.assertEqual(listed["drafts"][0]["draft_id"], created["draft_id"])
        self.assertEqual(self.service.handle("mail.draft.read", {"draft_id": created["draft_id"]})["body_text"], "Body")
        self.assertFalse((self.home / "state" / "drafts.db").exists())
        self.assertTrue(self.db_path.exists())

    def test_provider_detect_uses_preset_without_credentials(self):
        result = server._handle_call(self.service, "mail_provider_detect", {"email": "person@gmail.com"})
        self.assertTrue(result["matched"])
        def credential_keys(value):
            if isinstance(value, dict):
                keys = []
                for key, item in value.items():
                    if key.casefold() in {"password", "token", "api_key", "authorization_code", "refresh_token", "access_token"}:
                        keys.append(key)
                    keys.extend(credential_keys(item))
                return keys
            if isinstance(value, list):
                return [key for item in value for key in credential_keys(item)]
            return []

        self.assertEqual(credential_keys(result), [])

    def test_errors_are_structured_and_do_not_include_stack_or_body(self):
        with self.assertRaises(Exception) as raised:
            server._handle_call(self.service, "mail_read", {"message_id": "missing"})
        error = server._error_payload(raised.exception)
        self.assertEqual(error, {"code": "message_missing"})
        self.assertNotIn("Traceback", json.dumps(error))

        with self.assertRaises(Exception) as raised:
            server._handle_call(self.service, "mail_send_draft", {
                "draft_id": "dr_missing", "confirmed": False, "request_id": "send-1"
            })
        self.assertEqual(server._error_payload(raised.exception), {"code": "confirmation_required"})

    def test_stdio_smoke_uses_shared_database_and_safe_send_not_ready(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "mail_draft_create",
                "arguments": {"to": "to@example.test", "subject": "Subject", "body": "Body", "request_id": "draft-2"},
            }},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "mail_draft_list", "arguments": {},
            }},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "mail_send_draft",
                "arguments": {"draft_id": "dr_missing", "confirmed": True, "request_id": "send-2"},
            }},
        ]
        self.service.close()
        self.service = None
        env = os.environ.copy()
        env["AGENT_MAIL_HOME"] = str(self.home)
        process = subprocess.run(
            [sys.executable, "-B", str(ROOT / "mcp" / "server.py")],
            input="".join(json.dumps(request) + "\n" for request in requests),
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=ROOT,
            env=env,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        responses = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(len(responses), len(requests))
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "agent-mail")
        created = json.loads(responses[2]["result"]["content"][0]["text"])
        listed = json.loads(responses[3]["result"]["content"][0]["text"])
        self.assertEqual(listed["drafts"][0]["draft_id"], created["draft_id"])
        self.assertTrue(responses[4]["result"]["isError"])
        send_error = json.loads(responses[4]["result"]["content"][0]["text"])
        self.assertEqual(send_error, {"code": "draft_missing"})
        self.assertTrue((self.home / "aios-mail.db").exists())
        self.assertFalse((self.home / "state" / "drafts.db").exists())


if __name__ == "__main__":
    unittest.main()
