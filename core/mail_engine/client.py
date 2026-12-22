"""DSH-compatible library adapter. Codex·逸影 2026-12-16."""
import base64
import email.policy
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading

from transport import Failure

BRIDGE = Path(__file__).with_name("bridge.cjs")


def _read(stream, replies):
    for line in stream:
        replies.put(line)
    replies.put(None)


class Engine:
    def __init__(self, protocol, account, password):
        self.protocol = protocol
        node = shutil.which("node")
        if not node:
            raise Failure("node_required")
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"PATH","SYSTEMROOT","SYSTEMDRIVE","TEMP","TMP","WINDIR","USERPROFILE","HOME"}}
        self.process = subprocess.Popen([node, str(BRIDGE)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.replies = queue.Queue()
        self.reader = threading.Thread(target=_read, args=(self.process.stdout, self.replies), daemon=True)
        self.reader.start()
        try:
            self.info = self.call("open", protocol=protocol, account=account, password=password)
            self.capabilities = ("IDLE",) if self.info.get("idle") else ()
        except BaseException:
            self.close()
            raise

    def call(self, op, **data):
        try:
            self.process.stdin.write(json.dumps(dict(op=op, **data)).encode()+b"\n")
            self.process.stdin.flush()
            raw = self.replies.get(timeout=55)
            if not raw:
                raise Failure("engine_exited" if op == "open" else "disconnected", stage=op)
            reply = json.loads(raw)
        except (queue.Empty, OSError, ValueError):
            raise Failure("disconnected", stage=op) from None
        if not reply.pop("ok"):
            raise Failure(reply.pop("error"), protocol=self.protocol, **reply)
        return reply

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=1)
        self.process.stdout.close()

    def has_extn(self, name):
        return name == "dsn" and self.info.get("dsn", False)

    def send_message(self, msg, from_addr, to_addrs, mail_options, rcpt_options):
        raw = msg.as_bytes(policy=email.policy.SMTP)
        try:
            response = self.call("send", sender=from_addr, to=to_addrs[0],
                                 dsn=bool(mail_options), raw=base64.b64encode(raw).decode())
        except Failure as exc:
            if exc.info.get("smtp_code", 0) >= 400:
                return {to_addrs[0]: exc.info["smtp_code"]}
            raise ConnectionError() from None
        return {} if response["accepted"] else {to_addrs[0]: 0}

    def mark_read(self, uid):
        uid = int(uid)
        if uid <= 0:
            raise Failure("invalid_uid")
        return self.call("mark_read", uid=uid)

    def refresh(self):
        self.info.update(self.call("refresh"))

    def response(self, name):
        if name != "UIDVALIDITY":
            raise Failure("unsupported_response")
        return name, [self.info["gen"].encode()]

    def uid(self, operation, *args):
        if operation == "SEARCH":
            fields = iter(args[1:])
            query = {}
            for field in fields:
                if field in ("SINCE","BEFORE","UID"):
                    query[field.lower()] = next(fields)
                elif field == "UNSEEN":
                    query["seen"] = False
                elif field == "ALL":
                    query["all"] = True
                else:
                    raise Failure("unsupported_search")
            ids = self.call("search", query=query)["ids"]
            return "OK", [" ".join(map(str, ids)).encode()]
        if operation != "FETCH":
            raise Failure("unsupported_operation")
        uid, query = args
        item = self.call("fetch", uid=int(uid), full="BODY.PEEK[]" in query)
        if item.get("missing"):
            return "OK", []
        flags = r"\Seen" if item["seen"] else ""
        return "OK", [(f"UID {uid} FLAGS ({flags})".encode(), base64.b64decode(item["raw"]))]
