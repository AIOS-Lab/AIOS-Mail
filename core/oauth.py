"""本地 OAuth2 + PKCE 授权回执接收器（零外部依赖，仅标准库 + credentials）。

安全边界：
- 回调服务严格仅绑定 ``127.0.0.1`` 随机临时端口，退出上下文立即释放；
- 禁用 HTTP 请求日志，防止授权码与 ``state`` 泄漏到控制台；
- 使用 ``hmac.compare_digest`` 校验 ``state``；
- ``refresh_token`` / ``access_token`` 仅写入 ``core.credentials``，
  严禁返回明文 token 或写入普通文件/SQLite。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable, Dict, Iterable, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen

from core import credentials

CALLBACK_PATH = "/oauth/callback"

_SUCCESS_HTML = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>AIOS-Mail 授权完成</title></head>
<body>
  <h2>授权已完成，你可以关闭此页面并返回 AIOS-Mail</h2>
</body>
</html>
"""

_STATE_ERROR_HTML = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>AIOS-Mail 授权校验失败</title></head>
<body>
  <h2>授权状态校验失败（state 不匹配），请返回 AIOS-Mail 重试。</h2>
</body>
</html>
"""

_DENIED_HTML = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>AIOS-Mail 授权已取消</title></head>
<body>
  <h2>授权未完成或已被拒绝，请返回 AIOS-Mail 重试。</h2>
</body>
</html>
"""

_MISSING_CODE_HTML = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>AIOS-Mail 授权参数缺失</title></head>
<body>
  <h2>未收到有效的授权码，请返回 AIOS-Mail 重试。</h2>
</body>
</html>
"""


def generate_pkce_pair() -> Tuple[str, str]:
    """生成 RFC 7636 PKCE ``(code_verifier, code_challenge)``（S256）。"""
    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


def build_authorization_url(
    auth_endpoint: str,
    client_id: str,
    redirect_uri: str,
    scopes: Iterable[str] | str,
    state: str,
    code_challenge: str,
) -> str:
    """构造标准 OAuth2 + PKCE（S256）授权 URL。"""
    scope_str = scopes if isinstance(scopes, str) else " ".join(scopes)
    parsed = urlparse(auth_endpoint)
    query = dict(parse_qs(parsed.query, keep_blank_values=True))
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope_str,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    flat_query = {k: v[0] if isinstance(v, list) else v for k, v in query.items()}
    flat_query.update(params)
    return urlunparse(parsed._replace(query=urlencode(flat_query)))


class _CallbackHTTPServer(HTTPServer):
    allow_reuse_address = False

    def __init__(self, receiver: "LocalCallbackReceiver") -> None:
        self.receiver = receiver
        super().__init__(("127.0.0.1", 0), _CallbackHandler)


class _CallbackHandler(BaseHTTPRequestHandler):
    server: _CallbackHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # 严禁输出包含 code / state 的请求日志
        return

    def _send_html(self, status_code: int, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != CALLBACK_PATH:
            self._send_html(404, "<!doctype html><html><body>Not Found</body></html>")
            return

        params = parse_qs(parsed.query, keep_blank_values=True)
        receiver = self.server.receiver

        if "error" in params:
            receiver._record_result({"ok": False, "error": "oauth_denied"})
            self._send_html(400, _DENIED_HTML)
            return

        state = params.get("state", [""])[0]
        expected_state = receiver._expected_state
        if not expected_state or not hmac.compare_digest(state, expected_state):
            receiver._record_result({"ok": False, "error": "state_mismatch"})
            self._send_html(400, _STATE_ERROR_HTML)
            return

        code = params.get("code", [""])[0]
        if not code:
            receiver._record_result({"ok": False, "error": "missing_code"})
            self._send_html(400, _MISSING_CODE_HTML)
            return

        receiver._record_result({"ok": True, "code": code, "state": state})
        self._send_html(200, _SUCCESS_HTML)


class LocalCallbackReceiver:
    """本地一次性 OAuth2 回调接收器（上下文管理器）。"""

    def __init__(self) -> None:
        self._server: Optional[_CallbackHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._expected_state: str = ""
        self._result: Optional[Dict[str, Any]] = None

    @property
    def redirect_uri(self) -> str:
        if self._server is None:
            raise RuntimeError("LocalCallbackReceiver 尚未启动")
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}{CALLBACK_PATH}"

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("LocalCallbackReceiver 尚未启动")
        return int(self._server.server_address[1])

    def _record_result(self, result: Dict[str, Any]) -> None:
        with self._lock:
            if self._result is None:
                self._result = result
                self._event.set()

    def __enter__(self) -> "LocalCallbackReceiver":
        self._server = _CallbackHTTPServer(self)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            try:
                server.shutdown()
            finally:
                server.server_close()
        if thread is not None:
            thread.join(timeout=2.0)

    def wait_for_callback(
        self,
        expected_state: str,
        timeout: float = 120,
    ) -> Dict[str, Any]:
        """等待一次 OAuth2 回调并校验 ``state``。"""
        if self._server is None:
            raise RuntimeError("LocalCallbackReceiver 尚未启动")
        self._expected_state = expected_state
        signaled = self._event.wait(timeout=timeout)
        if not signaled:
            return {"ok": False, "error": "timeout"}
        with self._lock:
            assert self._result is not None
            return dict(self._result)


def _default_token_exchange(
    *,
    token_endpoint: str,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
) -> Dict[str, Any]:
    payload = urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
    ).encode("utf-8")
    req = Request(
        token_endpoint,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urlopen(req, timeout=30) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def complete_oauth_flow(
    account_id: str,
    auth_result: Dict[str, Any],
    *,
    token_endpoint: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
    token_exchange_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    save_credential: bool = True,
) -> Dict[str, Any]:
    """用授权码换取 token 并仅写入 ``core.credentials``（不返回明文 token）。"""
    if not auth_result.get("ok"):
        return {
            "ok": False,
            "error": str(auth_result.get("error") or "auth_failed"),
        }

    code = str(auth_result.get("code") or "")
    if not code:
        return {"ok": False, "error": "missing_code"}

    exchange = token_exchange_fn or _default_token_exchange
    token_data = exchange(
        token_endpoint=token_endpoint,
        client_id=client_id,
        code=code,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )

    session_only = not save_credential
    backend = credentials.storage_backend(session_only=session_only)

    refresh_token = token_data.get("refresh_token")
    access_token = token_data.get("access_token")

    has_refresh_token = False
    if refresh_token:
        credentials.set_secret(
            account_id,
            "oauth_refresh_token",
            str(refresh_token),
            session_only=session_only,
        )
        has_refresh_token = True

    if access_token:
        credentials.set_secret(
            account_id,
            "oauth_access_token",
            str(access_token),
            session_only=session_only,
        )

    return {
        "ok": True,
        "account_id": account_id,
        "credential_backend": backend,
        "has_refresh_token": has_refresh_token,
    }
