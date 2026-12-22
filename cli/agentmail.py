#!/usr/bin/env python3
"""AgentMail 统一 CLI —— 支持桌面无头模式、草稿/附件发送、以及多宿主 MCP 自动安装。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
    entry = {
        "command": sys.executable,
        "args": ["-B", str(ROOT / "mcp" / "server.py")],
    }
    home = Path.home()
    targets = {
        "cursor": home / ".cursor" / "mcp.json",
        "antigravity": home / ".gemini" / "antigravity" / "mcp_config.json",
    }
    chosen = list(targets.keys()) if args.host == "all" else [args.host]
    results = []
    for host in chosen:
        if host not in targets:
            results.append({"host": host, "ok": False, "hint": f"请使用官方 CLI: {host} mcp add agent-mail -- {entry['command']} -B {entry['args'][1]}"})
            continue
        cfg_path = targets[host]
        if not cfg_path.parent.exists():
            results.append({"host": host, "ok": False, "reason": "host_config_dir_not_found"})
            continue
        data = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
        if cfg_path.exists():
            shutil.copy2(cfg_path, cfg_path.with_suffix(cfg_path.suffix + ".bak"))
        data.setdefault("mcpServers", {})["agent-mail"] = entry
        if not args.dry_run:
            cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        results.append({"host": host, "ok": True, "path": str(cfg_path), "dry_run": args.dry_run})
    print(json.dumps({"ok": True, "results": results}, ensure_ascii=False, indent=2))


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

    p_mi = sub.add_parser("mcp-install", help="自动将 AgentMail MCP 合并写入本机宿主配置（先备份）")
    p_mi.add_argument("--host", default="all", choices=["all", "cursor", "antigravity", "codex", "claude"])
    p_mi.add_argument("--dry-run", action="store_true")
    p_mi.set_defaults(func=cmd_mcp_install)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
