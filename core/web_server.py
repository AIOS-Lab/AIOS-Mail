"""Local-only (127.0.0.1) authenticated HTTP bridge for AIOS-Mail."""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import queue
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from service import MailService, ServiceError

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18105
DEFAULT_DIST_DIR = Path(__file__).resolve().parents[1] / "desktop" / "dist"
ALLOWED_DEV_ORIGINS = frozenset({
    "http://127.0.0.1:1420",
    "http://localhost:1420",
})


def validate_host(host: str) -> str:
    """Only allow binding strictly to 127.0.0.1."""
    if host != DEFAULT_HOST:
        raise ValueError(f"Refusing to bind non-loopback host {host!r}; only {DEFAULT_HOST} is allowed.")
    return host


def resolve_token(explicit: str | None = None) -> str:
    token = explicit if explicit is not None else os.environ.get("AIOS_MAIL_WEB_TOKEN", "")
    token = token.strip()
    if token:
        return token
    return secrets.token_urlsafe(32)


def _safe_error(error: Exception) -> dict[str, str]:
    if isinstance(error, ServiceError):
        return {"code": error.code}
    return {"code": "internal_error"}


def _allowed_origins(port: int) -> frozenset[str]:
    return ALLOWED_DEV_ORIGINS | {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
    }


def _extract_token(headers: Any) -> str:
    auth = headers.get("Authorization", "")
    if isinstance(auth, str) and auth.startswith("Bearer "):
        return auth[7:].strip()
    header_token = headers.get("X-AIOS-Token", "")
    if isinstance(header_token, str):
        return header_token.strip()
    return ""


class _ServiceExecutor:
    """Runs a single MailService instance on one dedicated thread for SQLite safety."""

    def __init__(self, service_factory: Any = MailService) -> None:
        self._requests: queue.Queue[tuple[str, dict[str, Any], threading.Event, list[Any]] | None] = queue.Queue()
        self._ready = threading.Event()
        self._init_error: Exception | None = None
        self._service_factory = service_factory
        self._thread = threading.Thread(target=self._run, name="aios-mail-service", daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._init_error is not None:
            raise self._init_error

    def _run(self) -> None:
        try:
            service = self._service_factory()
        except Exception as error:
            self._init_error = error
            self._ready.set()
            return
        self._ready.set()
        try:
            while True:
                item = self._requests.get()
                if item is None:
                    break
                operation, args, done, box = item
                try:
                    box.append((True, service.handle(operation, args)))
                except Exception as error:
                    box.append((False, error))
                finally:
                    done.set()
        finally:
            service.close()

    def handle(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        done = threading.Event()
        box: list[Any] = []
        self._requests.put((operation, args, done, box))
        done.wait()
        ok, payload = box[0]
        if ok:
            return payload
        raise payload

    def close(self) -> None:
        self._requests.put(None)
        self._thread.join(timeout=5)


class LocalMailHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        *,
        service: MailService | None = None,
        token: str,
        dist_dir: Path,
    ) -> None:
        host, _ = server_address
        validate_host(host)
        self.service = service
        self.service_lock = threading.Lock()
        self._executor = _ServiceExecutor() if service is None else None
        self.token = token
        self.dist_dir = dist_dir.resolve()
        super().__init__(server_address, handler_class)
        self.allowed_origins = _allowed_origins(self.server_port)

    def handle_service(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        if self._executor is not None:
            return self._executor.handle(operation, args)
        assert self.service is not None
        with self.service_lock:
            return self.service.handle(operation, args)

    def close_service(self) -> None:
        if self._executor is not None:
            self._executor.close()
        elif self.service is not None:
            self.service.close()


def make_handler() -> type[BaseHTTPRequestHandler]:
    class MailBridgeHandler(BaseHTTPRequestHandler):
        server: LocalMailHTTPServer

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _set_cors_headers(self) -> None:
            origin = self.headers.get("Origin")
            if origin and origin in self.server.allowed_origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Authorization, X-AIOS-Token, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self._set_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path) -> None:
            data = file_path.read_bytes()
            content_type, _ = mimetypes.guess_type(str(file_path))
            if not content_type:
                content_type = "application/octet-stream"
            self.send_response(200)
            self._set_cors_headers()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _is_authorized(self) -> bool:
            presented = _extract_token(self.headers)
            if not presented:
                return False
            return hmac.compare_digest(presented.encode("utf-8"), self.server.token.encode("utf-8"))

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._set_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/api/health":
                self._send_json(200, {"ok": True})
                return
            if path.startswith("/api/"):
                self._send_json(404, {"ok": False, "error": {"code": "not_found"}})
                return
            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path != "/api/core":
                self._send_json(404, {"ok": False, "error": {"code": "not_found"}})
                return
            if not self._is_authorized():
                self._send_json(401, {"ok": False, "error": {"code": "unauthorized"}})
                return
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": {"code": "invalid_request"}})
                return
            raw = self.rfile.read(max(0, content_length))
            try:
                request = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": {"code": "invalid_json"}})
                return
            if not isinstance(request, dict):
                self._send_json(400, {"ok": False, "error": {"code": "invalid_request"}})
                return
            operation = request.get("op")
            args = request.get("args", {})
            if not isinstance(operation, str) or not operation or not isinstance(args, dict):
                self._send_json(400, {"ok": False, "error": {"code": "invalid_command"}})
                return
            try:
                data = self.server.handle_service(operation, args)
                self._send_json(200, {"ok": True, "data": data or {}})
            except Exception as error:
                self._send_json(400 if isinstance(error, ServiceError) else 500, {"ok": False, "error": _safe_error(error)})

        def _serve_static(self, raw_path: str) -> None:
            dist_root = self.server.dist_dir
            if not dist_root.is_dir():
                self._send_json(404, {"ok": False, "error": {"code": "static_not_found"}})
                return
            decoded = unquote(raw_path).lstrip("/")
            if ".." in Path(decoded).parts:
                self._send_json(403, {"ok": False, "error": {"code": "forbidden"}})
                return
            candidate = (dist_root / decoded).resolve() if decoded else (dist_root / "index.html").resolve()
            try:
                candidate.relative_to(dist_root)
            except ValueError:
                self._send_json(403, {"ok": False, "error": {"code": "forbidden"}})
                return
            if candidate.is_file():
                self._send_file(candidate)
                return
            fallback = (dist_root / "index.html").resolve()
            if fallback.is_file():
                self._send_file(fallback)
                return
            self._send_json(404, {"ok": False, "error": {"code": "not_found"}})

    return MailBridgeHandler


def create_server(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    token: str | None = None,
    dist_dir: Path | None = None,
    service: MailService | None = None,
) -> LocalMailHTTPServer:
    validate_host(host)
    resolved_token = resolve_token(token)
    resolved_dist = Path(dist_dir) if dist_dir is not None else DEFAULT_DIST_DIR
    return LocalMailHTTPServer(
        (host, port),
        make_handler(),
        service=service,
        token=resolved_token,
        dist_dir=resolved_dist,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the local authenticated AIOS-Mail web bridge.")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host (strictly 127.0.0.1 only).")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("AIOS_MAIL_WEB_PORT", str(DEFAULT_PORT))),
        help=f"Bind port (default: {DEFAULT_PORT}).",
    )
    parser.add_argument("--dist", type=Path, default=DEFAULT_DIST_DIR, help="Path to static frontend dist directory.")
    parser.add_argument("--token", default=None, help="Override AIOS_MAIL_WEB_TOKEN.")
    parser.add_argument("--no-print-token", action="store_true", help="Do not print the access token URL on startup.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    server = create_server(host=args.host, port=args.port, token=args.token, dist_dir=args.dist)
    try:
        if not args.no_print_token:
            print(f"http://127.0.0.1:{server.server_port}/#token={server.token}", flush=True)
        else:
            print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.close_service()


if __name__ == "__main__":
    main()
