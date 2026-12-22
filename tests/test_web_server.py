import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import web_server


class WebServerTests(unittest.TestCase):
    def _start_server(self, home: Path, dist_dir: Path, token: str = "test-secret-token"):
        env = {"AGENT_MAIL_HOME": str(home), "AIOS_MAIL_WEB_TOKEN": token}
        env_patch = patch.dict("os.environ", env)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        server = web_server.create_server(host="127.0.0.1", port=0, dist_dir=dist_dir)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _cleanup():
            server.shutdown()
            server.server_close()
            server.close_service()
            thread.join(timeout=5)

        return server, f"http://127.0.0.1:{server.server_port}", _cleanup

    def _request(self, url: str, *, method: str = "GET", data: dict | None = None, headers: dict | None = None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        req_headers = dict(headers or {})
        if body is not None:
            req_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8"), resp.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8"), err.headers

    def test_refuses_non_loopback_host(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict("os.environ", {"AGENT_MAIL_HOME": directory}):
                with self.assertRaises(ValueError):
                    web_server.create_server(host="0.0.0.0", port=0, dist_dir=Path(directory))

    def test_health_auth_core_and_static(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            dist = Path(directory) / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("<html><body>AIOS-Mail</body></html>", encoding="utf-8")

            _, base_url, cleanup = self._start_server(home, dist, token="s3cr3t-token")
            try:
                status, body, _ = self._request(f"{base_url}/api/health")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), {"ok": True})

                status, body, _ = self._request(f"{base_url}/api/core", method="POST", data={"op": "core.ping", "args": {}})
                self.assertEqual(status, 401)
                self.assertEqual(json.loads(body), {"ok": False, "error": {"code": "unauthorized"}})

                status, body, _ = self._request(
                    f"{base_url}/api/core",
                    method="POST",
                    data={"op": "core.ping", "args": {}},
                    headers={"Authorization": "Bearer wrong-token"},
                )
                self.assertEqual(status, 401)
                self.assertEqual(json.loads(body), {"ok": False, "error": {"code": "unauthorized"}})

                status, body, _ = self._request(
                    f"{base_url}/api/core",
                    method="POST",
                    data={"op": "core.ping", "args": {}},
                    headers={"Authorization": "Bearer s3cr3t-token"},
                )
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), {"ok": True, "data": {"status": "ready"}})

                status, body, _ = self._request(
                    f"{base_url}/api/core",
                    method="POST",
                    data={"op": "mail.list", "args": {}},
                    headers={"Authorization": "Bearer s3cr3t-token"},
                )
                self.assertEqual(status, 200)
                parsed = json.loads(body)
                self.assertTrue(parsed["ok"])
                self.assertIn("data", parsed)

                status, body, _ = self._request(f"{base_url}/")
                self.assertEqual(status, 200)
                self.assertIn("AIOS-Mail", body)

                status, body, _ = self._request(f"{base_url}/inbox/thread-1")
                self.assertEqual(status, 200)
                self.assertIn("AIOS-Mail", body)
            finally:
                cleanup()


if __name__ == "__main__":
    unittest.main()
