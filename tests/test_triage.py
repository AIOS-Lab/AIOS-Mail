"""Offline tests for Agent Mail triage. No network, credentials, or real mailbox access."""
import json
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import triage
from transport import Failure, mark_read


def message(sender="alerts@example.test", subject="Hello", body="Body", html=None, **headers):
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    for key, value in headers.items():
        msg[key] = value
    if html is None:
        msg.set_content(body)
    else:
        msg.set_content(body)
        msg.add_alternative(html, subtype="html")
    return msg


class FakeServer:
    def __init__(self):
        self.calls = []
    def uid(self, *args):
        self.calls.append(args)
        return "OK", []


class TriageTests(unittest.TestCase):
    def test_hard_rules_lists_and_two_granularity_mutes(self):
        config = {"muted_senders": ["bulk@example.test"], "muted_rules": [{"sender": "rule@example.test", "subject_pattern": "weekly"}]}
        self.assertFalse(triage.filter_mail(message("bulk@example.test"), config=config)["allowed"])
        self.assertFalse(triage.filter_mail(message("rule@example.test", "Weekly report"), config=config)["allowed"])
        self.assertFalse(triage.filter_mail(message("list@example.test", **{"List-Id": "news.example.test"}), config={})["allowed"])
        self.assertFalse(triage.filter_mail(message("list@example.test", **{"List-Unsubscribe": "<https://example.test/u>"}), config={})["allowed"])

    def test_security_and_linked_reply_penetrate_mutes(self):
        config = {"muted_senders": ["alerts@example.test"]}
        security = triage.filter_mail(message("alerts@example.test", "Security alert", "Your verification code is 482913"), config=config)
        self.assertTrue(security["allowed"])
        self.assertTrue(security["penetrate"])
        self.assertTrue(security["security"]["security"])
        refund = triage.filter_mail(message("alerts@example.test", "Refund dispute"), config=config)
        self.assertTrue(refund["allowed"])
        self.assertTrue(triage.filter_mail(message("alerts@example.test"), linked_reply=True, config=config)["allowed"])

    def test_verification_code_extract(self):
        result = triage.security_extract("安全提醒：验证码为 739204，请勿泄露")
        self.assertEqual(result["verification_code"], "739204")

    def test_html_clean_summary_and_links(self):
        clean, links = triage.clean_html('<html><style>.x{}</style><p>重要诉求</p><a href="https://pay.example.test/path">付款</a><script>x()</script></html>')
        self.assertEqual(clean, "重要诉求 付款")
        self.assertEqual(links[0]["domain"], "pay.example.test")
        self.assertNotIn("x()", clean)

    @patch("triage._nv_request")
    def test_english_translation_and_feedback_rewrite(self, request):
        request.side_effect = [{"translated_body": "中文译文", "summary": "重点摘要", "draft": "中文草稿"}, {"draft": "English reply"}]
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.json"
            config.write_text(json.dumps({"ai": {"models": ["primary", "backup"]}}), encoding="utf-8")
            result = triage.analyze("1", message(subject="Request", body="Please confirm the delivery date"), config_path=config, cache_path=Path(directory) / "cache.json")
            self.assertEqual(result["language"], "en")
            self.assertEqual(result["translated_body"], "中文译文")
            rewritten = triage.rewrite_reply(result, "按这个意思用英文回复", {"ai": {"models": ["primary", "backup"]}})
            self.assertEqual(rewritten["draft"], "English reply")

    @patch("triage._nv_request")
    def test_fallback_and_minimum_tokens(self, request):
        payloads = []
        def fake(prompt, cfg, model):
            payloads.append((cfg, model))
            if model == "primary":
                raise RuntimeError("down")
            return {"summary": "fallback"}
        request.side_effect = fake
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.json"
            config.write_text(json.dumps({"ai": {"models": ["primary", "backup"], "max_tokens": 100}}), encoding="utf-8")
            result = triage.analyze("2", message(body="ordinary English text"), config_path=config, cache_path=Path(directory) / "cache.json")
        self.assertEqual(result["summary"], "fallback")
        self.assertEqual(len(payloads), 2)

    def test_minimum_tokens(self):
        with patch("triage.Request") as request_factory, patch("triage.urlopen") as urlopen:
            response = urlopen.return_value.__enter__.return_value
            response.read.return_value = b'{"choices":[{"message":{"content":"{}"}}]}'
            triage._nv_request("x", {"ai": {"gateway": "http://127.0.0.1:3425/v1", "max_tokens": 1}}, "model")
            payload = json.loads(request_factory.call_args.kwargs["data"])
            self.assertGreaterEqual(payload["max_tokens"], 4096)

    @patch("triage._nv_request", return_value={"summary": "model"})
    def test_cache_deduplicates_model_calls(self, request):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.json"
            config.write_text(json.dumps({"ai": {"models": ["primary"]}}), encoding="utf-8")
            cache = Path(directory) / "cache.json"
            first = triage.analyze("same", message(body="English body"), config_path=config, cache_path=cache)
            second = triage.analyze("same", message(body="Changed body"), config_path=config, cache_path=cache)
        self.assertEqual(first, second)
        request.assert_called_once()

    def test_mark_read_validates_without_server_call(self):
        server = FakeServer()
        for value in ("", "0", "-1", "abc"):
            with self.assertRaises(Failure):
                mark_read(server, value)
        self.assertEqual(server.calls, [])


if __name__ == "__main__":
    unittest.main()
