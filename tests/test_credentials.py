"""core/credentials.py 单元测试（全程隔离，不污染宿主机凭据库）。"""

from __future__ import annotations

import pytest

from core import credentials


def test_session_only_crud():
    assert credentials.storage_backend(session_only=True) == "memory"

    account_id = "test_acct_1"
    kind = "imap_password"
    secret = "s3cr3t-value-123"

    # 确保初始为空
    credentials.delete_secret(account_id, kind, session_only=True)
    assert credentials.get_secret(account_id, kind, session_only=True) is None

    ref = credentials.set_secret(account_id, kind, secret, session_only=True)
    assert ref == f"memory://AIOS-Mail:{account_id}:{kind}"
    # 返回引用中不得包含明文
    assert secret not in ref

    assert credentials.get_secret(account_id, kind, session_only=True) == secret
    assert credentials.delete_secret(account_id, kind, session_only=True) is True
    assert credentials.delete_secret(account_id, kind, session_only=True) is False
    assert credentials.get_secret(account_id, kind, session_only=True) is None


def test_keyring_backend_used_when_available(monkeypatch):
    fake_store: dict[tuple[str, str], str] = {}

    class FakeKeyring:
        def set_password(self, service: str, username: str, password: str) -> None:
            fake_store[(service, username)] = password

        def get_password(self, service: str, username: str):
            return fake_store.get((service, username))

        def delete_password(self, service: str, username: str) -> None:
            fake_store.pop((service, username), None)

    monkeypatch.setattr(credentials, "_try_import_keyring", lambda: FakeKeyring())

    assert credentials.storage_backend() == "keyring"
    ref = credentials.set_secret("acct_k", "smtp_token", "tok_abc")
    assert ref == "keyring://AIOS-Mail:acct_k:smtp_token"
    assert "tok_abc" not in ref
    assert credentials.get_secret("acct_k", "smtp_token") == "tok_abc"
    assert credentials.delete_secret("acct_k", "smtp_token") is True
    assert credentials.delete_secret("acct_k", "smtp_token") is False


def test_fallback_to_memory_when_no_keyring_and_no_win(monkeypatch):
    monkeypatch.setattr(credentials, "_try_import_keyring", lambda: None)
    monkeypatch.setattr(credentials, "_win_cred_available", lambda: False)

    assert credentials.storage_backend() == "memory"
    credentials.set_secret("acct_m", "api_key", "val_m")
    assert credentials.get_secret("acct_m", "api_key") == "val_m"
    assert credentials.delete_secret("acct_m", "api_key") is True


def test_empty_identifiers_raise_value_error():
    with pytest.raises(ValueError):
        credentials.set_secret("", "kind", "secret", session_only=True)
    with pytest.raises(ValueError):
        credentials.get_secret("acct", "", session_only=True)
