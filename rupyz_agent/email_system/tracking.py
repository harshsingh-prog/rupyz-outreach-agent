"""
email_system.tracking
----------------------
Semantic state-transition API over :class:`EmailStore`.

Every outbound email moves through a tracked lifecycle, and each transition
stamps a timestamp column *and* appends to the ``email_events`` audit log:

    queued → sending → sent → delivered
                          ↘ failed
                          ↘ bounced
    (any) → replied / cancelled

``delivered`` / ``bounced`` / ``replied`` are supported here so the schema and
API are ready; the *triggers* for those (delivery receipts, bounce webhooks,
IMAP reply ingestion) are intentionally out of scope for this milestone and are
future work.  ``record_smtp_result`` bridges an SMTP attempt into the correct
outbound transition (sent / retry / failed).
"""

from __future__ import annotations

import logging
from typing import Any

from .models import EmailStatus, SMTPResult
from .store import EmailStore

logger = logging.getLogger("rupyz.email")


class EmailTracker:
    """Thin, intention-revealing wrapper around email state transitions."""

    def __init__(self, store: EmailStore | None = None):
        self.store = store or EmailStore()

    # --- explicit transitions ---------------------------------------- #
    def mark_queued(self, message_id: str, detail: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.QUEUED.value, detail=detail)

    def mark_sending(self, message_id: str, detail: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.SENDING.value, detail=detail)

    def mark_sent(self, message_id: str, smtp_response: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.SENT.value,
                                 smtp_response=smtp_response, detail=smtp_response)

    def mark_delivered(self, message_id: str, detail: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.DELIVERED.value, detail=detail)

    def mark_failed(self, message_id: str, smtp_response: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.FAILED.value,
                                 smtp_response=smtp_response, detail=smtp_response)

    def mark_bounced(self, message_id: str, detail: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.BOUNCED.value, detail=detail)

    def mark_replied(self, message_id: str, detail: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.REPLIED.value, detail=detail)

    def mark_cancelled(self, message_id: str, detail: str | None = None) -> None:
        self.store.update_status(message_id, EmailStatus.CANCELLED.value, detail=detail)

    # --- SMTP bridge -------------------------------------------------- #
    def record_smtp_result(self, message_id: str, result: SMTPResult,
                           max_retries: int | None = None) -> str:
        """
        Apply an :class:`SMTPResult` to the tracked email and return the new
        status.

        * success            → ``sent``
        * permanent failure  → ``failed``
        * transient failure  → ``retry`` bookkeeping; back to ``queued`` if
          attempts remain, else ``failed``
        """
        resp = (result.response or result.error or "")[:1000]
        if result.ok:
            self.mark_sent(message_id, smtp_response=resp or "250 OK")
            return EmailStatus.SENT.value

        if result.permanent:
            self.mark_failed(message_id, smtp_response=resp or "permanent failure")
            return EmailStatus.FAILED.value

        # Transient: bump retry count and decide whether to requeue or give up.
        new_count = self.store.increment_retry(message_id, smtp_response=resp)
        row = self.store.get(message_id)
        cap = max_retries if max_retries is not None else (
            int(row["max_retries"]) if row else 0
        )
        if new_count > cap:
            self.mark_failed(message_id, smtp_response=f"exhausted retries: {resp}")
            return EmailStatus.FAILED.value
        # Requeue for another attempt by a later worker pass.
        self.mark_queued(message_id, detail=f"requeued after transient failure ({resp})")
        return EmailStatus.QUEUED.value

    # --- reads -------------------------------------------------------- #
    def status(self, message_id: str) -> str | None:
        row = self.store.get(message_id)
        return row["status"] if row else None

    def history(self, message_id: str) -> list[dict[str, Any]]:
        return self.store.events(message_id)

    def get(self, message_id: str) -> dict[str, Any] | None:
        return self.store.get(message_id)
