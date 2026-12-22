"""Aliyun personal mail, TLS and local credential handling. Codex·逸影 2026-12-16."""
import imaplib
import os
from pathlib import Path
import smtplib
import ssl
from contextlib import contextmanager

ACCOUNT = os.environ.get("AGENT_MAIL_ACCOUNT", "")
IMAP_HOST = os.environ.get("AGENT_MAIL_IMAP_HOST", "")
IMAP_PORT = int(os.environ.get("AGENT_MAIL_IMAP_PORT", "993"))
SMTP_HOST = os.environ.get("AGENT_MAIL_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("AGENT_MAIL_SMTP_PORT", "465"))
TARGET = "AIOS/MuseMail/" + ACCOUNT
TIMEOUT = 25
BACKEND = os.getenv("AGENT_MAIL_BACKEND") or (
    "node" if Path(__file__).with_name("mail_engine").joinpath("bridge.cjs").is_file() else "python")


class Failure(Exception):
    def __init__(self, code, **fields):
        super().__init__(code)
        self.info = {"ok": False, "error": code, **fields}


def windows_store(action, value=None):
    if os.name != "nt":
        raise Failure("provide_ALIYUN_MAIL_PASSWORD")
    try:
        import win32cred as cred
        import pywintypes
    except ImportError:
        raise Failure("install_pywin32_or_provide_ALIYUN_MAIL_PASSWORD") from None
    try:
        if action == "prompt":
            flags = (cred.CREDUI_FLAGS_GENERIC_CREDENTIALS | cred.CREDUI_FLAGS_ALWAYS_SHOW_UI |
                     cred.CREDUI_FLAGS_DO_NOT_PERSIST | cred.CREDUI_FLAGS_KEEP_USERNAME)
            user, password, _ = cred.CredUIPromptForCredentials(
                TargetName=TARGET, AuthError=0, UserName=ACCOUNT, Flags=flags, Save=False,
                UiInfo={"CaptionText": "Agent Mail - Aliyun personal mail",
                        "MessageText": ACCOUNT + "\nVerify IMAP and SMTP, then save in Windows Credential Manager."})
            if user.lower() != ACCOUNT.lower() or not password:
                raise Failure("account_mismatch_or_empty_password")
            return password
        if action == "save":
            # pywin32 CredWrite expects str. CredRead returns UTF-16LE bytes.
            cred.CredWrite({"Type": cred.CRED_TYPE_GENERIC, "TargetName": TARGET,
                            "UserName": ACCOUNT, "CredentialBlob": value,
                            "Persist": cred.CRED_PERSIST_LOCAL_MACHINE}, 0)
            return
        entry = cred.CredRead(TARGET, cred.CRED_TYPE_GENERIC, 0)
        if entry["UserName"].lower() != ACCOUNT.lower():
            raise Failure("account_mismatch")
        return entry["CredentialBlob"].decode("utf-16-le")
    except pywintypes.error as exc:
        code = {1168: "setup_required", 1223: "cancelled"}.get(exc.winerror, "credential_store_error")
        raise Failure(code, windows_code=exc.winerror) from None


def credential():
    return os.environ.get("ALIYUN_MAIL_PASSWORD") or windows_store("read")


@contextmanager
def connect(protocol, password):
    if BACKEND == "node":
        from mail_engine.client import Engine
        engine = Engine(protocol, ACCOUNT, password)
        try:
            yield engine
        finally:
            engine.close()
        return
    if BACKEND != "python":
        raise Failure("unsupported_backend")
    client = None
    stage = "connect"
    try:
        tls = ssl.create_default_context()
        if protocol == "imap":
            client = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, ssl_context=tls, timeout=TIMEOUT)
            stage = "login"
            # imaplib quotes the password only. Supply a quoted IMAP string for the user.
            user = '"' + ACCOUNT.replace("\\", "\\\\").replace('"', '\\"') + '"'
            client.login(user, password)
            stage = "open_inbox"
            status, _ = client.select("INBOX", readonly=True)
            if status != "OK":
                raise Failure("inbox_unavailable", protocol=protocol, stage=stage)
        else:
            client = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=tls, timeout=TIMEOUT)
            stage = "greeting"
            if client.ehlo()[0] != 250:
                raise Failure("smtp_greeting_failed")
            stage = "login"
            # One advertised mechanism. Do not retry rejected credentials.
            methods = client.esmtp_features.get("auth", "").upper().split()
            if "LOGIN" in methods:
                def respond(_challenge=None):
                    return next(answers)
                answers = iter([ACCOUNT, password])
                code, _ = client.auth("LOGIN", respond, initial_response_ok=False)
            elif "PLAIN" in methods:
                code, _ = client.auth("PLAIN", lambda _: "\0" + ACCOUNT + "\0" + password, initial_response_ok=False)
            else:
                raise Failure("smtp_auth_unsupported")
            if code != 235:
                raise Failure("smtp_login_unconfirmed", smtp_code=code)
        stage = "operation"
        yield client
    except smtplib.SMTPAuthenticationError as exc:
        raise Failure("authentication_rejected", protocol=protocol, stage=stage, smtp_code=exc.smtp_code) from None
    except ssl.SSLError:
        raise Failure("tls_error", protocol=protocol, stage=stage) from None
    except (imaplib.IMAP4.abort, smtplib.SMTPServerDisconnected, OSError) as exc:
        if isinstance(exc, smtplib.SMTPResponseException):
            raise Failure("smtp_error", stage=stage, smtp_code=exc.smtp_code) from None
        raise Failure("disconnected", protocol=protocol, stage=stage) from None
    except imaplib.IMAP4.error as exc:
        bad = "command error: BAD" in str(exc)
        code = "authentication_rejected" if stage == "login" and not bad else "imap_command_error"
        raise Failure(code, protocol=protocol, stage=stage) from None
    except (UnicodeError, StopIteration):
        raise Failure("encoding_or_challenge_error", protocol=protocol, stage=stage) from None
    finally:
        if client is not None:
            try:
                if protocol == "imap":
                    client.logout()
                else:
                    client.close()
            except (OSError, imaplib.IMAP4.error):
                if protocol == "imap":
                    # logout() can fail before imaplib closes its socket after a dropped link.
                    try:
                        client.shutdown()
                    except OSError:
                        pass


def mark_read(server, key):
    """Explicitly add IMAP \\Seen. Listing and reading stay read-only."""
    if not str(key).isdigit() or int(key) <= 0:
        raise Failure("invalid_uid")
    if hasattr(server, "mark_read"):
        return server.mark_read(int(key))
    if hasattr(server, "uid"):
        status, _ = server.uid("STORE", str(int(key)), "+FLAGS.SILENT", r"(\\Seen)")
        if status != "OK":
            raise Failure("mark_read_failed")
        return {"ok": True, "uid": int(key), "seen": True}
    raise Failure("mark_read_unsupported")


def verify(setup=False):
    password = windows_store("prompt") if setup else credential()
    result = {"ok": True, "backend": BACKEND}
    for proto in ("imap", "smtp"):
        try:
            with connect(proto, password) as client:
                result[proto] = {"ok": True}
                if proto == "imap":
                    result[proto].update(readonly=True, idle=b"IDLE" in client.capabilities or "IDLE" in client.capabilities)
                else:
                    result[proto].update(dsn=client.has_extn("dsn"))
        except Failure as exc:
            result[proto] = exc.info
            result["ok"] = False
    if setup:
        if result["ok"]:
            windows_store("save", password)
        result["saved"] = result["ok"]
    return result
