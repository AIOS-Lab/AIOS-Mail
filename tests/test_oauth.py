"""本地 OAuth2 + PKCE 授权回执接收器端到端模拟测试。"""

from __future__ import annotations

import socket
import threading
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen

from core import credentials
from core.oauth import (
    LocalCallbackReceiver,
    build_authorization_url,
    complete_oauth_flow,
    generate_pkce_pair,
)


def _http_get(url: str) -> tuple[int, str]:
    try:
        with urlopen(url, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def _port_is_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def test_oauth_callback_and_complete_flow_end_to_end() -> None:
    account_id = "test_oauth_e2e_account"
    secret_refresh = "mock_refresh_token_should_not_leak"
    secret_access = "mock_access_token_should_not_leak"

    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge and "=" not in challenge

    with LocalCallbackReceiver() as receiver:
        bound_port = receiver.port
        redirect_uri = receiver.redirect_uri
        assert redirect_uri == f"http://127.0.0.1:{bound_port}/oauth/callback"

        state = "valid_state_token_123"
        auth_url = build_authorization_url(
            "https://auth.example.com/authorize",
            "mock_client_id",
            redirect_uri,
            ["openid", "email", "offline_access"],
            state,
            challenge,
        )
        parsed = urlparse(auth_url)
        qs = parse_qs(parsed.query)
        assert qs["response_type"] == ["code"]
        assert qs["code_challenge_method"] == ["S256"]
        assert qs["code_challenge"] == [challenge]
        assert qs["state"] == [state]

        http_result: dict[str, object] = {}

        def _simulate_browser() -> None:
            status, body = _http_get(
                f"{redirect_uri}?code=mock_code_123&state={state}"
            )
            http_result["status"] = status
            http_result["body"] = body

        thread = threading.Thread(target=_simulate_browser, daemon=True)
        thread.start()
        auth_result = receiver.wait_for_callback(state, timeout=5)
        thread.join(timeout=5)

    assert http_result["status"] == 200
    assert "授权已完成，你可以关闭此页面并返回 AIOS-Mail" in str(http_result["body"])
    assert auth_result == {"ok": True, "code": "mock_code_123", "state": state}
    assert not _port_is_open(bound_port)

    def _fake_exchange(**kwargs):
        assert kwargs["code"] == "mock_code_123"
        assert kwargs["code_verifier"] == verifier
        return {
            "access_token": secret_access,
            "refresh_token": secret_refresh,
            "token_type": "Bearer",
        }

    try:
        result = complete_oauth_flow(
            account_id,
            auth_result,
            token_endpoint="https://auth.example.com/token",
            client_id="mock_client_id",
            redirect_uri=redirect_uri,
            code_verifier=verifier,
            token_exchange_fn=_fake_exchange,
            save_credential=False,
        )
        assert result["ok"] is True
        assert result["account_id"] == account_id
        assert result["has_refresh_token"] is True
        assert result["credential_backend"] == "memory"

        serialized = repr(result)
        assert secret_refresh not in serialized
        assert secret_access not in serialized
    finally:
        credentials.delete_secret(account_id, "oauth_refresh_token", session_only=True)
        credentials.delete_secret(account_id, "oauth_access_token", session_only=True)


def test_oauth_callback_state_mismatch_blocked() -> None:
    with LocalCallbackReceiver() as receiver:
        http_result: dict[str, object] = {}

        def _simulate_forged_callback() -> None:
            status, body = _http_get(
                f"{receiver.redirect_uri}?code=evil_code&state=wrong_state"
            )
            http_result["status"] = status
            http_result["body"] = body

        thread = threading.Thread(target=_simulate_forged_callback, daemon=True)
        thread.start()
        auth_result = receiver.wait_for_callback("expected_state", timeout=5)
        thread.join(timeout=5)

    assert http_result["status"] == 400
    assert auth_result == {"ok": False, "error": "state_mismatch"}


def test_oauth_callback_user_denied() -> None:
    with LocalCallbackReceiver() as receiver:
        http_result: dict[str, object] = {}

        def _simulate_denied_callback() -> None:
            status, body = _http_get(
                f"{receiver.redirect_uri}?error=access_denied&state=any_state"
            )
            http_result["status"] = status
            http_result["body"] = body

        thread = threading.Thread(target=_simulate_denied_callback, daemon=True)
        thread.start()
        auth_result = receiver.wait_for_callback("any_state", timeout=5)
        thread.join(timeout=5)

    assert http_result["status"] == 400
    assert auth_result == {"ok": False, "error": "oauth_denied"}


def test_oauth_callback_timeout() -> None:
    with LocalCallbackReceiver() as receiver:
        auth_result = receiver.wait_for_callback("expected_state", timeout=0.1)

    assert auth_result == {"ok": False, "error": "timeout"}
