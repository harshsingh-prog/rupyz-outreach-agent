"""
inbound_store.py — Module 5 of the inbound Email Management System.

Persistence for received replies and their conversations.

Two new tables are created in the **same** SQLite database used by the rest of
the system (resolved via ``config_loader.get_db_path``), with
``CREATE TABLE IF NOT EXISTS`` only — existing tables (``leads``,
``sequence_log``, ``emails``, ``email_events``) are never altered, preserving
backward compatibility.

* ``conversations``   — one row per thread: thread id, lead/campaign linkage,
  counterparty, message count, last activity.
* ``inbound_emails``  — one row per received reply: message ids and threading
  headers, parsed fields (sender/recipient/subject/bodies/cleaned text/
  attachment metadata), the **raw RFC-822 bytes**, the match outcome, the
  Date header (``sent_at``) and the ingestion timestamp (``received_at``).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

from .email_parser import ParsedEmail
from .models import utcnow_iso

logger = logging.getLogger("rupyz.email.inbound")

# Resolved lazily so RUPYZ_DB_PATH / config changes are honoured per-instance.
from config_loader import get_db_path  # noqa: E402  (project root on sys.path)


_CREATE_CONVERSATIONS_SQL = """
CREATE TABLE IF NOT EXISTS conversations (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id                 TEXT NOT NULL UNIQUE,
    lead_id                   TEXT,
    campaign                  TEXT,
    subject                   TEXT,
    counterparty_email        TEXT,
    last_outbound_message_id  TEXT,
    message_count             INTEGER NOT NULL DEFAULT 0,
    last_message_at           TEXT,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);
"""

_CREATE_INBOUND_SQL = """
CREATE TABLE IF NOT EXISTS inbound_emails (
    id                           INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id                   TEXT NOT NULL UNIQUE,
    thread_id                    TEXT NOT NULL,
    conversation_id              INTEGER,
    in_reply_to                  TEXT,
    references_json              TEXT,
    matched_outbound_message_id  TEXT,
    match_method                 TEXT,
    account                      TEXT,
    mailbox                      TEXT,
    sender                       TEXT,
    sender_name                  TEXT,
    recipients_json              TEXT,
    subject                      TEXT,
    sent_at                      TEXT,
    received_at                  TEXT NOT NULL,
    text_body                    TEXT,
    html_body                    TEXT,
    cleaned_text                 TEXT,
    attachments_json             TEXT,
    raw_email                    BLOB,
    created_at                   TEXT NOT NULL
);
"""

_CREATE_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS ix_inbound_thread      ON inbound_emails (thread_id);
CREATE INDEX IF NOT EXISTS ix_inbound_sender      ON inbound_emails (sender);
CREATE INDEX IF NOT EXISTS ix_inbound_in_reply_to ON inbound_emails (in_reply_to);
CREATE INDEX IF NOT EXISTS ix_inbound_received    ON inbound_emails (received_at);
CREATE INDEX IF NOT EXISTS ix_conversations_lead  ON conversations (lead_id);
CREATE INDEX IF NOT EXISTS ix_conversations_party ON conversations (counterparty_email);
"""


class InboundStore:
    """Data access for ``conversations`` and ``inbound_emails``."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = str(db_path or get_db_path())
        self._ensured = False

    # ------------------------------------------------------------------ #
    # Connection / schema
    # ------------------------------------------------------------------ #
    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        if not self._ensured:
            conn.executescript(
                _CREATE_CONVERSATIONS_SQL + _CREATE_INBOUND_SQL + _CREATE_INDEXES_SQL
            )
            conn.commit()
            self._ensured = True
        return conn

    def init_db(self) -> None:
        """Create the inbound tables/indexes if they don't exist."""
        self.connect().close()

    # ------------------------------------------------------------------ #
    # Replies
    # ------------------------------------------------------------------ #
    def exists(self, message_id: str) -> bool:
        """Duplicate detection — has this Message-ID already been ingested?"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM inbound_emails WHERE message_id = ? LIMIT 1",
                (message_id,),
            ).fetchone()
        return row is not None

    def insert_reply(
        self,
        parsed: ParsedEmail,
        *,
        raw: bytes,
        thread_id: str,
        conversation_id: int | None,
        matched_outbound_message_id: str | None,
        match_method: str,
        account: str = "",
        mailbox: str = "",
        received_at: str | None = None,
    ) -> int:
        """Persist one parsed reply (plus its raw bytes).  Returns the row id."""
        received_at = received_at or utcnow_iso()
        now = utcnow_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO inbound_emails (
                    message_id, thread_id, conversation_id, in_reply_to,
                    references_json, matched_outbound_message_id, match_method,
                    account, mailbox, sender, sender_name, recipients_json,
                    subject, sent_at, received_at, text_body, html_body,
                    cleaned_text, attachments_json, raw_email, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    parsed.message_id, thread_id, conversation_id,
                    parsed.in_reply_to, json.dumps(parsed.references),
                    matched_outbound_message_id, match_method,
                    account, mailbox, parsed.sender, parsed.sender_name,
                    json.dumps(parsed.recipients), parsed.subject,
                    parsed.date_iso, received_at, parsed.text_body,
                    parsed.html_body, parsed.cleaned_text,
                    json.dumps(parsed.attachments),
                    sqlite3.Binary(raw or b""), now,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def get_reply(self, message_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM inbound_emails WHERE message_id = ?", (message_id,)
            ).fetchone()
        return dict(row) if row else None

    def replies_for_thread(self, thread_id: str) -> list[dict[str, Any]]:
        """All inbound replies in a thread, oldest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM inbound_emails WHERE thread_id = ? ORDER BY id",
                (thread_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Conversations
    # ------------------------------------------------------------------ #
    def conversation(self, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE thread_id = ?", (thread_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_or_create_conversation(
        self,
        thread_id: str,
        *,
        lead_id: str | None = None,
        campaign: str | None = None,
        subject: str | None = None,
        counterparty_email: str | None = None,
        last_outbound_message_id: str | None = None,
    ) -> int:
        """
        Return the conversation id for *thread_id*, creating it if needed.
        Missing linkage fields (lead/campaign/counterparty/last outbound) are
        backfilled on existing rows when newly known — never overwritten.
        """
        now = utcnow_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE thread_id = ?", (thread_id,)
            ).fetchone()
            if row:
                updates: dict[str, Any] = {}
                if lead_id and not row["lead_id"]:
                    updates["lead_id"] = lead_id
                if campaign and not row["campaign"]:
                    updates["campaign"] = campaign
                if counterparty_email and not row["counterparty_email"]:
                    updates["counterparty_email"] = counterparty_email
                if last_outbound_message_id and not row["last_outbound_message_id"]:
                    updates["last_outbound_message_id"] = last_outbound_message_id
                if updates:
                    sets = ", ".join(f"{k} = ?" for k in updates)
                    conn.execute(
                        f"UPDATE conversations SET {sets}, updated_at = ? WHERE id = ?",
                        (*updates.values(), now, row["id"]),
                    )
                    conn.commit()
                return int(row["id"])

            cur = conn.execute(
                """
                INSERT INTO conversations (
                    thread_id, lead_id, campaign, subject, counterparty_email,
                    last_outbound_message_id, message_count, last_message_at,
                    created_at, updated_at
                ) VALUES (?,?,?,?,?,?,0,NULL,?,?)
                """,
                (thread_id, lead_id, campaign, subject, counterparty_email,
                 last_outbound_message_id, now, now),
            )
            conn.commit()
            return int(cur.lastrowid)

    def touch_conversation(self, conversation_id: int, when_iso: str,
                           last_outbound_message_id: str | None = None) -> None:
        """Record activity: bump message_count and last_message_at."""
        with self.connect() as conn:
            if last_outbound_message_id:
                conn.execute(
                    "UPDATE conversations SET message_count = message_count + 1, "
                    "last_message_at = ?, updated_at = ?, "
                    "last_outbound_message_id = COALESCE(last_outbound_message_id, ?) "
                    "WHERE id = ?",
                    (when_iso, when_iso, last_outbound_message_id, conversation_id),
                )
            else:
                conn.execute(
                    "UPDATE conversations SET message_count = message_count + 1, "
                    "last_message_at = ?, updated_at = ? WHERE id = ?",
                    (when_iso, when_iso, conversation_id),
                )
            conn.commit()

    def recent_conversations_for(self, counterparty_email: str,
                                 limit: int = 10) -> list[dict[str, Any]]:
        """Most-recent conversations with an address (fallback matching aid)."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM conversations WHERE counterparty_email = ? "
                "ORDER BY id DESC LIMIT ?",
                ((counterparty_email or "").strip().lower(), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Conversation history (outbound + inbound merged)
    # ------------------------------------------------------------------ #
    def conversation_history(self, thread_id: str) -> list[dict[str, Any]]:
        """
        Full history of a thread — outbound sends (from ``emails``) and inbound
        replies (from ``inbound_emails``) merged and ordered by timestamp.
        Read-only across both tables.
        """
        items: list[dict[str, Any]] = []
        with self.connect() as conn:
            try:
                out_rows = conn.execute(
                    "SELECT message_id, subject, body, recipient, sender, "
                    "COALESCE(sent_at, queued_at, created_at) AS ts "
                    "FROM emails WHERE thread_id = ?",
                    (thread_id,),
                ).fetchall()
            except sqlite3.OperationalError:
                out_rows = []          # outbound tables not present in this DB
            for r in out_rows:
                items.append({
                    "direction": "outbound",
                    "message_id": r["message_id"],
                    "subject": r["subject"],
                    "body": r["body"],
                    "counterparty": r["recipient"],
                    "timestamp": r["ts"] or "",
                })
            in_rows = conn.execute(
                "SELECT message_id, subject, cleaned_text, text_body, sender, "
                "COALESCE(received_at, created_at) AS ts "
                "FROM inbound_emails WHERE thread_id = ?",
                (thread_id,),
            ).fetchall()
            for r in in_rows:
                items.append({
                    "direction": "inbound",
                    "message_id": r["message_id"],
                    "subject": r["subject"],
                    "body": r["cleaned_text"] or r["text_body"] or "",
                    "counterparty": r["sender"],
                    "timestamp": r["ts"] or "",
                })
        items.sort(key=lambda x: x["timestamp"])
        return items

    # ------------------------------------------------------------------ #
    # Stats (used by tests / ops)
    # ------------------------------------------------------------------ #
    def counts(self) -> dict[str, int]:
        with self.connect() as conn:
            replies = conn.execute("SELECT COUNT(*) FROM inbound_emails").fetchone()[0]
            convs = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        return {"inbound_emails": int(replies), "conversations": int(convs)}
