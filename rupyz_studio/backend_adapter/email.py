"""
backend_adapter.email
=====================
Wrapper over the existing ``email_system`` package.

Important context: your ``engagement_agent`` **already** routes its outreach
through this package whenever ``email.route_through_manager`` is true in
``config.yaml`` — see ``engagement_agent._get_email_manager()``.  So the email
system is functionally live the moment the UI calls ``run_sequence()``; what
was missing was visibility, not wiring.

This module supplies that visibility.  Every call below lands on a public
method of your own classes:

* :class:`email_system.manager.EmailManager` — queue, process, send, stats
* :class:`email_system.store.EmailStore` — status counts, listings, events
* :class:`email_system.tracking.EmailTracker` — lifecycle history
* :class:`email_system.queue.EmailQueue` — pending / due counters
* :class:`email_system.inbound_store.InboundStore` — conversations, replies
* :class:`email_system.mail_poller.MailPoller` — IMAP ingestion
* ``email_system.validation`` / ``email_system.generation`` — pure functions

Nothing here re-implements queueing, retry, scoring or parsing.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Iterable, Sequence

from backend_adapter import loader
from utils.errors import RunCancelledError, summarise

logger = logging.getLogger("rupyz_studio.adapter.email")

#: Outbound lifecycle states, in the order your state machine moves through them.
STATUS_ORDER: tuple[str, ...] = (
    "queued", "scheduled", "sending", "sent", "delivered",
    "replied", "bounced", "failed", "cancelled",
)

#: Badge tone per status, for the UI.
STATUS_TONES: dict[str, str] = {
    "queued": "neutral", "scheduled": "info", "sending": "info",
    "sent": "success", "delivered": "success", "replied": "success",
    "bounced": "warning", "failed": "danger", "cancelled": "neutral",
}

_MANAGER_LOCK = threading.RLock()
_MANAGER: Any = None


# --------------------------------------------------------------------------- #
# Object accessors
# --------------------------------------------------------------------------- #


def get_manager(refresh: bool = False) -> Any:
    """
    Return a cached :class:`~email_system.manager.EmailManager`.

    Constructed with no arguments, exactly as ``engagement_agent`` does, so it
    resolves the same database and SMTP settings from ``config.yaml``.
    """
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None or refresh:
            _MANAGER = loader.attr("email_system", "EmailManager")()
        return _MANAGER


def get_store() -> Any:
    """Return the manager's :class:`~email_system.store.EmailStore`."""
    return get_manager().store


def get_tracker() -> Any:
    """Return an :class:`~email_system.tracking.EmailTracker` over the same store."""
    return loader.attr("email_system", "EmailTracker")(get_store())


def get_inbound_store() -> Any:
    """Return an :class:`~email_system.inbound_store.InboundStore` on the same DB."""
    store = loader.attr("email_system", "InboundStore")(str(get_store().db_path))
    store.init_db()
    return store


def reset_cache() -> None:
    """Drop the cached manager (after a settings change)."""
    global _MANAGER
    with _MANAGER_LOCK:
        _MANAGER = None


# --------------------------------------------------------------------------- #
# Outbound — reads
# --------------------------------------------------------------------------- #


def outbound_stats(campaign: str | None = None) -> dict[str, int]:
    """Return ``{status: count}`` via ``EmailManager.stats``."""
    return dict(get_manager().stats(campaign) or {})


def pending_count() -> int:
    """Number of messages waiting in the queue."""
    return int(get_manager().pending_count())


def due_count() -> int:
    """Number of messages whose scheduled time has arrived."""
    return int(get_manager().queue.due_count())


def list_by_status(status: str, limit: int = 100) -> list[dict[str, Any]]:
    """List outbound messages in a given lifecycle state."""
    return [dict(r) for r in (get_store().list_by_status(status, limit) or [])]


def all_recent(limit_per_status: int = 60) -> list[dict[str, Any]]:
    """Collect recent messages across every status, newest first."""
    rows: list[dict[str, Any]] = []
    for status in STATUS_ORDER:
        try:
            rows.extend(list_by_status(status, limit_per_status))
        except Exception as exc:  # noqa: BLE001 - one bad status must not blank the page
            logger.debug("Could not list status %s: %s", status, exc)
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return rows


def message(message_id: str) -> dict[str, Any] | None:
    """Fetch one outbound message row."""
    row = get_store().get(message_id)
    return dict(row) if row else None


def message_history(message_id: str) -> list[dict[str, Any]]:
    """Return the lifecycle events recorded for a message."""
    return [dict(e) for e in (get_manager().history(message_id) or [])]


def recent_for_recipient(recipient: str, limit: int = 10) -> list[dict[str, Any]]:
    """Return recent messages sent to one address."""
    return [dict(r) for r in (get_store().recent_for_recipient(recipient, limit) or [])]


def campaigns(limit: int = 40) -> list[str]:
    """Distinct campaign names seen in the outbound table."""
    names: set[str] = set()
    for row in all_recent(limit_per_status=limit):
        value = str(row.get("campaign") or "").strip()
        if value:
            names.add(value)
    return sorted(names)


# --------------------------------------------------------------------------- #
# Outbound — writes (all delegated)
# --------------------------------------------------------------------------- #


def queue_email(
    recipient: str,
    subject: str,
    body: str,
    *,
    campaign: str | None = None,
    lead_id: str | None = None,
    company: dict[str, Any] | None = None,
    scheduled_at: str | None = None,
    enhance: bool = True,
    dedupe: bool = True,
) -> dict[str, Any]:
    """
    Queue one email through ``EmailManager.queue_email``.

    Validation, enhancement, dedupe and scoring are the manager's own; this
    only forwards the arguments and returns its result dict unchanged.
    """
    return dict(
        get_manager().queue_email(
            recipient, subject, body, campaign=campaign, lead_id=lead_id,
            company=company, scheduled_at=scheduled_at, enhance=enhance, dedupe=dedupe,
        )
    )


def queue_for_lead(
    lead: dict[str, Any], messages: dict[str, Any], campaign: str | None = None
) -> dict[str, Any]:
    """Queue a lead's personalised copy via ``EmailManager.queue_for_lead``."""
    return dict(get_manager().queue_for_lead(lead, messages, campaign=campaign))


def process_queue(
    limit: int | None = None,
    *,
    on_progress: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, int]:
    """
    Run one worker tick through ``EmailManager.process_queue``.

    The manager claims and sends a batch in a single call, so cancellation is
    checked before starting rather than mid-batch — which keeps the store's
    claim/retry bookkeeping consistent.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise RunCancelledError("Queue processing cancelled before starting")
    if on_progress is not None:
        on_progress(f"Processing up to {limit or 'the configured batch'} message(s)…")
    summary = dict(get_manager().process_queue(limit) or {})
    logger.info("Queue tick complete: %s", summary)
    return summary


def send_now(message_id: str) -> dict[str, Any]:
    """Force-send a single queued message via ``EmailManager.send_now``."""
    return dict(get_manager().send_now(message_id) or {})


def cancel_message(message_id: str, reason: str = "cancelled from Rupyz Studio") -> None:
    """Mark a queued message cancelled via ``EmailTracker.mark_cancelled``."""
    get_tracker().mark_cancelled(message_id, reason)


# --------------------------------------------------------------------------- #
# Validation and generation — pure functions, called directly
# --------------------------------------------------------------------------- #


def validate_address(address: str) -> dict[str, Any]:
    """Validate one recipient via ``email_system.validation.validate_email``."""
    module = loader.load("email_system.validation")
    result = module.validate_email(address)
    payload = result.to_dict() if hasattr(result, "to_dict") else {}
    try:
        payload["sendable"] = bool(module.is_sendable(result))
    except Exception:  # noqa: BLE001 - is_sendable takes policy kwargs in some versions
        payload["sendable"] = bool(payload.get("valid"))
    return payload


def validate_many(addresses: Iterable[str]) -> list[dict[str, Any]]:
    """Validate a batch of addresses, one row per address."""
    return [validate_address(a) for a in addresses if str(a).strip()]


def score_draft(subject: str, body: str, company: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Score a draft using your generation helpers.

    Returns spam score, personalisation score, an improved subject and the CTA
    optimisation — every value produced by ``email_system.generation``.
    """
    module = loader.load("email_system.generation")
    payload: dict[str, Any] = {}
    try:
        payload["spam_score"] = float(module.spam_score(subject, body))
    except Exception as exc:  # noqa: BLE001
        logger.debug("spam_score failed: %s", summarise(exc))
    try:
        payload["personalization_score"] = float(
            module.personalization_score(body, company or {})
        )
    except Exception:  # noqa: BLE001 - signature differs across versions
        try:
            payload["personalization_score"] = float(module.personalization_score(body))
        except Exception as exc:  # noqa: BLE001
            logger.debug("personalization_score failed: %s", summarise(exc))
    try:
        payload["improved_subject"] = str(module.improve_subject(subject, company))
    except Exception as exc:  # noqa: BLE001
        logger.debug("improve_subject failed: %s", summarise(exc))
    try:
        new_body, cta, changed = module.optimize_cta(body)
        payload["cta"] = {"text": cta, "changed": bool(changed), "body": new_body}
    except Exception as exc:  # noqa: BLE001
        logger.debug("optimize_cta failed: %s", summarise(exc))
    return payload


# --------------------------------------------------------------------------- #
# Inbound
# --------------------------------------------------------------------------- #


def inbound_counts() -> dict[str, int]:
    """Return ``{"inbound_emails": n, "conversations": n}``."""
    return dict(get_inbound_store().counts() or {})


def recent_replies(limit: int = 100) -> list[dict[str, Any]]:
    """
    List recent inbound replies newest-first.

    Reads the ``inbound_emails`` table your :class:`InboundStore` owns.
    """
    store = get_inbound_store()
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM inbound_emails ORDER BY received_at DESC LIMIT ?", (int(limit),)
        ).fetchall()
    return [dict(r) for r in rows]


def conversations(limit: int = 100) -> list[dict[str, Any]]:
    """List conversation threads newest-first."""
    store = get_inbound_store()
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM conversations ORDER BY last_message_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(r) for r in rows]


def conversation_history(thread_id: str) -> list[dict[str, Any]]:
    """Return the full message history for a thread."""
    return [dict(r) for r in (get_inbound_store().conversation_history(thread_id) or [])]


def poll_inbox(
    *, on_progress: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, int]:
    """
    Ingest unread replies via ``MailPoller.poll_once``.

    Accounts, mailboxes and credentials come from the ``inbound:`` block of your
    ``config.yaml`` — this passes no arguments and overrides nothing.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise RunCancelledError("Inbox poll cancelled before starting")
    if on_progress is not None:
        on_progress("Connecting to configured IMAP accounts…")
    poller = loader.attr("email_system", "MailPoller")()
    summary = dict(poller.poll_once() or {})
    logger.info("Inbox poll complete: %s", summary)
    return summary


def inbound_configured() -> dict[str, Any]:
    """
    Report whether inbound polling can run, without attempting a connection.

    Returns the ``inbound:`` settings plus a per-account readiness flag.
    """
    from backend_adapter.config_bridge import get_config

    try:
        settings = dict(
            loader.attr("config_loader", "get_inbound_settings")()
        )
    except Exception:  # noqa: BLE001
        settings = dict((get_config().get("inbound") or {}))
    accounts = settings.get("accounts") or []
    ready = [
        {
            "name": a.get("name") or "account",
            "provider": a.get("provider") or "generic",
            "user": a.get("user") or "",
            "mailboxes": a.get("mailboxes") or ["INBOX"],
            "ready": bool(a.get("user") and a.get("password")),
        }
        for a in accounts
    ]
    return {
        "enabled": bool(settings.get("enabled")),
        "poll_interval_seconds": settings.get("poll_interval_seconds", 120),
        "accounts": ready,
        "any_ready": any(a["ready"] for a in ready),
    }


def outbound_configured() -> dict[str, Any]:
    """Report SMTP readiness and the email policy the manager will apply."""
    from backend_adapter.config_bridge import get_config, get_smtp_settings

    smtp = get_smtp_settings()
    try:
        settings = dict(loader.attr("config_loader", "get_email_settings")())
    except Exception:  # noqa: BLE001
        settings = dict(get_config().get("email") or {})
    return {
        "host": smtp.get("host", ""),
        "port": smtp.get("port", ""),
        "user": smtp.get("user", ""),
        "ready": bool(smtp.get("host") and smtp.get("user") and smtp.get("password")),
        "dry_run": bool(settings.get("dry_run")),
        "batch_size": settings.get("batch_size", 50),
        "max_retries": settings.get("max_retries", 3),
        "route_through_manager": bool(settings.get("route_through_manager", True)),
        "reject_disposable": bool(settings.get("reject_disposable", True)),
        "reject_role_based": bool(settings.get("reject_role_based", False)),
        "default_campaign": settings.get("default_campaign", "default"),
    }


def database_path() -> str:
    """Path of the SQLite file backing the email tables."""
    try:
        return str(get_store().db_path)
    except Exception:  # noqa: BLE001
        return ""
