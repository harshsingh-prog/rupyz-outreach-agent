"""
email_system.models
--------------------
Shared data types for the outbound Email Management System.

Kept dependency-free (stdlib only) so every other module in the package — and
tests — can import these without pulling in SMTP, config, or the database.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utcnow_iso() -> str:
    """Current UTC time as a timezone-aware ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


class EmailStatus(str, Enum):
    """
    Lifecycle states for an outbound email.

    Outbound states are driven by this system; ``DELIVERED``, ``BOUNCED`` and
    ``REPLIED`` are terminal states that a future inbound-processing layer
    (webhooks / IMAP — intentionally out of scope now) will transition into.
    The schema and tracking API support them today so no migration is needed
    later.
    """

    QUEUED = "queued"
    SCHEDULED = "scheduled"
    SENDING = "sending"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"
    BOUNCED = "bounced"
    REPLIED = "replied"
    CANCELLED = "cancelled"
    INVALID = "invalid"


# States a worker may pick up for a delivery attempt.
SENDABLE_STATES: frozenset[str] = frozenset(
    {EmailStatus.QUEUED.value, EmailStatus.SCHEDULED.value}
)
# Terminal states — no further sending.
TERMINAL_STATES: frozenset[str] = frozenset(
    {
        EmailStatus.SENT.value,
        EmailStatus.DELIVERED.value,
        EmailStatus.FAILED.value,
        EmailStatus.BOUNCED.value,
        EmailStatus.REPLIED.value,
        EmailStatus.CANCELLED.value,
        EmailStatus.INVALID.value,
    }
)

# Maps a status to the emails-table timestamp column it should stamp.
STATUS_TIMESTAMP_COLUMN: dict[str, str] = {
    EmailStatus.QUEUED.value: "queued_at",
    EmailStatus.SENT.value: "sent_at",
    EmailStatus.DELIVERED.value: "delivered_at",
    EmailStatus.FAILED.value: "failed_at",
    EmailStatus.BOUNCED.value: "bounced_at",
    EmailStatus.REPLIED.value: "replied_at",
}


def new_message_id(domain: str = "rupyz.local") -> str:
    """Generate an RFC-5322-style Message-ID: ``<uuid@domain>``."""
    domain = (domain or "rupyz.local").strip().lstrip("@") or "rupyz.local"
    return f"<{uuid.uuid4().hex}@{domain}>"


@dataclass
class ValidationResult:
    """Outcome of validating a single recipient address."""

    address: str
    normalized: str = ""
    valid: bool = False
    reason: str = ""
    is_disposable: bool = False
    is_role_based: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "normalized": self.normalized,
            "valid": self.valid,
            "reason": self.reason,
            "is_disposable": self.is_disposable,
            "is_role_based": self.is_role_based,
        }


@dataclass
class SMTPResult:
    """Result of a single SMTP send attempt (or attempt sequence)."""

    ok: bool
    code: int | None = None
    response: str = ""
    error: str = ""
    attempts: int = 0
    permanent: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "response": self.response,
            "error": self.error,
            "attempts": self.attempts,
            "permanent": self.permanent,
        }


@dataclass
class EmailMessage:
    """
    An outbound email to be queued/sent.

    ``message_id`` is generated if not supplied.  Score fields are optional and
    populated by the generation layer.
    """

    recipient: str
    subject: str
    body: str
    campaign: str = "default"
    lead_id: str | None = None
    thread_id: str | None = None
    sender: str | None = None
    message_id: str = ""
    max_retries: int = 3
    scheduled_at: str | None = None
    personalization_score: float | None = None
    spam_score: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.message_id:
            domain = "rupyz.local"
            if self.sender and "@" in self.sender:
                domain = self.sender.split("@", 1)[1].strip(" >")
            self.message_id = new_message_id(domain)

    def to_row(self) -> dict[str, Any]:
        """Column-name → value mapping for insertion into the emails table."""
        return {
            "message_id": self.message_id,
            "thread_id": self.thread_id,
            "lead_id": self.lead_id,
            "campaign": self.campaign,
            "recipient": self.recipient,
            "sender": self.sender,
            "subject": self.subject,
            "body": self.body,
            "max_retries": int(self.max_retries),
            "scheduled_at": self.scheduled_at,
            "personalization_score": self.personalization_score,
            "spam_score": self.spam_score,
        }
