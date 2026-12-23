#!/usr/bin/env python3
"""AgentMail 统一 CLI —— 支持桌面无头模式、草稿/附件发送、以及多宿主 MCP 自动安装。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import mcp_installer
CONFIG_DIR = Path(os.environ.get("AGENT_MAIL_HOME", ROOT / "runtime"))
STATE_DIR = CONFIG_DIR / "state"
DRAFT_DB = STATE_DIR / "drafts.db"
PROVIDERS_PATH = ROOT / "config" / "providers.json"


def _init_drafts() -> sqlite3.Connection:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DRAFT_DB)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS drafts (
            draft_id TEXT PRIMARY KEY,
            to_addr TEXT NOT NULL,
            cc_addr TEXT DEFAULT '',
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            attachments_json TEXT DEFAULT '[]',
            reply_to_id TEXT DEFAULT '',
            status TEXT DEFAULT 'draft',
            request_id TEXT DEFAULT '',
            created_at INTEGER NOT NULL
        )"""
    )
    return conn


def _detect_provider(email: str) -> dict | None:
    if "@" not in email:
        return None
    domain = email.split("@", 1)[1].strip().lower()
    data = json.loads(PROVIDERS_PATH.read_text(encoding="utf-8"))
    for p in data.get("providers", []):
        if domain in [d.lower() for d in p.get("domains", [])]:
            return p
    return None


def _validate_attachments(paths: list[str], max_bytes: int = 25 * 1024 * 1024) -> list[dict]:
    items = []
    for raw in paths or []:
        p = Path(raw).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"附件不存在: {p}")
        size = p.stat().st_size
        if size > max_bytes:
            raise ValueError(f"附件超过上限 ({size} > {max_bytes}): {p.name}")
        h = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        items.append({"path": str(p), "name": p.name, "size": size, "sha256_16": h})
    return items


def cmd_detect(args: argparse.Namespace) -> None:
    p = _detect_provider(args.email)
    if not p:
        print(json.dumps({"found": False, "email": args.email, "hint": "未命中预设，将尝试自动探测 imap./smtp. 或手动填服务器"}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"found": True, "provider": p}, ensure_ascii=False, indent=2))


def cmd_draft_create(args: argparse.Namespace) -> None:
    atts = _validate_attachments(args.attach or [])
    draft_id = "dr_" + uuid.uuid4().hex[:10]
    with _init_drafts() as conn:
        conn.execute(
            "INSERT INTO drafts (draft_id, to_addr, cc_addr, subject, body, attachments_json, reply_to_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (draft_id, args.to, args.cc or "", args.subject, args.body, json.dumps(atts, ensure_ascii=False), args.reply_to or "", int(time.time())),
        )
    print(json.dumps({"ok": True, "draft_id": draft_id, "status": "draft", "to": args.to, "subject": args.subject, "attachments": atts}, ensure_ascii=False, indent=2))


def cmd_draft_list(_: argparse.Namespace) -> None:
    with _init_drafts() as conn:
        rows = [dict(r) for r in conn.execute("SELECT draft_id, to_addr, subject, status, attachments_json, created_at FROM drafts ORDER BY created_at DESC LIMIT 50")]
    for r in rows:
        r["attachments"] = json.loads(r.pop("attachments_json") or "[]")
    print(json.dumps({"ok": True, "drafts": rows}, ensure_ascii=False, indent=2))


def cmd_mcp_install(args: argparse.Namespace) -> None:
    command = sys.executable
    server_args = ["-B", str(ROOT / "mcp" / "server.py")]
    all_targets = [item["name"] for item in mcp_installer.list_targets()]
    is_all = args.host == "all"
    chosen = all_targets if is_all else [mcp_installer.normalize_target(args.host)]

    results = []
    for host in chosen:
        try:
            res = mcp_installer.install_mcp_config(
                host,
                command,
                server_args,
                config_path=args.config_path if not is_all else None,
                dry_run=args.dry_run,
                require_existing_dir=is_all,
            )
            results.append({"host": res["target"], "ok": True, **res})
        except Exception as exc:
            results.append({"host": host, "ok": False, "error": str(exc), "dry_run": args.dry_run})

    overall_ok = all(item.get("ok") for item in results)
    print(json.dumps({"ok": overall_ok, "results": results}, ensure_ascii=False, indent=2))


def main() -> None:
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8")
            except Exception:
                pass

    parser = argparse.ArgumentParser(prog="agentmail", description="AgentMail 统一命令行（无头 CLI / MCP 安装 / 预设探测）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_det = sub.add_parser("detect", help="根据邮箱域名识别内置 IMAP/SMTP 预设与授权路径")
    p_det.add_argument("email")
    p_det.set_defaults(func=cmd_detect)

    p_dc = sub.add_parser("draft-create", help="创建待发送邮件草稿（附件只传本地路径）")
    p_dc.add_argument("--to", required=True)
    p_dc.add_argument("--cc", default="")
    p_dc.add_argument("--subject", required=True)
    p_dc.add_argument("--body", required=True)
    p_dc.add_argument("--reply-to", default="")
    p_dc.add_argument("--attach", action="append", help="本地附件绝对路径，可多次传入")
    p_dc.set_defaults(func=cmd_draft_create)

    p_dl = sub.add_parser("draft-list", help="列出本地草稿箱")
    p_dl.set_defaults(func=cmd_draft_list)

    p_mi = sub.add_parser("mcp-install", help="安全合并写入 AIOS-Mail MCP 配置（自动时间戳备份、临时文件原子替换、写后校验与回滚）")
    p_mi.add_argument(
        "--host",
        default="all",
        choices=["all", "codex", "claude_code", "claude", "cursor", "workbuddy", "antigravity"],
        help="推荐明确指定当前使用的单个宿主；传 all 时仅处理本机已存在配置目录的宿主",
    )
    p_mi.add_argument("--config-path", default=None, help="可选：自定义配置文件路径（仅单宿主时生效）")
    p_mi.add_argument("--dry-run", action="store_true", help="仅只读预览，不创建备份、不修改任何文件")
    p_mi.set_defaults(func=cmd_mcp_install)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
