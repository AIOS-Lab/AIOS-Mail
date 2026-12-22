"""Agent Mail CLI. Codex·逸影 2026-12-16."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import sys
import time
from contextlib import closing

from transport import ACCOUNT, Failure, connect, credential, verify, mark_read
from triage import analyze
from messages import compose, fetch, generation, get, listing, read, reports, save_part, search


def database():
    base = Path(os.environ.get("AGENT_MAIL_HOME") or
                Path(__file__).resolve().parents[3] / "runtime/state/mail")
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    db = sqlite3.connect(base / (hashlib.sha256(ACCOUNT.lower().encode()).hexdigest()[:20] + ".db"))
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sent(
          request_id TEXT PRIMARY KEY, message_id TEXT UNIQUE, recipient TEXT,
          submission TEXT, dsn_requested INTEGER, created INTEGER);
        CREATE TABLE IF NOT EXISTS events(
          seq INTEGER PRIMARY KEY, inbox_id TEXT, kind TEXT, request_id TEXT, observed INTEGER,
          UNIQUE(inbox_id,kind,request_id));
        CREATE TABLE IF NOT EXISTS cursor(gen TEXT PRIMARY KEY, uid INTEGER);
    """)
    return db


def status(db, key):
    row = db.execute("SELECT * FROM sent WHERE request_id=?", (key,)).fetchone()
    if not row:
        raise Failure("request_missing")
    events = [dict(x) for x in db.execute(
        "SELECT * FROM events WHERE request_id=? ORDER BY seq", (key,))]
    deliveries = [x["kind"] for x in events if x["kind"] != "reply"]
    return {**dict(row), "dsn_requested": bool(row["dsn_requested"]),
            "delivery": deliveries[-1] if deliveries else "unknown",
            "replies": [x["inbox_id"] for x in events if x["kind"] == "reply"], "events": events}


def send(db, args):
    key = args.request_id
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", key):
        raise Failure("invalid_request_id")
    if db.execute("SELECT 1 FROM sent WHERE request_id=?", (key,)).fetchone():
        raise Failure("duplicate_request", previous=status(db, key))
    if args.body is None and sys.stdin.isatty():
        raise Failure("body_or_stdin_required")
    body = args.body if args.body is not None else sys.stdin.buffer.read().decode("utf-8-sig")
    import nexus
    nexus.init(db)
    actor = getattr(args, "actor", None) or ("codex:" + os.environ["CODEX_THREAD_ID"]
        if os.getenv("CODEX_THREAD_ID") else "local:unspecified")
    ctx = getattr(args, "context", None) or {}
    if isinstance(ctx, str):
        ctx = json.loads(ctx)
    if not isinstance(ctx, dict) or len(json.dumps(ctx, ensure_ascii=False)) > 8192:
        raise Failure("invalid_nexus_context")
    ctx = dict(ctx)
    ctx.setdefault("goal", (args.subject or "邮件往来")[:200])
    ctx.setdefault("scope", "仅接收和分拣，其他操作须核实原授权")
    password = credential()
    original = None
    if args.command != "send":
        with connect("imap", password) as server:
            original = get(server, args.id)
    msg, dest = compose(args, body, original)
    with connect("smtp", password) as smtp:
        dsn = smtp.has_extn("dsn")
        # Commit before DATA. Crashes and lost replies must not trigger duplicate mail.
        try:
            with db:
                db.execute("INSERT INTO sent VALUES(?,?,?,?,?,?)",
                           (key, str(msg["Message-ID"]), dest, "unknown", int(dsn), int(time.time())))
                registered = nexus.register(db, key, actor, ctx)
                if not registered.get("ok"):
                    raise Failure("nexus_registration_failed")
        except sqlite3.IntegrityError:
            raise Failure("duplicate_request", previous=status(db, key)) from None
        try:
            refused = smtp.send_message(msg, from_addr=ACCOUNT, to_addrs=[dest],
                mail_options=["RET=HDRS"] if dsn else [],
                rcpt_options=["NOTIFY=SUCCESS,FAILURE,DELAY"] if dsn else [])
            state = "rejected" if refused else "accepted"
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException):
            state = "rejected"
        except OSError:
            state = "unknown"
        with db:
            db.execute("UPDATE sent SET submission=? WHERE request_id=?", (state, key))
        result = status(db, key)
        if state != "accepted":
            raise Failure("submission_" + state, **result)
        return result


def note(db, key, kind, request=""):
    db.execute("INSERT OR IGNORE INTO events(inbox_id,kind,request_id,observed) VALUES(?,?,?,?)",
               (key, kind, request, int(time.time())))


def linked(db, key, mid, sender, kind):
    mids = [mid] if isinstance(mid, str) else list(mid)
    matches = {}
    for value in set(mids):
        for row in db.execute("SELECT request_id,recipient FROM sent WHERE message_id=?", (value,)):
            if row["recipient"].casefold() == sender.casefold():
                matches[row["request_id"]] = row
    # Headers naming several different requests are evidence for triage, not a guess.
    if len(matches) == 1:
        note(db, key, kind, next(iter(matches)))


def muted_senders():
    path = Path(__file__).resolve().parents[3] / "runtime/config/mail.json"
    try:
        values = json.loads(path.read_text(encoding="utf-8")).get("muted_senders", [])
    except (OSError, ValueError, AttributeError):
        return set()
    return {v.strip().casefold() for v in values if isinstance(v, str) and "@" in v}


def bulk(msg, senders, muted):
    """Mailing-list or Master-muted mail is kept in the mailbox but never becomes a triage card."""
    if msg.get("List-Id") or msg.get("List-Unsubscribe"):
        return True
    return len(senders) == 1 and senders[0].addr_spec.casefold() in muted


def scan(db, server, gen, backfill=None):
    cursor = db.execute("SELECT uid FROM cursor WHERE gen=?", (gen,)).fetchone()
    if not cursor or backfill is not None:
        uids = search(server, "ALL")
        if backfill is None:
            # A changed UIDVALIDITY invalidates every old UID. Establish a fresh
            # baseline rather than replaying historical mail under new identities.
            prior = db.execute("SELECT 1 FROM cursor LIMIT 1").fetchone()
            backfill = 50 if not prior and db.execute("SELECT 1 FROM sent LIMIT 1").fetchone() else 0
        if not cursor:
            start = uids[-backfill-1] if len(uids) > backfill else 0
            with db:
                db.execute("INSERT OR IGNORE INTO cursor VALUES(?,?)", (gen, start))
        uids = uids[-backfill:] if backfill else []
    else:
        uids = [u for u in search(server, "UID", f"{cursor[0]+1}:*") if u > cursor[0]]
    muted = muted_senders() if uids else set()
    for uid in uids:
        key = f"{gen}:{uid}"
        try:
            msg, _ = fetch(server, uid)
            if msg.get_content_type() == "multipart/report":
                msg, _ = fetch(server, uid, True)
        except Failure as exc:
            if exc.info["error"] not in ("message_missing", "message_too_large"):
                raise
            with db:
                note(db, key, exc.info["error"])
                db.execute("UPDATE cursor SET uid=max(uid,?) WHERE gen=?", (uid, gen))
            continue
        senders = getattr(msg.get("From"), "addresses", ())
        with db:
            note(db, key, "inbox")
            if bulk(msg, senders, muted):
                note(db, key, "bulk")
            for mid, dest, kind in reports(msg):
                linked(db, key, mid, dest, kind)
            if len(senders) == 1:
                mids = re.findall(r"<[^<>\s]+>", " ".join(
                    str(msg.get(field, "")) for field in ("In-Reply-To", "References")))
                linked(db, key, mids, senders[0].addr_spec, "reply")
            db.execute("UPDATE cursor SET uid=max(uid,?) WHERE gen=?", (uid, gen))
    return len(uids)


def events(db, after):
    return [dict(x) for x in db.execute("SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT 500", (after,))]


def emit(result):
    print(json.dumps({"ok": True, **result}, ensure_ascii=False), flush=True)


def watch(db, args):
    after = db.execute("SELECT coalesce(max(seq),0) FROM events").fetchone()[0]
    backfill = args.backfill
    while True:
        try:
            with connect("imap", credential()) as server:
                gen = generation(server)
                while True:
                    count = scan(db, server, gen, backfill)
                    backfill = None
                    while True:
                        batch = events(db, after)
                        emit({"scanned": count, "events": batch})
                        if batch:
                            after = batch[-1]["seq"]
                        if len(batch) < 500:
                            break
                    if args.once:
                        return
                    time.sleep(args.interval)
        except Failure as exc:
            if args.once or exc.info["error"] != "disconnected":
                raise
            emit({**exc.info, "retry_in_seconds": args.interval})
            time.sleep(args.interval)


def parser():
    p = argparse.ArgumentParser(description="Agent Mail · 阿里云个人邮�?· UTF-8 JSON")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="Windows 系统窗口首次配置，两个协议都通过后才保存")
    sub.add_parser("check", help="独立检查 IMAP 和 SMTP，不发信")
    ls = sub.add_parser("list", help="只读查询 INBOX")
    ls.add_argument("--from", dest="sender", default="")
    ls.add_argument("--subject", default="")
    ls.add_argument("--since", type=datetime.date.fromisoformat)
    ls.add_argument("--before", type=datetime.date.fromisoformat)
    ls.add_argument("--unread", action="store_true")
    ls.add_argument("--before-uid", type=int)
    ls.add_argument("--limit", type=int, default=20)
    sub.add_parser("read", help="只读正文和附件清理").add_argument("id")
    sub.add_parser("mark_read", help="显式标记单封邮件为已读").add_argument("id")
    save = sub.add_parser("attachment", help="按编号另存单个附件，不覆盖")
    save.add_argument("id")
    save.add_argument("index", type=int)
    save.add_argument("--output", required=True)
    for name, desc in (("send", "发信"), ("reply", "回复"), ("forward", "转发原信 .eml 附件")):
        cmd = sub.add_parser(name, help=desc)
        if name != "send":
            cmd.add_argument("id")
        if name == "reply":
            cmd.add_argument("--expect-to", required=True, help="核对回复目标地址")
            cmd.set_defaults(to=None)
        else:
            cmd.add_argument("--to", required=True)
        cmd.add_argument("--subject", required=name == "send")
        cmd.add_argument("--request-id", required=True, help="每次发送的唯一任务号，重复调用不会重发")
        cmd.add_argument("--actor", help="Nexus 宿主:会话")
        cmd.add_argument("--context", help="仅本机保存的脱敏委托摘要 JSON")
        cmd.add_argument("--attach", type=Path, action="append", default=[])
        cmd.add_argument("--html", action="store_true")
        cmd.add_argument("--body", help="缺省从 UTF-8 标准输入读取")
    w = sub.add_parser("watch", help="监听新邮件、关联回复和投递通知，输出 JSON")
    w.add_argument("--interval", type=int, default=60)
    w.add_argument("--once", action="store_true")
    w.add_argument("--backfill", type=int, help="本次回看最近 N 封")
    s = sub.add_parser("status", help="本地发信状态与回信")
    s.add_argument("request_id")
    s.add_argument("--refresh", action="store_true", help="查询前同�?INBOX")
    sub.add_parser("events", help="本地事件记录").add_argument("--after", type=int, default=0)
    return p


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    p = parser()
    a = p.parse_args()
    try:
        if a.command in ("setup", "check"):
            result = verify(a.command == "setup")
            emit(result)
            return 0 if result["ok"] else 1
        if a.command in ("read", "list", "attachment", "mark_read"):
            if a.command == "list" and not 1 <= a.limit <= 500:
                raise Failure("invalid_limit")
            with connect("imap", credential()) as server:
                if a.command == "list":
                    result = listing(server, a)
                elif a.command == "read":
                    result = read(server, a.id)
                else:
                    result = save_part(server, a)
                emit(result)
            return 0
        with closing(database()) as db:
            if a.command == "watch":
                if a.interval < 10 or (a.backfill is not None and a.backfill < 0):
                    raise Failure("invalid_watch_options")
                watch(db, a)
            elif a.command == "status":
                result = status(db, a.request_id)
                if a.refresh:
                    with connect("imap", credential()) as server:
                        scan(db, server, generation(server))
                    result = status(db, a.request_id)
                emit(result)
            elif a.command == "events":
                emit({"events": events(db, a.after)})
            else:
                emit(send(db, a))
    except Failure as exc:
        emit(exc.info)
        return 1
    except (ValueError, OSError, sqlite3.Error, LookupError, TypeError) as exc:
        emit({"ok": False, "error": type(exc).__name__})
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
