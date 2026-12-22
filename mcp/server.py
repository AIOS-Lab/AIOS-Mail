#!/usr/bin/env python3
"""Zero-dependency stdio MCP server for the AIOS-Mail core service."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from provider_config import load_provider_config  # noqa: E402
from service import MailService, ServiceError  # noqa: E402


TOOLS = [
    {
        "name": "mail_provider_detect",
        "description": "根据邮箱地址识别内置服务商预设，不读取或索取凭据。",
        "inputSchema": {
            "type": "object",
            "properties": {"email": {"type": "string", "description": "邮箱地址"}},
            "required": ["email"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_status",
        "description": "读取本地账号状态、未读数和最近同步错误。",
        "inputSchema": {
            "type": "object",
            "properties": {"account_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_list",
        "description": "按账号、发件人、主题和未读状态列出本地邮件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "sender": {"type": "string"},
                "subject": {"type": "string"},
                "unread": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "offset": {"type": "integer", "minimum": 0},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_read",
        "description": "读取邮件的安全纯文本、头部和附件元数据。",
        "inputSchema": {
            "type": "object",
            "properties": {"message_id": {"type": "string"}},
            "required": ["message_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_mark_read",
        "description": "显式更新本地邮件的已读状态。",
        "inputSchema": {
            "type": "object",
            "properties": {"message_id": {"type": "string"}, "read": {"type": "boolean"}},
            "required": ["message_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_draft_create",
        "description": "创建本地草稿，不会立即外发。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "to": {"type": ["string", "array"], "items": {"type": "string"}},
                "cc": {"type": ["string", "array"], "items": {"type": "string"}},
                "bcc": {"type": ["string", "array"], "items": {"type": "string"}},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "reply_to_message_id": {"type": "string"},
                "request_id": {"type": "string"},
                "attachments": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["to", "subject", "body"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_draft_list",
        "description": "列出本地草稿和附件元数据。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "offset": {"type": "integer", "minimum": 0},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_draft_read",
        "description": "读取草稿正文、收件人和附件元数据。",
        "inputSchema": {
            "type": "object",
            "properties": {"draft_id": {"type": "string"}},
            "required": ["draft_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_draft_update",
        "description": "更新本地草稿字段和附件清单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {"type": "string"},
                "to": {"type": ["string", "array"], "items": {"type": "string"}},
                "cc": {"type": ["string", "array"], "items": {"type": "string"}},
                "bcc": {"type": ["string", "array"], "items": {"type": "string"}},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "attachments": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["draft_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_send_draft",
        "description": "按确认和请求幂等键提交草稿发送。当前核心服务返回安全的 send_not_ready 状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {"type": "string"},
                "confirmed": {"type": "boolean", "const": True},
                "request_id": {"type": "string"},
            },
            "required": ["draft_id", "confirmed", "request_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_task_status",
        "description": "查询发送请求的本地状态和回执。",
        "inputSchema": {
            "type": "object",
            "properties": {"request_id": {"type": "string"}},
            "required": ["request_id"],
            "additionalProperties": False,
        },
    },
]

_OPERATION_NAMES = {
    "mail_status": "mail.status",
    "mail_list": "mail.list",
    "mail_read": "mail.read",
    "mail_mark_read": "mail.mark_read",
    "mail_draft_create": "mail.draft.create",
    "mail_draft_list": "mail.draft.list",
    "mail_draft_read": "mail.draft.read",
    "mail_draft_update": "mail.draft.update",
    "mail_send_draft": "mail.send_draft",
    "mail_task_status": "mail.task_status",
}


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _error_payload(error: Exception) -> dict[str, Any]:
    if isinstance(error, ServiceError):
        return {"code": error.code}
    if isinstance(error, (KeyError, TypeError, ValueError)):
        return {"code": "invalid_arguments"}
    return {"code": "internal_error"}


def _provider_detect(args: dict[str, Any]) -> dict[str, Any]:
    email = args.get("email")
    if not isinstance(email, str) or not email.strip():
        raise ServiceError("invalid_email")
    return load_provider_config(email.strip())


def _handle_call(service: MailService, name: Any, args: Any) -> dict[str, Any]:
    if not isinstance(name, str) or name not in _OPERATION_NAMES and name != "mail_provider_detect":
        raise ServiceError("unknown_tool")
    if not isinstance(args, dict):
        raise ServiceError("invalid_arguments")
    if name == "mail_provider_detect":
        return _provider_detect(args)
    if name == "mail_send_draft" and args.get("confirmed") is not True:
        raise ServiceError("confirmation_required")
    return service.handle(_OPERATION_NAMES[name], args)


def _reply(req_id: Any, result: Any = None, *, error: dict[str, Any] | None = None, tool_result: bool = False) -> None:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id}
    if error is not None:
        message["result"] = {"isError": True, "content": [{"type": "text", "text": _json_text(error)}]}
    elif tool_result:
        message["result"] = {"content": [{"type": "text", "text": _json_text(result)}]}
    else:
        message["result"] = result
    sys.stdout.write(_json_text(message) + "\n")
    sys.stdout.flush()


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    service = MailService()
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(request, dict):
                continue
            method = request.get("method")
            req_id = request.get("id")
            if method == "initialize":
                _reply(req_id, {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agent-mail", "version": "0.1.0"},
                })
            elif method == "tools/list":
                _reply(req_id, {"tools": TOOLS})
            elif method == "tools/call":
                params = request.get("params")
                if not isinstance(params, dict):
                    params = {}
                try:
                    result = _handle_call(service, params.get("name"), params.get("arguments", {}))
                except Exception as error:
                    _reply(req_id, error=_error_payload(error))
                else:
                    _reply(req_id, result, tool_result=True)
            elif req_id is not None:
                _reply(req_id, {})
    finally:
        service.close()


if __name__ == "__main__":
    main()
