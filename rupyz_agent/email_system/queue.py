"""
email_system.queue
-------------------
Durable, database-backed outbound queue.

Emails are persisted before sending (survive process restarts), can be
scheduled for a future time, and are handed to workers via an atomic claim so
the system is ready for one or many future sender processes.

The queue is intentionally thin over :class:`EmailStore` — the store owns the
SQL; the queue expresses the *intent* (enqueue / schedule / claim).
"""

from __future__ import annotations

import logging
from typing import Any

from .models import EmailMessage, EmailStatus, utcnow_iso
from .store import EmailStore

logger = logging.getLogger("rupyz.email")


class EmailQueue:
    """FIFO-ish, schedule-aware queue backed by the emails table."""

    def __init__(self, store: EmailStore | None = None):
        self.store = store or EmailStore()

    # ------------------------------------------------------------------ #
    def enqueue(self, message: EmailMessage) -> str:
        """
        Add an email to the queue.

        If the message carries a future ``scheduled_at`` it enters the
        ``scheduled`` state; otherwise ``queued``.  Returns the message_id.
        """
        status = (
            EmailStatus.SCHEDULED.value
            if message.scheduled_at and message.scheduled_at > utcnow_iso()
            else EmailStatus.QUEUED.value
        )
        return self.store.insert(message, status=status)

    def schedule(self, message: EmailMessage, when_iso: str) -> str:
        """Enqueue *message* to be sent no earlier than ``when_iso`` (ISO-8601)."""
        message.scheduled_at = when_iso
        return self.enqueue(message)

    def claim_batch(self, limit: int, now_iso: str | None = None) -> list[dict[str, Any]]:
        """
        Claim up to *limit* due emails for a worker, marking them ``sending``.

        Returns the claimed rows (as dicts).  Safe for concurrent workers.
        """
        claimed = self.store.claim_due(limit, now_iso=now_iso)
        if claimed:
            logger.info("Queue: claimed %d due email(s) for sending", len(claimed))
        return claimed

    # ------------------------------------------------------------------ #
    def pending_count(self) -> int:
        """Number of emails still awaiting send (queued + scheduled + sending)."""
        counts = self.store.counts_by_status()
        return sum(
            counts.get(s, 0)
            for s in (EmailStatus.QUEUED.value, EmailStatus.SCHEDULED.value,
                      EmailStatus.SENDING.value)
        )

    def due_count(self, now_iso: str | None = None) -> int:
        """Number of emails currently eligible to send."""
        now_iso = now_iso or utcnow_iso()
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM emails WHERE status IN (?, ?) "
                "AND (scheduled_at IS NULL OR scheduled_at <= ?)",
                (EmailStatus.QUEUED.value, EmailStatus.SCHEDULED.value, now_iso),
            ).fetchone()
        return int(row["n"]) if row else 0
