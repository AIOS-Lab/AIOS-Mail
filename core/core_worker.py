"""UTF-8 JSONL bridge for the local AIOS-Mail core service."""
from __future__ import annotations

import json
import sys
from typing import Any

from service import MailService, ServiceError


def _safe_error(error: Exception) -> dict[str, str]:
    if isinstance(error, ServiceError):
        return {"code": error.code}
    return {"code": "internal_error"}


def _response(request_id: Any, data: dict[str, Any] | None = None, error: dict[str, str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": error is None, "request_id": request_id}
    if error is None:
        result["data"] = data or {}
    else:
        result["error"] = error
    return result


def handle_line(line: str, service: MailService) -> dict[str, Any] | None:
    if not line.strip():
        return None
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        return _response(None, error={"code": "invalid_json"})
    if not isinstance(request, dict):
        return _response(None, error={"code": "invalid_request"})
    request_id = request.get("request_id")
    operation = request.get("op")
    args = request.get("args", {})
    if not isinstance(operation, str) or not operation:
        return _response(request_id, error={"code": "invalid_command"})
    try:
        data = service.handle(operation, args)
        return _response(request_id, data=data)
    except Exception as error:
        return _response(request_id, error=_safe_error(error))


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    service = MailService()
    try:
        for line in sys.stdin:
            response = handle_line(line, service)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False, sort_keys=True) + "\n")
                sys.stdout.flush()
    finally:
        service.close()


if __name__ == "__main__":
    main()
