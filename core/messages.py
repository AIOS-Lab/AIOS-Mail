"""MIME and read-only inbox operations. Codex·逸影 2026-12-16."""
import email.policy
import mimetypes
import re
from email.headerregistry import Address
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid
from pathlib import Path

from transport import ACCOUNT, Failure

HEADERS = "FROM TO SUBJECT DATE MESSAGE-ID IN-REPLY-TO REFERENCES CONTENT-TYPE LIST-ID LIST-UNSUBSCRIBE"
MAX_BYTES = 40 * 1024 * 1024


def refresh(server):
    """Refresh the selected mailbox before trusting cached UID state."""
    if hasattr(server, "refresh"):
        server.refresh()
    else:
        status, _ = server.select("INBOX", readonly=True)
        if status != "OK":
            raise Failure("inbox_unavailable")
    return generation(server)


def generation(server):
    _, values = server.response("UIDVALIDITY")
    if not values or not values[0] or not values[0].isdigit():
        raise Failure("uidvalidity_missing")
    return values[0].decode()


def fetch(server, uid, full=False):
    # Request a bounded literal. Never treat a truncated MIME message as complete.
    part = f"BODY.PEEK[]<0.{MAX_BYTES+1}>" if full else f"BODY.PEEK[HEADER.FIELDS ({HEADERS})]"
    status, data = server.uid("FETCH", str(uid), f"(UID FLAGS {part})")
    if status != "OK":
        raise Failure("fetch_failed", uid=uid)
    for i, item in enumerate(data):
        if isinstance(item, tuple):
            desc, raw = item
            if i + 1 < len(data) and isinstance(data[i+1], bytes):
                desc += b" " + data[i+1]
            if not re.search(rb"\bUID\s+" + str(uid).encode() + rb"\b", desc, re.I):
                continue
            if len(raw) > MAX_BYTES:
                raise Failure("message_too_large", uid=uid)
            msg = BytesParser(policy=email.policy.default).parsebytes(raw)
            return msg, b"\\seen" not in desc.lower()
    raise Failure("message_missing", uid=uid)


def get(server, key):
    match = re.fullmatch(r"(\d+):([1-9]\d*)", key)
    if not match or generation(server) != match[1]:
        raise Failure("invalid_or_stale_id")
    return fetch(server, int(match[2]), True)[0]


def summary(key, msg, unread):
    return {"id": key, "unread": unread, **{
        field.lower().replace("-", "_"): str(msg.get(field, ""))
        for field in ("From", "To", "Subject", "Date", "Message-ID", "In-Reply-To")}}


def content(msg):
    result = {}
    for kind in ("plain", "html"):
        body = msg.get_body(preferencelist=(kind,))
        if body and body.get_content_maintype() == "text":
            try:
                result[kind] = body.get_content()
            except (UnicodeError, LookupError):
                result[kind] = (body.get_payload(decode=True) or b"").decode("utf-8", "replace")
    return result


def attachments(msg):
    return [p for p in msg.walk() if p is not msg and
            (p.get_filename() or p.is_attachment() or p.get_content_type() == "message/rfc822")
            and (not p.is_multipart() or p.get_content_type() == "message/rfc822")]


def read(server, key):
    msg = get(server, key)
    return {"id": key, **content(msg), "attachments": [
        {"index": i, "name": part.get_filename(), "type": part.get_content_type()}
        for i, part in enumerate(attachments(msg))],
        "headers": {field: str(msg.get(field, "")) for field in ("From", "To", "Subject", "Date", "Message-ID")}}


def save_part(server, args):
    parts = attachments(get(server, args.id))
    if not 0 <= args.index < len(parts):
        raise Failure("attachment_missing")
    part = parts[args.index]
    raw = part.get_payload(0).as_bytes() if part.is_multipart() else part.get_payload(decode=True)
    with Path(args.output).open("xb") as dest:
        dest.write(raw)
    return {"saved_bytes": len(raw)}


def search(server, *criteria):
    status, data = server.uid("SEARCH", None, *criteria)
    if status != "OK" or not data or not isinstance(data[0], bytes):
        raise Failure("search_failed")
    return sorted({int(x) for x in data[0].split()})


def day(value):
    return f"{value.day:02}-{'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[value.month-1]}-{value.year}"


def listing(server, args):
    gen = generation(server)
    criteria = []
    if args.since:
        criteria += ["SINCE", day(args.since)]
    if args.before:
        criteria += ["BEFORE", day(args.before)]
    if args.unread:
        criteria.append("UNSEEN")
    uids = search(server, *(criteria or ["ALL"]))
    items = []
    for uid in reversed(uids):
        if args.before_uid and uid >= args.before_uid:
            continue
        msg, unread = fetch(server, uid)
        item = summary(f"{gen}:{uid}", msg, unread)
        if args.sender.casefold() not in item["from"].casefold():
            continue
        if args.subject.casefold() not in item["subject"].casefold():
            continue
        items.append(item)
        if len(items) == args.limit:
            break
    return {"messages": items}


def address(value):
    if not value or not value.isascii() or any(ord(c) <= 32 for c in value):
        raise Failure("invalid_address")
    try:
        addr = Address(addr_spec=value)
    except (ValueError, IndexError, email.errors.MessageError):
        raise Failure("invalid_address") from None
    if not addr.username or not addr.domain or addr.addr_spec != value:
        raise Failure("invalid_address")
    return value


def compose(args, body, original=None):
    msg = EmailMessage()
    dest, subject = args.to, args.subject
    if args.command == "reply":
        target = original.get("Reply-To") or original.get("From")
        choices = getattr(target, "addresses", ())
        if len(choices) != 1:
            raise Failure("ambiguous_reply_address")
        dest = choices[0].addr_spec
        if dest.casefold() != args.expect_to.casefold():
            raise Failure("reply_address_mismatch")
        subject = subject or "Re: " + str(original.get("Subject", ""))
        mid = str(original.get("Message-ID", ""))
        if mid:
            msg["In-Reply-To"] = mid
            msg["References"] = (str(original.get("References", "")) + " " + mid).strip()
    elif args.command == "forward":
        subject = subject or "Fwd: " + str(original.get("Subject", ""))
    if not subject or not subject.strip() or re.search(r"[\r\n]", subject):
        raise Failure("invalid_subject")
    if not body.strip() and args.command != "forward":
        raise Failure("empty_body")
    msg["From"], msg["To"], msg["Subject"] = address(ACCOUNT), address(dest), subject
    domain = (account.split("@")[-1] if "@" in locals().get("account", "") else "localhost")
    msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid(domain=domain)
    msg.set_content(body, subtype="html" if args.html else "plain", cte="base64")
    if args.command == "forward":
        msg.add_attachment(original, filename="forwarded.eml")
    for path in args.attach:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise Failure("invalid_attachment")
        major, minor = (mimetypes.guess_type(path.name)[0] or "application/octet-stream").split("/", 1)
        msg.add_attachment(path.read_bytes(), maintype=major, subtype=minor, filename=path.name)
    if len(msg.as_bytes(policy=email.policy.SMTP)) > MAX_BYTES:
        raise Failure("message_too_large")
    return msg, dest


def reports(msg):
    if msg.get_content_type() != "multipart/report":
        return
    mid = None
    recipients = []
    for part in msg.iter_parts():
        kind = part.get_content_type()
        if kind == "message/rfc822" and part.is_multipart():
            mid = part.get_payload(0).get("Message-ID")
        elif kind == "text/rfc822-headers":
            mid = BytesParser(policy=email.policy.default).parsebytes(part.get_payload(decode=True) or b"").get("Message-ID")
        elif kind == "message/delivery-status" and part.is_multipart():
            for row in part.get_payload()[1:]:
                dest = str(row.get("Final-Recipient", "")).partition(";")[2].strip()
                action = str(row.get("Action", "")).strip().lower()
                if action in {"delivered", "delayed", "failed", "expanded", "relayed"}:
                    recipients.append((dest, action))
    if mid:
        for dest, action in recipients:
            yield str(mid).strip(), dest, action
