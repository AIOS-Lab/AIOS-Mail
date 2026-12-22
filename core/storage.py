"""SQLite storage foundation for AIOS-Mail."""
from __future__ import annotations

import os
import platform
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB_NAME = "aios-mail.db"
BUSY_TIMEOUT_MS = 5000


class AIOSConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def data_directory() -> Path:
    configured = os.environ.get("AGENT_MAIL_HOME")
    if configured:
        return Path(configured).expanduser()
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
        return Path(base) / "AIOS-Mail"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "AIOS-Mail"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "AIOS-Mail"


def database_path(db_path: str | os.PathLike[str] | None = None) -> Path:
    return Path(db_path).expanduser() if db_path is not None else data_directory() / DEFAULT_DB_NAME


def _connect_raw(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    path = database_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, factory=AIOSConnection)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout={}".format(BUSY_TIMEOUT_MS))
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def connect(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    connection = _connect_raw(db_path)
    try:
        from migrations import initialize
        initialize(connection=connection)
    except Exception:
        connection.close()
        raise
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield connection
    except Exception:
        connection.rollback()
        raise
    else:
        connection.commit()
