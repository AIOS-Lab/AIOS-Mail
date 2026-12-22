"""Read-only provider presets with safe user, account, and session overrides."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Mapping


_DEFAULTS_PATH = Path(__file__).resolve().parents[1] / "config" / "providers.json"
_CREDENTIAL_KEYS = {
    "password",
    "passwd",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "client_secret",
    "api_key",
    "apikey",
    "authorization",
    "authorization_code",
    "auth_code",
}


class ProviderConfigError(ValueError):
    """Raised when a provider configuration file has an unsafe or invalid shape."""


def _validate_json_value(value: Any, path: str = "config") -> None:
    if value is None or isinstance(value, (str, int, float, bool)):
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_json_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ProviderConfigError(f"{path} contains a non-string key")
            _validate_json_value(item, f"{path}.{key}")
        return
    raise ProviderConfigError(f"{path} has unsupported type {type(value).__name__}")


def _read_json(path: Path, *, required: bool) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if required:
            raise ProviderConfigError(f"configuration file not found: {path}") from None
        return {}
    except OSError as exc:
        raise ProviderConfigError(f"configuration file cannot be read: {path}") from exc
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProviderConfigError(f"invalid JSON in configuration file: {path}") from exc
    _validate_json_value(value)
    if not isinstance(value, dict):
        raise ProviderConfigError(f"configuration root must be an object: {path}")
    return value


def _without_credentials(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_credentials(item)
            for key, item in value.items()
            if key.casefold() not in _CREDENTIAL_KEYS
        }
    if isinstance(value, list):
        return [_without_credentials(item) for item in value]
    return copy.deepcopy(value)


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _user_config_path(user_config_path: str | os.PathLike[str] | None) -> Path | None:
    if user_config_path is not None:
        return Path(user_config_path).expanduser()
    configured = os.environ.get("AGENT_MAIL_CONFIG")
    if configured:
        return Path(configured).expanduser()
    home = os.environ.get("AGENT_MAIL_HOME")
    if home:
        return Path(home).expanduser() / "config.json"
    return None


def _provider_map(document: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    providers = document.get("providers", {})
    if isinstance(providers, list):
        result = {}
        for provider in providers:
            if not isinstance(provider, dict) or not isinstance(provider.get("id"), str):
                raise ProviderConfigError("providers list must contain objects with string id")
            result[provider["id"]] = provider
        return result
    if not isinstance(providers, dict):
        raise ProviderConfigError("providers must be an object or list")
    result = {}
    for provider_id, provider in providers.items():
        if not isinstance(provider, dict):
            raise ProviderConfigError(f"provider override must be an object: {provider_id}")
        result[provider_id] = provider
    return result


def _override_for(document: Mapping[str, Any], section: str, key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    entries = document.get(section, {})
    if entries is None:
        return None
    if not isinstance(entries, dict):
        raise ProviderConfigError(f"{section} must be an object")
    value = entries.get(key)
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ProviderConfigError(f"{section}.{key} must be an object")
    nested = value.get("provider")
    if nested is not None:
        if not isinstance(nested, dict):
            raise ProviderConfigError(f"{section}.{key}.provider must be an object")
        value = _deep_merge(value, nested)
        value.pop("provider", None)
    return value


def _domain(email: str) -> str:
    if not isinstance(email, str) or email.count("@") != 1:
        return ""
    local, domain = email.rsplit("@", 1)
    if not local or not domain or "." not in domain:
        return ""
    return domain.strip().rstrip(".").casefold()


def load_provider_config(
    email: str,
    *,
    account_id: str | None = None,
    session_id: str | None = None,
    session_override: Mapping[str, Any] | None = None,
    defaults_path: str | os.PathLike[str] | None = None,
    user_config_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Resolve a provider without ever returning credential fields.

    User configuration uses ``providers``, ``accounts`` and ``sessions`` maps.
    Account and session entries may contain provider fields directly or under a
    ``provider`` object. The ``provider_id`` field is metadata and is not merged
    into the returned provider unless it selects an existing provider.
    """
    defaults = _read_json(Path(defaults_path) if defaults_path else _DEFAULTS_PATH, required=True)
    user_path = _user_config_path(user_config_path)
    user = _read_json(user_path, required=False) if user_path else {}

    domain = _domain(email)
    providers = _provider_map(defaults)
    user_providers = _provider_map(user) if "providers" in user else {}
    selected_id = None
    for provider_id, provider in providers.items():
        domains = provider.get("domains", [])
        if isinstance(domains, list) and domain in domains:
            selected_id = provider_id
            break
    if selected_id is None:
        return {
            "matched": False,
            "status": "unknown",
            "email_domain": domain,
            "provider": None,
            "source_layers": [],
            "verification_status": "unverified",
        }

    provider = copy.deepcopy(providers[selected_id])
    provider.setdefault("id", selected_id)
    layers = ["defaults"]
    verification_status = "preset"
    if selected_id in user_providers:
        provider = _deep_merge(provider, user_providers[selected_id])
        layers.append("user")
        verification_status = "user_override"

    account = _override_for(user, "accounts", account_id)
    if account:
        provider = _deep_merge(provider, account)
        layers.append("account")
        verification_status = "account_override"

    session = _override_for(user, "sessions", session_id)
    if session_override is not None:
        if not isinstance(session_override, Mapping):
            raise ProviderConfigError("session_override must be an object")
        session = _deep_merge(session or {}, session_override)
    if session:
        provider = _deep_merge(provider, session)
        layers.append("session")
        verification_status = "session_override"

    provider = _without_credentials(provider)
    return {
        "matched": True,
        "status": "ok",
        "email_domain": domain,
        "provider": provider,
        "source_layers": layers,
        "verification_status": verification_status,
    }
