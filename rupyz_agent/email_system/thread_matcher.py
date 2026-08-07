"""
thread_matcher.py — Module 3 of the inbound Email Management System.

Assigns every received reply to a conversation thread using, in order of
reliability:

1. **In-Reply-To**  → matches an outbound ``emails.message_id``
2. **References**   → any referenced id (newest first) matches an outbound
   message
3. **Inbound references** → the reply continues a thread via one of *our
   previously ingested* inbound messages (reply-to-a-reply)
4. **Thread-ID**    → an explicit thread header equals a known
   ``conversations.thread_id``
5. **Subject + sender fallback** → normalized subject ("Re:"/"Fwd:" stripped)
   matches a recent outbound email to that sender, or a recent conversation
   with them.  The email address is *never* sufficient on its own — a subject
   match is always required (per spec: do not rely only on email address).
6. **New**          → no linkage found; a fresh thread id is minted.

The matcher is read-only: persistence is the processor's job.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

from .email_parser import ParsedEmail
from .inbound_store import InboundStore
from .store import EmailStore

logger = logging.getLogger("rupyz.email.inbound")

_SUBJECT_PREFIX_RE = re.compile(r"^\s*((re|fw|fwd)\s*(\[\d+\])?\s*:\s*)+", re.I)


def normalize_subject(subject: str | None) -> str:
    """Lower-cased subject with any leading Re:/Fw:/Fwd: chains removed."""
    return _SUBJECT_PREFIX_RE.sub("", (subject or "").strip()).strip().lower()


def new_thread_id() -> str:
    """Thread id for conversations that don't link to any outbound email."""
    return f"conv-{uuid.uuid4().hex[:12]}"


@dataclass
class MatchResult:
    """Outcome of thread matching for one inbound message."""

    thread_id: str
    method: str                                # see module docstring
    outbound_message_id: str | None = None     # matched outbound email, if any
    lead_id: str | None = None
    campaign: str | None = None


class ThreadMatcher:
    """Matches parsed replies to threads across the outbound + inbound stores."""

    def __init__(self, outbound_store: EmailStore, inbound_store: InboundStore):
        self.outbound = outbound_store
        self.inbound = inbound_store

    # ------------------------------------------------------------------ #
    def match(self, parsed: ParsedEmail) -> MatchResult:
        """Return the best :class:`MatchResult` for *parsed* (never raises)."""
        # 1 + 2 — In-Reply-To first, then References newest-first.
        candidates: list[tuple[str, str]] = []
        if parsed.in_reply_to:
            candidates.append(("in_reply_to", parsed.in_reply_to))
        for ref in reversed(parsed.references or []):
            if ref and ref != parsed.in_reply_to:
                candidates.append(("references", ref))

        for method, mid in candidates:
            outbound = self.outbound.get(mid)
            if outbound:
                thread = outbound.get("thread_id") or outbound["message_id"]
                logger.debug("Matched %s via %s → thread %s",
                             parsed.message_id, method, thread)
                return MatchResult(
                    thread_id=thread,
                    method=method,
                    outbound_message_id=outbound["message_id"],
                    lead_id=outbound.get("lead_id"),
                    campaign=outbound.get("campaign"),
                )
            # 3 — reply to one of the counterparty's own earlier replies.
            earlier = self.inbound.get_reply(mid)
            if earlier:
                conv = self.inbound.conversation(earlier["thread_id"]) or {}
                return MatchResult(
                    thread_id=earlier["thread_id"],
                    method="inbound_reference",
                    outbound_message_id=earlier.get("matched_outbound_message_id")
                    or conv.get("last_outbound_message_id"),
                    lead_id=conv.get("lead_id"),
                    campaign=conv.get("campaign"),
                )

        # 4 — explicit thread header equals a known conversation thread.
        if parsed.thread_id:
            conv = self.inbound.conversation(parsed.thread_id)
            if conv:
                return MatchResult(
                    thread_id=conv["thread_id"],
                    method="thread_id",
                    outbound_message_id=conv.get("last_outbound_message_id"),
                    lead_id=conv.get("lead_id"),
                    campaign=conv.get("campaign"),
                )

        # 5 — subject + sender fallback (address alone is never enough).
        nsubj = normalize_subject(parsed.subject)
        if parsed.sender and nsubj:
            for outbound in self.outbound.recent_for_recipient(parsed.sender):
                if normalize_subject(outbound.get("subject")) == nsubj:
                    thread = outbound.get("thread_id") or outbound["message_id"]
                    logger.debug("Matched %s via subject+sender → thread %s",
                                 parsed.message_id, thread)
                    return MatchResult(
                        thread_id=thread,
                        method="subject_sender",
                        outbound_message_id=outbound["message_id"],
                        lead_id=outbound.get("lead_id"),
                        campaign=outbound.get("campaign"),
                    )
            for conv in self.inbound.recent_conversations_for(parsed.sender):
                if normalize_subject(conv.get("subject")) == nsubj:
                    return MatchResult(
                        thread_id=conv["thread_id"],
                        method="subject_sender",
                        outbound_message_id=conv.get("last_outbound_message_id"),
                        lead_id=conv.get("lead_id"),
                        campaign=conv.get("campaign"),
                    )

        # 6 — nothing matched: start a new conversation.
        return MatchResult(thread_id=new_thread_id(), method="new")
