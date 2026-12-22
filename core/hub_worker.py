"""Hub owns this child through stdin. No timer or public socket here."""
import json
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import agent_mail as mail
from messages import generation, refresh, search
from transport import Failure, connect, credential


def prewarm_unread_cache(db, max_items=8):
    """收到新邮件后后台自动预拉正文并转译英文邮件，写入 mail-triage-cache.json。"""
    try:
        import os
        import subprocess
        import triage
        cache = triage.load_cache()
        # 从本地 mail SQLite 读取最新未读 inbox id（无新依赖、不额外打 IMAP 搜索）
        rows = db.execute("SELECT id, subject FROM inbox ORDER BY id DESC LIMIT 30").fetchall()
    except Exception:
        return 0
    if not rows:
        return 0
    done = 0
    child_env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    triage_script = str(Path(__file__).with_name("triage.py"))
    for row in rows:
        if done >= max_items:
            break
        mid = str(row[0])
        cached = cache.get(mid)
        if isinstance(cached, dict) and cached.get("body"):
            # 英文邮件若此前未拿到译注则跳过避免重复打爆网关
            continue
        try:
            payload = json.dumps({"command": "analyze", "id": mid}).encode("utf-8")
            subprocess.run(
                [sys.executable, triage_script],
                input=payload,
                capture_output=True,
                timeout=60,
                env=child_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            done += 1
        except Exception:
            continue
    return done


def poll(db, server, gen=None):
    # Minimal databases used by notification consumers do not own Nexus state.
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    nexus = None
    if {"sent", "cursor", "events"} <= tables:
        import nexus
        nexus.init(db)
    if server is not None:
        gen = refresh(server)
    mail.scan(db, server, gen)
    if nexus is not None:
        nexus.sync(db)
    unread = len(search(server, "UNSEEN"))
    with db:
        db.execute("INSERT OR IGNORE INTO mail_notice VALUES(1,(SELECT coalesce(max(seq),0) FROM events))")
        count = db.execute("""SELECT count(DISTINCT inbox_id) FROM events
            WHERE kind='inbox' AND seq>(SELECT pos FROM mail_notice WHERE id=1)""").fetchone()[0]
        db.execute("UPDATE mail_notice SET pos=(SELECT coalesce(max(seq),0) FROM events) WHERE id=1")
    prewarmed = prewarm_unread_cache(db, max_items=8)
    return {"ok": True, "unread": unread, "new": count, "prewarmed": prewarmed, "checked": int(time.time())}


def ownership_notice(db):
    """One tray digest per observed claim batch; skip obsolete owners."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS nexus_tray(id INTEGER PRIMARY KEY, pos INTEGER)")
        db.execute("INSERT OR IGNORE INTO nexus_tray VALUES(1,0)")
        rows = db.execute("""SELECT DISTINCT t.task_id,t.owner,t.claimed_at
            FROM nexus_log l JOIN nexus_tasks t USING(task_id)
            WHERE l.seq>(SELECT pos FROM nexus_tray WHERE id=1)
            AND l.kind IN ('claim','revise') AND t.status='claimed'
            AND t.lease_until>? AND t.claimed_at=l.at AND t.owner=l.actor
            ORDER BY t.claimed_at DESC""",(int(time.time()),)).fetchall()
        db.execute("UPDATE nexus_tray SET pos=(SELECT coalesce(max(seq),0) FROM nexus_log)")
        if rows:
            host = rows[0][1].split(':')[0]
            if not host.isascii() or not host.replace('-','').replace('_','').isalnum():
                host = 'Agent'
            from datetime import datetime, timezone, timedelta
            stamp = datetime.fromtimestamp(rows[0][2],timezone(timedelta(hours=8)))
            return f"{host[:32]} 于 {stamp:%m-%d %H:%M:%S} 接手。本轮共 {len(rows)} 项，详见收件箱。"
        return ""


def run():
    home = Path(__file__).resolve().parents[3] / "runtime/state/mail"
    home.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        db = stack.enter_context(mail.closing(mail.database()))
        db.execute("CREATE TABLE IF NOT EXISTS mail_notice(id INTEGER PRIMARY KEY,pos INTEGER NOT NULL)")
        session = stack.enter_context(ExitStack())
        server = None
        blocked = None
        for line in sys.stdin:
            if line.strip() == "refresh":
                blocked = None
            try:
                if blocked:
                    raise Failure(blocked)
                if not server:
                    server = session.enter_context(connect("imap", credential()))
                    gen = generation(server)
                data = poll(db, server, gen)
                data["ownership"] = ownership_notice(db)
            except Exception as exc:
                session.close()
                server = None
                error = exc.info["error"] if isinstance(exc, Failure) else type(exc).__name__
                if error in {"authentication_rejected", "setup_required", "tls_error"}:
                    blocked = error
                data = {"ok": False, "error": error, "new": 0}
            tmp = home / "status.tmp"
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(home / "status.json")
            print(json.dumps(data), flush=True)


if __name__ == "__main__":
    run()
