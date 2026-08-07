"""
email_system.manager
---------------------
High-level orchestration for outbound email.

``EmailManager`` is the single entry point most callers (and a future worker
process) should use.  It wires together the sub-systems:

    validate recipient ─▶ enhance content ─▶ enqueue ─▶ (worker) send ─▶ track

It is deliberately dependency-injectable — the store and SMTP client can be
supplied — so the whole flow runs offline in tests with a fake transport and a
temporary database.

Backward compatibility: this system is additive.  ``queue_for_lead`` bridges
the existing pipeline's lead dict + personalized ``messages`` dict into the
queue *without* modifying the pipeline or engagement agent.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

from . import generation, validation
from .models import EmailMessage, EmailStatus
from .queue import EmailQueue
from .smtp_client import SMTPClient
from .store import EmailStore
from .tracking import EmailTracker

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from config_loader import get_email_settings, get_smtp_settings  # noqa: E402

logger = logging.getLogger("rupyz.email")


class EmailManager:
    """Facade over validation, generation, queue, SMTP and tracking."""

    def __init__(self, store: EmailStore | None = None,
                 smtp_client: SMTPClient | None = None,
                 config_path: str | Path | None = None):
        self.settings = get_email_settings(config_path)
        self.smtp_settings = get_smtp_settings(config_path)
        self.store = store or EmailStore()
        self.queue = EmailQueue(self.store)
        self.tracker = EmailTracker(self.store)
        # SMTP client is created lazily so queueing works with no SMTP config.
        self._smtp_client = smtp_client
        self._config_path = config_path

    # ------------------------------------------------------------------ #
    @property
    def smtp(self) -> SMTPClient:
        if self._smtp_client is None:
            self._smtp_client = SMTPClient()
        return self._smtp_client

    # ------------------------------------------------------------------ #
    # Queueing
    # ------------------------------------------------------------------ #
    def queue_email(
        self,
        recipient: str,
        subject: str,
        body: str,
        *,
        campaign: str | None = None,
        lead_id: str | None = None,
        company: dict[str, Any] | None = None,
        thread_id: str | None = None,
        scheduled_at: str | None = None,
        enhance: bool = True,
        dedupe: bool = True,
    ) -> dict[str, Any]:
        """
        Validate, (optionally) enhance, and enqueue one email.

        Returns a result dict::

            {"queued": bool, "message_id": str|None, "status": str, "reason": str,
             "personalization_score": float|None, "spam_score": float|None}

        Invalid or policy-excluded recipients are skipped (not queued).
        """
        campaign = campaign or self.settings["default_campaign"]
        sender = self.smtp_settings.get("user") or None

        # 1. Validate recipient -----------------------------------------
        vres = validation.validate_email(recipient)
        if not validation.is_sendable(
            vres,
            reject_disposable=bool(self.settings["reject_disposable"]),
            reject_role_based=bool(self.settings["reject_role_based"]),
        ):
            logger.info("Skipping %s — %s", recipient, vres.reason)
            return {"queued": False, "message_id": None,
                    "status": EmailStatus.INVALID.value, "reason": vres.reason,
                    "personalization_score": None, "spam_score": None}

        recipient = vres.normalized

        # 2. De-duplicate ------------------------------------------------
        if dedupe and self.store.exists_for_campaign(recipient, campaign):
            logger.info("Skipping %s — duplicate in campaign %s", recipient, campaign)
            return {"queued": False, "message_id": None,
                    "status": "duplicate", "reason": "duplicate recipient in campaign",
                    "personalization_score": None, "spam_score": None}

        # 3. Enhance content --------------------------------------------
        pscore = sscore = None
        if enhance:
            content = generation.enhance_email(company, subject, body)
            subject, body = content.subject, content.body
            pscore, sscore = content.personalization_score, content.spam_score

        # 4. Build + enqueue --------------------------------------------
        msg = EmailMessage(
            recipient=recipient, subject=subject, body=body, campaign=campaign,
            lead_id=lead_id, thread_id=thread_id, sender=sender,
            max_retries=int(self.settings["max_retries"]),
            scheduled_at=scheduled_at,
            personalization_score=pscore, spam_score=sscore,
        )
        try:
            self.queue.enqueue(msg)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to enqueue email to %s: %s", recipient, exc)
            return {"queued": False, "message_id": msg.message_id,
                    "status": "error", "reason": str(exc),
                    "personalization_score": pscore, "spam_score": sscore}

        status = (EmailStatus.SCHEDULED.value if msg.scheduled_at
                  and msg.scheduled_at > _now() else EmailStatus.QUEUED.value)
        return {"queued": True, "message_id": msg.message_id, "status": status,
                "reason": "queued", "personalization_score": pscore, "spam_score": sscore}

    def queue_for_lead(self, lead: dict[str, Any], messages: dict[str, Any],
                       campaign: str | None = None, **kwargs: Any) -> dict[str, Any]:
        """
        Bridge existing pipeline data into the queue.

        Reads the recipient from ``lead['contact_email']`` and the subject/body
        from a personalized ``messages`` dict (``email_subject`` /
        ``email_body``).  Does not modify any existing module.
        """
        recipient = lead.get("contact_email") or ""
        subject = messages.get("email_subject", "")
        body = messages.get("email_body", "")
        return self.queue_email(
            recipient, subject, body,
            campaign=campaign, lead_id=lead.get("lead_id"), company=lead, **kwargs,
        )

    # ------------------------------------------------------------------ #
    # Sending (worker step)
    # ------------------------------------------------------------------ #
    def process_queue(self, limit: int | None = None) -> dict[str, int]:
        """
        Claim due emails and attempt delivery, updating tracking for each.

        This is the body of a future worker loop.  Returns a summary of
        outcomes: ``{"claimed", "sent", "failed", "requeued"}``.
        """
        batch = limit if limit is not None else int(self.settings["batch_size"])
        claimed = self.queue.claim_batch(batch)
        summary = {"claimed": len(claimed), "sent": 0, "failed": 0, "requeued": 0}

        for row in claimed:
            result = self.smtp.send(
                to_email=row["recipient"],
                subject=row["subject"] or "",
                body=row["body"] or "",
                message_id=row["message_id"],
                from_addr=row.get("sender"),
            )
            new_status = self.tracker.record_smtp_result(
                row["message_id"], result, max_retries=row.get("max_retries"),
            )
            if new_status == EmailStatus.SENT.value:
                summary["sent"] += 1
            elif new_status == EmailStatus.FAILED.value:
                summary["failed"] += 1
            else:  # requeued for a later pass
                summary["requeued"] += 1

        logger.info("process_queue: %s", summary)
        return summary

    # ------------------------------------------------------------------ #
    # Inline (synchronous) send — for callers that need one specific
    # message's outcome now (e.g. the engagement sequence), as opposed to
    # process_queue() which drains whatever is due in worker fashion.
    # ------------------------------------------------------------------ #
    def send_now(self, message_id: str) -> dict[str, Any]:
        """
        Send a single already-queued message synchronously and track it.

        Unlike :meth:`process_queue` (the worker path, which requeues transient
        failures for a later pass), this inline path treats any non-ok result
        as terminal for this attempt — the SMTP client has already retried
        transient failures in-call, and there is no worker to drain a requeue
        in a synchronous caller.  Returns
        ``{"message_id", "status", "sent", "smtp_response", "attempts"}``.
        """
        row = self.store.get(message_id)
        if row is None:
            return {"message_id": message_id, "status": "unknown", "sent": False,
                    "smtp_response": "", "attempts": 0}
        self.tracker.mark_sending(message_id)
        result = self.smtp.send(
            to_email=row["recipient"], subject=row["subject"] or "",
            body=row["body"] or "", message_id=message_id,
            from_addr=row.get("sender"),
        )
        resp = (result.response or result.error or "")[:1000]
        if result.ok:
            self.tracker.mark_sent(message_id, smtp_response=resp or "250 OK")
            status = EmailStatus.SENT.value
        else:
            self.tracker.mark_failed(message_id, smtp_response=resp or "send failed")
            status = EmailStatus.FAILED.value
        return {"message_id": message_id, "status": status, "sent": bool(result.ok),
                "smtp_response": resp, "attempts": result.attempts}

    def send_lead_email(self, lead: dict[str, Any], subject: str, body: str, *,
                        campaign: str | None = None, thread_id: str | None = None,
                        enhance: bool = True, dedupe: bool = True) -> dict[str, Any]:
        """
        Queue one email for a lead and (unless future-scheduled) send it
        synchronously.  This is the single entry point the engagement sequence
        uses so first-touch email gets validation, dedupe, scoring, queueing
        and tracked delivery in one call.

        Returns ``{"sent", "status", "message_id", "reason",
        "personalization_score", "spam_score", "smtp_response"}``.
        """
        q = self.queue_email(
            recipient=lead.get("contact_email") or "", subject=subject, body=body,
            campaign=campaign, lead_id=lead.get("lead_id"), company=lead,
            thread_id=thread_id, enhance=enhance, dedupe=dedupe,
        )
        base = {"message_id": q.get("message_id"), "reason": q.get("reason"),
                "personalization_score": q.get("personalization_score"),
                "spam_score": q.get("spam_score"), "smtp_response": ""}
        if not q["queued"]:
            # invalid / duplicate / error → nothing sent
            return {"sent": False, "status": q["status"], **base}
        if q["status"] == EmailStatus.SCHEDULED.value:
            # future-dated → leave in queue for a worker; not sent now
            return {"sent": False, "status": q["status"], **base}
        s = self.send_now(q["message_id"])
        return {"sent": s["sent"], "status": s["status"],
                **{**base, "smtp_response": s.get("smtp_response", "")}}

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def status(self, message_id: str) -> str | None:
        return self.tracker.status(message_id)

    def history(self, message_id: str) -> list[dict[str, Any]]:
        return self.tracker.history(message_id)

    def stats(self, campaign: str | None = None) -> dict[str, int]:
        return self.store.counts_by_status(campaign)

    def pending_count(self) -> int:
        return self.queue.pending_count()


def _now() -> str:
    from .models import utcnow_iso
    return utcnow_iso()
