"""
inbound.py — Module 6 of the inbound Email Management System.

Glue between the parser, thread matcher, inbound store and the existing
outbound Email Management System.  For every raw message the
:class:`InboundProcessor`:

1. parses it (:mod:`email_system.email_parser`),
2. skips it if the Message-ID was already ingested (duplicate detection),
3. matches it to a thread (:mod:`email_system.thread_matcher`),
4. persists the conversation + reply — raw bytes and parsed fields — with a
   ``received_at`` timestamp (:mod:`email_system.inbound_store`),
5. when the reply resolves to one of our outbound emails, marks that email
   ``replied`` via the existing :class:`~email_system.tracking.EmailTracker`
   (stamping ``replied_at`` and appending a ``replied`` audit event).

Deliberately **no AI**: replies are stored, never classified.  Reply
understanding is a later milestone.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .email_parser import parse_email
from .inbound_store import InboundStore
from .models import utcnow_iso
from .store import EmailStore
from .thread_matcher import ThreadMatcher
from .tracking import EmailTracker

logger = logging.getLogger("rupyz.email.inbound")


class InboundProcessor:
    """
    Turns raw RFC-822 bytes into persisted, thread-matched replies.

    Parameters
    ----------
    inbound_store / outbound_store / tracker / matcher :
        Injectable collaborators (defaults are constructed over the shared
        SQLite database).
    manager :
        Optional existing :class:`~email_system.manager.EmailManager`; when
        given, its store and tracker are reused so inbound and outbound share
        one database handle configuration.
    mark_replied : bool
        When True (default), a matched outbound email is transitioned to the
        ``replied`` state.  Set False for ingest-only replays.
    """

    def __init__(
        self,
        inbound_store: InboundStore | None = None,
        outbound_store: EmailStore | None = None,
        tracker: EmailTracker | None = None,
        manager: Any = None,
        matcher: ThreadMatcher | None = None,
        mark_replied: bool = True,
        db_path: str | Path | None = None,
    ):
        if manager is not None:
            outbound_store = outbound_store or manager.store
            tracker = tracker or manager.tracker
        self.inbound = inbound_store or InboundStore(db_path)
        self.outbound = outbound_store or EmailStore(db_path)
        self.tracker = tracker or EmailTracker(self.outbound)
        self.matcher = matcher or ThreadMatcher(self.outbound, self.inbound)
        self.mark_replied_enabled = bool(mark_replied)

    # ------------------------------------------------------------------ #
    def process_raw(self, raw: bytes, *, account: str = "",
                    mailbox: str = "") -> dict[str, Any]:
        """
        Ingest one raw message.

        Returns a summary dict::

            {"stored": bool, "duplicate": bool, "message_id": str,
             "thread_id": str|None, "conversation_id": int|None,
             "matched_outbound_message_id": str|None, "match_method": str|None}
        """
        parsed = parse_email(raw)

        # Duplicate detection — Message-ID is unique per ingested reply.
        if self.inbound.exists(parsed.message_id):
            logger.info("Inbound %s already ingested — skipping duplicate",
                        parsed.message_id)
            return {"stored": False, "duplicate": True,
                    "message_id": parsed.message_id, "thread_id": None,
                    "conversation_id": None,
                    "matched_outbound_message_id": None, "match_method": None}

        match = self.matcher.match(parsed)
        received_at = utcnow_iso()

        conversation_id = self.inbound.get_or_create_conversation(
            match.thread_id,
            lead_id=match.lead_id,
            campaign=match.campaign,
            subject=parsed.subject,
            counterparty_email=parsed.sender,
            last_outbound_message_id=match.outbound_message_id,
        )
        self.inbound.insert_reply(
            parsed,
            raw=raw,
            thread_id=match.thread_id,
            conversation_id=conversation_id,
            matched_outbound_message_id=match.outbound_message_id,
            match_method=match.method,
            account=account,
            mailbox=mailbox,
            received_at=received_at,
        )
        self.inbound.touch_conversation(conversation_id, received_at,
                                        match.outbound_message_id)

        if match.outbound_message_id and self.mark_replied_enabled:
            try:
                self.tracker.mark_replied(
                    match.outbound_message_id,
                    detail=f"inbound {parsed.message_id} via {match.method}",
                )
            except Exception as exc:  # noqa: BLE001 — reply is already stored
                logger.error("Could not mark %s replied: %s",
                             match.outbound_message_id, exc)

        logger.info(
            "Ingested %s from %s → thread=%s method=%s outbound=%s",
            parsed.message_id, parsed.sender or "?", match.thread_id,
            match.method, match.outbound_message_id or "-",
        )
        return {"stored": True, "duplicate": False,
                "message_id": parsed.message_id,
                "thread_id": match.thread_id,
                "conversation_id": conversation_id,
                "matched_outbound_message_id": match.outbound_message_id,
                "match_method": match.method}
