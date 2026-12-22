import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.provider_config import ProviderConfigError, load_provider_config


class ProviderConfigTests(unittest.TestCase):
    def write_json(self, directory, name, payload):
        path = Path(directory) / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_matches_read_only_default_provider(self):
        result = load_provider_config("alice@qq.com")

        self.assertTrue(result["matched"])
        self.assertEqual(result["provider"]["id"], "qq")
        self.assertEqual(result["provider"]["imap"]["host"], "imap.qq.com")
        self.assertEqual(result["source_layers"], ["defaults"])
        self.assertEqual(result["verification_status"], "preset")

    def test_user_provider_override_is_deep_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = self.write_json(directory, "config.json", {
                "providers": {"qq": {"imap": {"host": "imap.custom.test", "port": 1993},
                                      "connection_options": {"timeout": 30}}}
            })
            result = load_provider_config("alice@qq.com", user_config_path=config_path)

        self.assertEqual(result["provider"]["imap"], {
            "host": "imap.custom.test", "port": 1993, "tls": "ssl"})
        self.assertEqual(result["provider"]["connection_options"], {"timeout": 30})
        self.assertEqual(result["source_layers"], ["defaults", "user"])
        self.assertEqual(result["verification_status"], "user_override")

    def test_account_and_session_overrides_have_priority(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = self.write_json(directory, "config.json", {
                "providers": {"qq": {"imap": {"host": "user.test"}}},
                "accounts": {"acc-1": {"provider": {"imap": {"host": "account.test"}}}},
                "sessions": {"sess-1": {"provider": {"imap": {"host": "session.test"}}}},
            })
            result = load_provider_config("alice@qq.com", account_id="acc-1",
                                         session_id="sess-1", user_config_path=config_path)

        self.assertEqual(result["provider"]["imap"]["host"], "session.test")
        self.assertEqual(result["source_layers"], ["defaults", "user", "account", "session"])
        self.assertEqual(result["verification_status"], "session_override")

    def test_lists_are_replaced_by_override(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = self.write_json(directory, "config.json", {
                "providers": {"qq": {"domains": ["mail.custom.test"]}}
            })
            result = load_provider_config("alice@qq.com", user_config_path=config_path)

        self.assertEqual(result["provider"]["domains"], ["mail.custom.test"])

    def test_unknown_domain_returns_structured_unknown_without_guessing(self):
        result = load_provider_config("alice@unknown.example")

        self.assertFalse(result["matched"])
        self.assertIsNone(result["provider"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["email_domain"], "unknown.example")
        self.assertEqual(result["source_layers"], [])

    def test_invalid_json_and_top_level_types_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            invalid = Path(directory) / "invalid.json"
            invalid.write_text("{", encoding="utf-8")
            with self.assertRaises(ProviderConfigError):
                load_provider_config("alice@qq.com", user_config_path=invalid)

            wrong = self.write_json(directory, "wrong.json", [])
            with self.assertRaises(ProviderConfigError):
                load_provider_config("alice@qq.com", user_config_path=wrong)

    def test_credentials_are_filtered_from_provider_result(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = self.write_json(directory, "config.json", {
                "providers": {"qq": {"smtp": {"host": "smtp.test"},
                                      "password": "secret", "oauth2": {
                                          "client_id": "public", "client_secret": "private",
                                          "token": "private"}}}
            })
            result = load_provider_config("alice@qq.com", user_config_path=config_path)

        provider = result["provider"]
        self.assertNotIn("password", provider)
        self.assertNotIn("client_secret", provider["oauth2"])
        self.assertNotIn("token", provider["oauth2"])
        self.assertEqual(provider["oauth2"]["client_id"], "public")

    def test_agent_mail_config_path_is_used_and_default_file_is_unchanged(self):
        default_path = Path("config/providers.json")
        before = default_path.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            config_path = self.write_json(directory, "external.json", {
                "providers": {"aliyun_personal": {
                    "imap": {"host": "imap.external.test"},
                    "special_requirements": ["web verification"]
                }}
            })
            with patch.dict(os.environ, {"AGENT_MAIL_CONFIG": str(config_path)}, clear=False):
                result = load_provider_config("alice@aliyun.com")

        self.assertEqual(result["provider"]["imap"]["host"], "imap.external.test")
        self.assertEqual(result["provider"]["special_requirements"], ["web verification"])
        self.assertEqual(default_path.read_bytes(), before)

    def test_missing_user_config_is_empty(self):
        result = load_provider_config("alice@qq.com", user_config_path=Path("missing-provider-config.json"))

        self.assertEqual(result["source_layers"], ["defaults"])

    def test_rejects_unsafe_override_types(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = self.write_json(directory, "config.json", {
                "providers": {"qq": "replace the whole provider"}
            })
            with self.assertRaises(ProviderConfigError):
                load_provider_config("alice@qq.com", user_config_path=config_path)


if __name__ == "__main__":
    unittest.main()
