"""
email_system.store
-------------------
Persistence for the Email Management System.

Adds two tables to the *existing* rupyz SQLite database (resolved via
``config_loader.get_db_path`` — the same file the leads table lives in), so the
leads and emails data can be joined later:

* ``emails``       — one row per outbound message (all required fields plus a
                     timestamp column for every lifecycle state).
* ``email_events`` — append-only audit log: one row per state transition,
                     giving a detailed, queryable email history.

The existing ``leads`` / ``sequence_log`` tables are **not** touched; this
module only issues ``CREATE TABLE IF NOT EXISTS`` for its own tables and never
alters others.  All statements are parameterized.
"""

from __future__ import annotations

import logging
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .models import (
    STATUS_TIMESTAMP_COLUMN,
    EmailMessage,
    EmailStatus,
    utcnow_iso,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from config_loader import get_db_path  # noqa: E402

logger = logging.getLogger("rupyz.email")

_CREATE_EMAILS_SQL = """
CREATE TABLE IF NOT EXISTS emails (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id            TEXT UNIQUE NOT NULL,
    thread_id             TEXT,
    lead_id               TEXT,
    campaign              TEXT,
    recipient             TEXT NOT NULL,
    sender                TEXT,
    subject               TEXT,
    body                  TEXT,
    status                TEXT NOT NULL DEFAULT 'queued',
    retry_count           INTEGER NOT NULL DEFAULT 0,
    max_retries           INTEGER NOT NULL DEFAULT 3,
    smtp_response         TEXT,
    personalization_score REAL,
    spam_score            REAL,
    scheduled_at          TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    queued_at             TEXT,
    sent_at               TEXT,
    delivered_at          TEXT,
    failed_at             TEXT,
    bounced_at            TEXT,
    replied_at            TEXT
);
"""

_CREATE_EMAIL_EVENTS_SQL = """
CREATE TABLE IF NOT EXISTS email_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  TEXT NOT NULL,
    event       TEXT NOT NULL,
    detail      TEXT,
    created_at  TEXT NOT NULL
);
"""

_CREATE_EMAIL_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS ix_emails_status       ON emails (status);
CREATE INDEX IF NOT EXISTS ix_emails_scheduled    ON emails (scheduled_at);
CREATE INDEX IF NOT EXISTS ix_emails_campaign     ON emails (campaign);
CREATE INDEX IF NOT EXISTS ix_emails_lead_id      ON emails (lead_id);
CREATE INDEX IF NOT EXISTS ix_emails_recipient    ON emails (recipient);
CREATE INDEX IF NOT EXISTS ix_emails_status_sched ON emails (status, scheduled_at);
CREATE INDEX IF NOT EXISTS ix_email_events_msg    ON email_events (message_id);
"""

# Columns a caller may update directly via update_fields (defensive whitelist).
_UPDATABLE_COLUMNS: frozenset[str] = frozenset({
    "thread_id", "lead_id", "campaign", "subject", "body", "sender",
    "status", "retry_count", "max_retries", "smtp_response",
    "personalization_score", "spam_score", "scheduled_at",
    "queued_at", "sent_at", "delivered_at", "failed_at", "bounced_at", "replied_at",
})


class EmailStore:
    """SQLite-backed store for outbound emails and their event history."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else get_db_path()

    # ------------------------------------------------------------------ #
    def connect(self) -> sqlite3.Connection:
        """Open a connection, ensuring the email schema exists."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        self._ensure_schema(conn)
        return conn

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(_CREATE_EMAILS_SQL + _CREATE_EMAIL_EVENTS_SQL)
        try:
            conn.executescript(_CREATE_EMAIL_INDEXES_SQL)
        except sqlite3.Error as exc:
            logger.warning("Could not create email indexes: %s", exc)
        conn.commit()

    def init_db(self) -> None:
        """Explicitly create the email tables (idempotent)."""
        with self.connect():
            pass

    # ------------------------------------------------------------------ #
    # Writes
    # ------------------------------------------------------------------ #
    def insert(self, message: EmailMessage, status: str = EmailStatus.QUEUED.value) -> str:
        """
        Insert a new email row and record the initial state event.

        Returns the message_id.  Raises ``sqlite3.IntegrityError`` on duplicate
        message_id (callers generate unique ids, so this indicates a bug).
        """
        row = message.to_row()
        now = utcnow_iso()
        row.update({
            "status": status,
            "retry_count": 0,
            "smtp_response": None,
            "created_at": now,
            "updated_at": now,
            "queued_at": now if status in (EmailStatus.QUEUED.value,
                                           EmailStatus.SCHEDULED.value) else None,
        })
        cols = ", ".join(row.keys())
        placeholders = ", ".join(["?"] * len(row))
        with self.connect() as conn:
            conn.execute(
                f"INSERT INTO emails ({cols}) VALUES ({placeholders})",
                list(row.values()),
            )
            conn.execute(
                "INSERT INTO email_events (message_id, event, detail, created_at) "
                "VALUES (?, ?, ?, ?)",
                (message.message_id, status, f"queued for campaign {message.campaign}", now),
            )
            conn.commit()
        logger.info("Email queued %s → %s [%s]", message.message_id,
                    message.recipient, message.campaign)
        return message.message_id

    def update_status(self, message_id: str, status: str, *,
                      smtp_response: str | None = None,
                      detail: str | None = None) -> None:
        """
        Transition an email to *status*, stamping the matching timestamp column
        and appending an ``email_events`` row.
        """
        now = utcnow_iso()
        sets = {"status": status, "updated_at": now}
        ts_col = STATUS_TIMESTAMP_COLUMN.get(status)
        if ts_col:
            sets[ts_col] = now
        if smtp_response is not None:
            sets["smtp_response"] = smtp_response

        assignments = ", ".join(f"{k} = ?" for k in sets)
        values = list(sets.values()) + [message_id]
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE emails SET {assignments} WHERE message_id = ?", values
            )
            conn.execute(
                "INSERT INTO email_events (message_id, event, detail, created_at) "
                "VALUES (?, ?, ?, ?)",
                (message_id, status, detail or smtp_response, now),
            )
            conn.commit()
        if cur.rowcount == 0:
            logger.warning("update_status: no email with message_id=%s", message_id)

    def update_fields(self, message_id: str, **fields: Any) -> None:
        """Update whitelisted columns on an email row (sets updated_at)."""
        safe = {k: v for k, v in fields.items() if k in _UPDATABLE_COLUMNS}
        if not safe:
            return
        safe["updated_at"] = utcnow_iso()
        assignments = ", ".join(f"{k} = ?" for k in safe)
        values = list(safe.values()) + [message_id]
        with self.connect() as conn:
            conn.execute(
                f"UPDATE emails SET {assignments} WHERE message_id = ?", values
            )
            conn.commit()

    def increment_retry(self, message_id: str, smtp_response: str | None = None) -> int:
        """Bump retry_count, record an event, and return the new count."""
        now = utcnow_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE emails SET retry_count = retry_count + 1, updated_at = ?, "
                "smtp_response = COALESCE(?, smtp_response) WHERE message_id = ?",
                (now, smtp_response, message_id),
            )
            conn.execute(
                "INSERT INTO email_events (message_id, event, detail, created_at) "
                "VALUES (?, ?, ?, ?)",
                (message_id, "retry", smtp_response, now),
            )
            row = conn.execute(
                "SELECT retry_count FROM emails WHERE message_id = ?", (message_id,)
            ).fetchone()
            conn.commit()
        return int(row["retry_count"]) if row else 0

    def record_event(self, message_id: str, event: str, detail: str | None = None) -> None:
        """Append a free-form event (e.g. validation_failed) to the audit log."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO email_events (message_id, event, detail, created_at) "
                "VALUES (?, ?, ?, ?)",
                (message_id, event, detail, utcnow_iso()),
            )
            conn.commit()

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def get(self, message_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM emails WHERE message_id = ?", (message_id,)
            ).fetchone()
        return dict(row) if row else None

    def events(self, message_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT event, detail, created_at FROM email_events "
                "WHERE message_id = ? ORDER BY id ASC", (message_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def exists_for_campaign(self, recipient: str, campaign: str,
                            active_only: bool = True) -> bool:
        """
        True if an email to *recipient* in *campaign* already exists.

        With ``active_only`` (default) a prior ``failed``/``cancelled``/
        ``invalid`` message does not count, so a genuine retry can be re-queued.
        """
        recipient = (recipient or "").strip().lower()
        query = ("SELECT 1 FROM emails WHERE lower(recipient) = ? AND campaign = ?")
        params: list[Any] = [recipient, campaign]
        if active_only:
            blocked = (EmailStatus.FAILED.value, EmailStatus.CANCELLED.value,
                       EmailStatus.INVALID.value)
            query += " AND status NOT IN (?, ?, ?)"
            params.extend(blocked)
        query += " LIMIT 1"
        with self.connect() as conn:
            return conn.execute(query, params).fetchone() is not None

    def claim_due(self, limit: int, now_iso: str | None = None) -> list[dict[str, Any]]:
        """
        Atomically claim up to *limit* due emails for sending.

        Selects rows in a sendable state whose ``scheduled_at`` is null or in the
        past, flips them to ``sending`` (a lightweight lease so concurrent
        workers don't double-send), and returns them.  This is the seam a future
        worker process plugs into.
        """
        now_iso = now_iso or utcnow_iso()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM emails
                WHERE status IN (?, ?)
                  AND (scheduled_at IS NULL OR scheduled_at <= ?)
                ORDER BY COALESCE(scheduled_at, created_at) ASC
                LIMIT ?
                """,
                (EmailStatus.QUEUED.value, EmailStatus.SCHEDULED.value, now_iso, limit),
            ).fetchall()
            claimed = [dict(r) for r in rows]
            for r in claimed:
                conn.execute(
                    "UPDATE emails SET status = ?, updated_at = ? WHERE message_id = ?",
                    (EmailStatus.SENDING.value, now_iso, r["message_id"]),
                )
                conn.execute(
                    "INSERT INTO email_events (message_id, event, detail, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (r["message_id"], EmailStatus.SENDING.value, "claimed by worker", now_iso),
                )
            conn.commit()
        for r in claimed:
            r["status"] = EmailStatus.SENDING.value
        return claimed

    def counts_by_status(self, campaign: str | None = None) -> dict[str, int]:
        query = "SELECT status, COUNT(*) AS n FROM emails"
        params: list[Any] = []
        if campaign is not None:
            query += " WHERE campaign = ?"
            params.append(campaign)
        query += " GROUP BY status"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return {r["status"]: int(r["n"]) for r in rows}

    def recent_for_recipient(self, recipient: str, limit: int = 10) -> list[dict[str, Any]]:
        """
        Most-recent outbound emails to *recipient* (newest first).

        Read-only, additive helper used by inbound thread matching as a
        last-resort fallback (normalized-subject comparison happens in Python).
        """
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM emails WHERE recipient = ? ORDER BY id DESC LIMIT ?",
                ((recipient or "").strip().lower(), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_by_status(self, status: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM emails WHERE status = ? ORDER BY id ASC LIMIT ?",
                (status, limit),
            ).fetchall()
        return [dict(r) for r in rows]
