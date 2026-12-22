"""Read-only desktop view. Do not pass remote HTML or active content to WebView."""
import json
import sys
from contextlib import closing
from html.parser import HTMLParser
from types import SimpleNamespace
from messages import listing, read
from transport import ACCOUNT, Failure, connect, credential


def local_ownership():
    """Return only display metadata; never expose handoff text or mail bodies."""
    import agent_mail
    import nexus
    with closing(agent_mail.database()) as db:
        result = nexus.snapshot(db)
    if not result.get("ok"):
        return {"ok": False, "error": "nexus_unavailable"}
    fields = ("task_id", "status", "version", "owner", "claimed_at", "updated_at", "inbox_ids", "pending_owner", "lease_expired")
    # Existing desktop builds render the owner string verbatim. Distinguish
    # subsequent local work from the original acceptance on the same message.
    for task in result.get("tasks", []):
        if task.get("stage"):
            task["owner"] = f"{task.get('owner') or '待接手'} · 后续阶段 {task['stage'][:48]}"
    return {"ok": True, "seq": result.get("seq", 0),
            "tasks": [{key: task.get(key) for key in fields} for task in result.get("tasks", [])]}


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "template"):
            self.hidden += 1
        if tag in ("p", "br", "div", "tr", "li", "hr", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "template"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def view(server, key, unread, before):
    if not key:
        opts = SimpleNamespace(unread=unread, before_uid=before, since=None, before=None,
                               sender="", subject="", limit=16)
        rows = listing(server, opts)["messages"]
        return {"account": ACCOUNT, "messages": rows[:15], "more": len(rows) > 15}
    msg = read(server, key)
    body = msg.get("plain", "")
    if not body.strip():
        parser = Text()
        parser.feed(msg.get("html", ""))
        parser.close()
        body = "\n".join(s.strip() for s in "".join(parser.parts).splitlines() if s.strip())
    return {"id": key, "body": body[:120000], "truncated": len(body) > 120000,
            "attachments": [p["name"] or p["type"] for p in msg["attachments"]]}


if __name__ == "__main__":
    try:
        if sys.argv[1] == "nexus":
            result = local_ownership()
        else:
            with connect("imap", credential()) as conn:
                result = view(conn, sys.argv[1], sys.argv[2] == "unread", int(sys.argv[3]) or None)
    except Failure as exc:
        result = exc.info
    except Exception:
        result = {"error": "read_failed"}
    print(json.dumps(result, ensure_ascii=True))
