"""SQLite register storage and verification lookup."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from app import settings

BD_TZ = timezone(timedelta(hours=6))

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS register (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ref_no TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    record_hash TEXT NOT NULL DEFAULT '',
    recipient TEXT NOT NULL,
    letter_type TEXT NOT NULL,
    language TEXT NOT NULL,
    signatories TEXT NOT NULL,
    file_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    generated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_register_ref ON register(ref_no);
CREATE INDEX IF NOT EXISTS idx_register_token ON register(token);
"""


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db(db_path: Path = settings.REGISTER_DB_PATH) -> None:
    """Initialize the SQLite register schema."""
    with _connect(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def get_latest_by_ref(ref_no: str, db_path: Path = settings.REGISTER_DB_PATH) -> dict[str, Any] | None:
    """Return the latest register row for a ref_no, or None."""
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM register WHERE ref_no = ? ORDER BY version DESC LIMIT 1",
            (ref_no,),
        ).fetchone()
        return dict(row) if row else None


def get_by_token(token: str, db_path: Path = settings.REGISTER_DB_PATH) -> dict[str, Any] | None:
    """Look up a register entry by its HMAC verification token."""
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM register WHERE token = ? LIMIT 1",
            (token,),
        ).fetchone()
        return dict(row) if row else None


def insert_register_entry(
    *,
    ref_no: str,
    version: int = 1,
    record_hash: str = "",
    recipient: str,
    letter_type: str,
    language: str,
    signatories: str,
    file_name: str,
    sha256: str,
    token: str,
    generated_at: str | None = None,
    db_path: Path = settings.REGISTER_DB_PATH,
) -> dict[str, Any]:
    """Insert a generated letter record into the SQLite register."""
    init_db(db_path)
    ts = generated_at or datetime.now(BD_TZ).isoformat(timespec="seconds")
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO register (
                ref_no, version, record_hash, recipient, letter_type,
                language, signatories, file_name, sha256, token, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ref_no,
                version,
                record_hash,
                recipient,
                letter_type,
                language,
                signatories,
                file_name,
                sha256,
                token,
                ts,
            ),
        )
        conn.commit()
    return {
        "ref_no": ref_no,
        "version": version,
        "record_hash": record_hash,
        "recipient": recipient,
        "letter_type": letter_type,
        "language": language,
        "signatories": signatories,
        "file_name": file_name,
        "sha256": sha256,
        "token": token,
        "generated_at": ts,
    }
