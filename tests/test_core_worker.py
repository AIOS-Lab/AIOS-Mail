import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import core_worker


class CoreWorkerTests(unittest.TestCase):
    def run_worker(self, lines, home):
        source = io.StringIO("\n".join(lines) + "\n")
        output = io.StringIO()
        with patch("sys.stdin", source), redirect_stdout(output), patch.dict("os.environ", {"AGENT_MAIL_HOME": str(home)}):
            core_worker.main()
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_jsonl_dispatch_correlates_request_ids_and_handles_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            responses = self.run_worker([
                '{"op":"core.ping","request_id":"r1","args":{}}',
                '{"op":"mail.draft.create","request_id":"r2","args":{"to":["a@example.test"],"subject":"Hi","body":"Body"}}',
                '{"op":"mail.draft.list","request_id":"r3","args":{}}',
                '{bad json',
                '{"op":"mail.nope","request_id":"r4","args":{}}',
            ], Path(directory))
        self.assertEqual(responses[0], {"ok": True, "request_id": "r1", "data": {"status": "ready"}})
        self.assertEqual(responses[1]["request_id"], "r2")
        self.assertTrue(responses[1]["ok"])
        self.assertEqual(responses[2]["request_id"], "r3")
        self.assertEqual(len(responses[2]["data"]["drafts"]), 1)
        self.assertFalse(responses[3]["ok"])
        self.assertEqual(responses[3]["error"]["code"], "invalid_json")
        self.assertFalse(responses[4]["ok"])
        self.assertEqual(responses[4]["error"]["code"], "unknown_command")

    def test_worker_errors_do_not_echo_secret_or_body(self):
        with tempfile.TemporaryDirectory() as directory:
            responses = self.run_worker([
                '{"op":"mail.draft.create","request_id":"secret","args":{"to":[],"subject":"API_KEY=hidden","body":"password=hidden"}}',
            ], Path(directory))
        raw = json.dumps(responses, ensure_ascii=False)
        self.assertNotIn("API_KEY=hidden", raw)
        self.assertNotIn("password=hidden", raw)


if __name__ == "__main__":
    unittest.main()
