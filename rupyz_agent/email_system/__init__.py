"""
email_system
============
Production-ready Email Management System for rupyz — **outbound** sending and
**inbound** reply ingestion.

Outbound sub-systems
--------------------
* :mod:`~email_system.generation` — subject/personalization improvements,
  personalization & spam scores, CTA optimization.
* :mod:`~email_system.validation` — recipient validation, disposable/role
  detection, duplicate handling.
* :mod:`~email_system.queue`      — durable, schedule-aware, worker-ready queue.
* :mod:`~email_system.smtp_client`— SMTP with retry, timeout, SSL/TLS.
* :mod:`~email_system.tracking`   — lifecycle state machine with timestamps.
* :mod:`~email_system.store`      — ``emails`` + ``email_events`` tables.
* :mod:`~email_system.manager`    — :class:`EmailManager` facade.

Inbound sub-systems (ingestion only — **no AI classification**)
----------------------------------------------------------------
* :mod:`~email_system.imap_client`   — Gmail / Outlook / generic IMAP, SSL,
  config-driven credentials, multiple mailboxes.
* :mod:`~email_system.mail_poller`   — periodic UNSEEN polling with reconnects
  and graceful retry.
* :mod:`~email_system.email_parser`  — RFC-822 → normalized fields, quoted
  history and signature stripping, attachment metadata.
* :mod:`~email_system.thread_matcher`— Message-ID / In-Reply-To / References /
  Thread-ID conversation matching.
* :mod:`~email_system.inbound_store` — ``conversations`` + ``inbound_emails``
  tables (raw + parsed persistence).
* :mod:`~email_system.inbound`       — :class:`InboundProcessor`, which also
  marks matched outbound emails ``replied`` via the tracker.

Out of scope (future work): AI reply classification, CRM sync, Docker,
delivery/bounce webhooks.

Quick start
-----------
>>> from email_system import EmailManager
>>> mgr = EmailManager()
>>> mgr.queue_email("owner@brand.co.in", "Quick idea", "Hi ...", campaign="q3")
>>> mgr.process_queue()          # a worker tick: sends due, tracks results

>>> from email_system import MailPoller
>>> MailPoller().poll_once()     # ingest unread replies from config accounts
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from .manager import EmailManager
from .models import (
    EmailMessage,
    EmailStatus,
    SMTPResult,
    ValidationResult,
    new_message_id,
)
from .queue import EmailQueue
from .smtp_client import SMTPClient, SMTPConfig
from .store import EmailStore
from .tracking import EmailTracker
from . import generation, validation

# Inbound (reply ingestion) — parsing, threading, persistence; no AI.
from .email_parser import ParsedEmail, parse_email, clean_reply_text
from .imap_client import IMAPClient, IMAPConfig
from .inbound import InboundProcessor
from .inbound_store import InboundStore
from .mail_poller import MailPoller
from .thread_matcher import MatchResult, ThreadMatcher, normalize_subject

__all__ = [
    "EmailManager",
    "EmailQueue",
    "EmailStore",
    "EmailTracker",
    "SMTPClient",
    "SMTPConfig",
    "EmailMessage",
    "EmailStatus",
    "SMTPResult",
    "ValidationResult",
    "new_message_id",
    "generation",
    "validation",
    "configure_email_logging",
    # inbound
    "IMAPClient",
    "IMAPConfig",
    "MailPoller",
    "InboundProcessor",
    "InboundStore",
    "ThreadMatcher",
    "MatchResult",
    "ParsedEmail",
    "parse_email",
    "clean_reply_text",
    "normalize_subject",
]

logger = logging.getLogger("rupyz.email")
# Avoid "No handler" warnings if the host app hasn't configured logging.
logger.addHandler(logging.NullHandler())

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


def configure_email_logging(log_file: str | Path | None = None,
                            level: int = logging.INFO) -> logging.Logger:
    """
    Attach a detailed file handler to the ``rupyz.email`` logger.

    If *log_file* is omitted, the ``email.log_file`` config value is used.  Set
    it to an empty string in config to disable.  Idempotent — the same file
    handler is not added twice.
    """
    if log_file is None:
        try:
            from config_loader import get_email_settings
            log_file = get_email_settings().get("log_file", "")
        except Exception:  # noqa: BLE001
            log_file = ""

    if not log_file:
        return logger

    path = Path(log_file)
    if not path.is_absolute():
        path = _PROJECT_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)

    abspath = str(path.resolve())
    for h in logger.handlers:
        if isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", None) == abspath:
            return logger  # already configured

    handler = logging.FileHandler(abspath, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s"
    ))
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.info("Email logging configured → %s", abspath)
    return logger
