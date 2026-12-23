"""外部助手 MCP 配置确定性一键安装器。

支持目标平台：
- ``codex``（TOML，默认 ``~/.codex/config.toml``）
- ``claude_code``（JSON，默认 ``~/.claude.json``）
- ``cursor``（JSON，默认 ``~/.cursor/mcp.json``）
- ``workbuddy``（JSON，默认 ``~/.workbuddy/mcp.json``）
- ``antigravity``（JSON，默认 ``~/.gemini/antigravity/mcp_config.json``）

特性：
- 生成 AIOS-Mail stdio MCP 配置项；
- 原子写入前自动创建 ``.bak`` 备份；
- 幂等合并，不破坏用户已有其他 MCP server 配置；
- 支持传入自定义 ``config_path`` 便于测试隔离；
- 写后校验 JSON/TOML 合法性，失败时自动从备份恢复。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

SERVER_KEY = "aios-mail"

_TARGET_ALIASES: Dict[str, str] = {
    "claude": "claude_code",
}

_TARGETS: Dict[str, Dict[str, str]] = {
    "codex": {
        "name": "codex",
        "label": "Codex",
        "format": "toml",
        "default_path": "~/.codex/config.toml",
    },
    "claude_code": {
        "name": "claude_code",
        "label": "Claude Code",
        "format": "json",
        "default_path": "~/.claude.json",
    },
    "cursor": {
        "name": "cursor",
        "label": "Cursor",
        "format": "json",
        "default_path": "~/.cursor/mcp.json",
    },
    "workbuddy": {
        "name": "workbuddy",
        "label": "WorkBuddy",
        "format": "json",
        "default_path": "~/.workbuddy/mcp.json",
    },
    "antigravity": {
        "name": "antigravity",
        "label": "Antigravity",
        "format": "json",
        "default_path": "~/.gemini/antigravity/mcp_config.json",
    },
}


def list_targets() -> List[Dict[str, str]]:
    """返回所有支持的外部助手目标平台信息列表。"""
    return [dict(item) for item in _TARGETS.values()]


def normalize_target(target: str) -> str:
    key = (target or "").strip().lower()
    return _TARGET_ALIASES.get(key, key)


def _get_target(target: str) -> Dict[str, str]:
    normalized = normalize_target(target)
    info = _TARGETS.get(normalized)
    if info is None:
        supported = ", ".join(sorted(_TARGETS))
        raise ValueError(f"不支持的目标平台：{target}（可选：{supported}）")
    return info


def _resolve_path(info: Dict[str, str], config_path: Optional[str | os.PathLike[str]]) -> Path:
    if config_path is not None:
        return Path(config_path).expanduser()
    return Path(info["default_path"]).expanduser()


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _validate_file(path: Path, fmt: str) -> None:
    text = path.read_text(encoding="utf-8")
    if fmt == "json":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("JSON 根节点必须为对象")
    elif fmt == "toml":
        if tomllib is None:  # pragma: no cover
            raise RuntimeError("当前 Python 版本缺少 tomllib，无法校验 TOML")
        tomllib.loads(text)
    else:  # pragma: no cover
        raise ValueError(f"未知配置格式：{fmt}")


def _toml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _render_codex_section(command: str, args: Sequence[str], env: Optional[Dict[str, str]]) -> str:
    lines = [
        f"[mcp_servers.{SERVER_KEY}]",
        f"command = {_toml_quote(command)}",
        f"args = [{', '.join(_toml_quote(a) for a in args)}]",
    ]
    if env:
        lines.append("")
        lines.append(f"[mcp_servers.{SERVER_KEY}.env]")
        for key in sorted(env):
            lines.append(f"{key} = {_toml_quote(env[key])}")
    return "\n".join(lines) + "\n"


def _strip_codex_section(text: str) -> str:
    """移除已有的 [mcp_servers.aios-mail] 及其子表，保留其他配置不变。"""
    pattern = re.compile(
        rf"(?ms)^\[mcp_servers\.{re.escape(SERVER_KEY)}(?:\.[^\]]+)?\]\r?\n.*?(?=^\[|\Z)"
    )
    cleaned = pattern.sub("", text)
    # 清理多余尾部空行，保持幂等
    return cleaned.rstrip()


def _merge_json(
    existing_text: str,
    command: str,
    args: Sequence[str],
    env: Optional[Dict[str, str]],
) -> str:
    if existing_text.strip():
        data: Dict[str, Any] = json.loads(existing_text)
        if not isinstance(data, dict):
            raise ValueError("现有配置文件根节点不是 JSON 对象")
    else:
        data = {}

    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("现有配置文件的 mcpServers 字段不是 JSON 对象")

    entry: Dict[str, Any] = {
        "command": command,
        "args": list(args),
    }
    if env is not None:
        entry["env"] = dict(env)

    servers[SERVER_KEY] = entry
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _merge_toml(
    existing_text: str,
    command: str,
    args: Sequence[str],
    env: Optional[Dict[str, str]],
) -> str:
    if existing_text.strip() and tomllib is not None:
        tomllib.loads(existing_text)

    base = _strip_codex_section(existing_text)
    section = _render_codex_section(command, args, env)
    if base:
        return f"{base}\n\n{section}"
    return section


def _make_backup_path(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.{stamp}.bak")
    idx = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.{stamp}.{idx}.bak")
        idx += 1
    return candidate


def install_mcp_config(
    target: str,
    command: str,
    args: Sequence[str],
    config_path: Optional[str | os.PathLike[str]] = None,
    env: Optional[Dict[str, str]] = None,
    *,
    dry_run: bool = False,
    require_existing_dir: bool = False,
) -> Dict[str, Any]:
    """将 AIOS-Mail stdio MCP 配置幂等写入目标助手配置文件。

    返回值包含 ``target``、``label``、``format``、``config_path``、``backup_path``、``server_key``。
    当 ``dry_run=True`` 时仅做只读预览，绝不创建目录、备份或修改任何文件。
    """
    info = _get_target(target)
    canonical_target = info["name"]
    fmt = info["format"]
    path = _resolve_path(info, config_path)
    parent_exists = path.parent.exists()
    existed = path.exists()

    if require_existing_dir and not parent_exists:
        return {
            "target": canonical_target,
            "label": info["label"],
            "format": fmt,
            "config_path": str(path),
            "backup_path": None,
            "server_key": SERVER_KEY,
            "dry_run": dry_run,
            "skipped": True,
            "reason": "host_config_dir_not_found",
        }

    existing_text = path.read_text(encoding="utf-8") if existed else ""
    if fmt == "json":
        new_text = _merge_json(existing_text, command, args, env)
    else:
        new_text = _merge_toml(existing_text, command, args, env)

    if dry_run:
        return {
            "target": canonical_target,
            "label": info["label"],
            "format": fmt,
            "config_path": str(path),
            "backup_path": None,
            "server_key": SERVER_KEY,
            "dry_run": True,
            "existed": existed,
            "parent_exists": parent_exists,
            "changed": new_text != existing_text,
            "skipped": False,
        }

    backup_path: Optional[Path] = None
    if existed:
        backup_path = _make_backup_path(path)
        shutil.copy2(path, backup_path)

    _atomic_write_text(path, new_text)

    try:
        _validate_file(path, fmt)
    except Exception:
        if backup_path is not None and backup_path.exists():
            shutil.copy2(backup_path, path)
        elif not existed and path.exists():
            path.unlink()
        raise

    return {
        "target": canonical_target,
        "label": info["label"],
        "format": fmt,
        "config_path": str(path),
        "backup_path": str(backup_path) if backup_path is not None else None,
        "server_key": SERVER_KEY,
        "dry_run": False,
        "skipped": False,
    }
