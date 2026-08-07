"""
mail_poller.py — Module 2 of the inbound Email Management System.

A polling service that periodically reads **unread** mail from the configured
IMAP accounts and hands each raw message to the
:class:`~email_system.inbound.InboundProcessor` (which parses, thread-matches,
de-duplicates and persists it).

Behaviour
---------
* Multiple accounts and multiple mailboxes per account.
* UNSEEN-only reads, capped by ``inbound.max_messages_per_poll``.
* Duplicate-safe: the processor skips already-ingested Message-IDs, so lost
  ``\\Seen`` flags or overlapping polls never double-store a reply.
* Graceful retry: connect/login failures are retried with exponential backoff
  (``connect_retries`` × ``retry_backoff_seconds``); a connection dropped
  mid-poll triggers one reconnect and the mailbox is re-polled.
* Per-account isolation: one broken account never stops the others.
* Detailed logging on the ``rupyz.email.inbound`` logger (which propagates to
  the ``rupyz.email`` file handler configured by ``configure_email_logging``).

``poll_once()`` is the worker tick (ready for cron); ``run()`` is a simple
foreground loop honouring ``inbound.poll_interval_seconds``.

No classification, no AI — ingestion only.
"""

from __future__ import annotations

import imaplib
import logging
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from config_loader import get_inbound_settings

from .imap_client import IMAPClient, IMAPConfig
from .inbound import InboundProcessor

logger = logging.getLogger("rupyz.email.inbound")


class MailPoller:
    """
    Periodically ingest unread replies from one or more IMAP accounts.

    Parameters
    ----------
    accounts :
        Iterable of :class:`IMAPConfig` or raw account dicts.  Defaults to
        ``inbound.accounts`` from config.yaml.
    processor :
        The :class:`InboundProcessor` to hand raw messages to.
    settings :
        Overrides merged over :func:`config_loader.get_inbound_settings`.
    client_factory :
        ``f(IMAPConfig) -> IMAPClient`` — injectable for offline tests.
    sleep :
        Injectable sleep function (tests pass a recorder).
    """

    def __init__(
        self,
        accounts: Iterable[IMAPConfig | dict[str, Any]] | None = None,
        processor: InboundProcessor | None = None,
        settings: dict[str, Any] | None = None,
        client_factory: Callable[[IMAPConfig], IMAPClient] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        config_path: str | Path | None = None,
    ):
        self.settings: dict[str, Any] = dict(get_inbound_settings(config_path))
        if settings:
            self.settings.update(settings)

        raw_accounts = accounts if accounts is not None else self.settings.get("accounts") or []
        self.accounts: list[IMAPConfig] = [
            a if isinstance(a, IMAPConfig) else IMAPConfig.from_account(a)
            for a in raw_accounts
        ]
        self.processor = processor or InboundProcessor()
        self._client_factory = client_factory or (lambda cfg: IMAPClient(cfg))
        self._sleep = sleep

    # ------------------------------------------------------------------ #
    # One tick
    # ------------------------------------------------------------------ #
    def poll_once(self) -> dict[str, int]:
        """
        Poll every configured account once.

        Returns a summary::

            {"accounts", "mailboxes", "fetched", "stored", "duplicates",
             "matched", "errors"}
        """
        summary = {"accounts": 0, "mailboxes": 0, "fetched": 0, "stored": 0,
                   "duplicates": 0, "matched": 0, "errors": 0}

        for cfg in self.accounts:
            if not cfg.configured:
                logger.warning("Skipping unconfigured IMAP account '%s' "
                               "(host/user/password missing)", cfg.name)
                summary["errors"] += 1
                continue

            try:
                client = self._connect_with_retry(cfg)
            except Exception as exc:  # noqa: BLE001 — isolate account failures
                logger.error("IMAP connect failed for account '%s': %s",
                             cfg.name, exc)
                summary["errors"] += 1
                continue

            summary["accounts"] += 1
            try:
                for mailbox in cfg.mailboxes:
                    try:
                        self._poll_mailbox(client, cfg, mailbox, summary)
                    except (imaplib.IMAP4.abort, OSError) as exc:
                        logger.warning(
                            "IMAP connection dropped on '%s'/%s (%s) — "
                            "reconnecting once", cfg.name, mailbox, exc)
                        client.close()
                        try:
                            client = self._connect_with_retry(cfg)
                            self._poll_mailbox(client, cfg, mailbox, summary)
                        except Exception as exc2:  # noqa: BLE001
                            logger.error("Re-poll of '%s'/%s failed: %s",
                                         cfg.name, mailbox, exc2)
                            summary["errors"] += 1
                    except Exception as exc:  # noqa: BLE001
                        logger.error("Error polling '%s'/%s: %s",
                                     cfg.name, mailbox, exc)
                        summary["errors"] += 1
            finally:
                client.close()

        logger.info("poll_once summary: %s", summary)
        return summary

    # ------------------------------------------------------------------ #
    def _poll_mailbox(self, client: IMAPClient, cfg: IMAPConfig,
                      mailbox: str, summary: dict[str, int]) -> None:
        """Read the unread messages of one mailbox into the processor."""
        client.select(mailbox)
        summary["mailboxes"] += 1

        cap = int(self.settings.get("max_messages_per_poll") or 50)
        uids = client.unseen_uids()[:cap]
        if uids:
            logger.info("Account '%s' mailbox %r: %d unread message(s)",
                        cfg.name, mailbox, len(uids))

        mark_seen = bool(self.settings.get("mark_seen", True))
        for uid in uids:
            raw = client.fetch_raw(uid)
            summary["fetched"] += 1
            result = self.processor.process_raw(raw, account=cfg.name,
                                                mailbox=mailbox)
            if result["duplicate"]:
                summary["duplicates"] += 1
            elif result["stored"]:
                summary["stored"] += 1
                if result.get("matched_outbound_message_id"):
                    summary["matched"] += 1
            if mark_seen:
                try:
                    client.mark_seen(uid)
                except Exception as exc:  # noqa: BLE001 — dedupe still protects us
                    logger.warning("Could not mark uid %s seen on '%s'/%s: %s",
                                   uid, cfg.name, mailbox, exc)

    def _connect_with_retry(self, cfg: IMAPConfig) -> IMAPClient:
        """Connect to an account, retrying with exponential backoff."""
        retries = int(self.settings.get("connect_retries") or 0)
        backoff = float(self.settings.get("retry_backoff_seconds") or 0)
        attempt = 0
        while True:
            client = self._client_factory(cfg)
            try:
                client.connect()
                return client
            except Exception as exc:  # noqa: BLE001
                client.close()
                attempt += 1
                if attempt > retries:
                    raise
                wait = backoff * (2 ** (attempt - 1))
                logger.warning(
                    "IMAP connect attempt %d/%d failed for '%s' (%s) — "
                    "retrying in %.1fs", attempt, retries, cfg.name, exc, wait)
                if wait > 0:
                    self._sleep(wait)

    # ------------------------------------------------------------------ #
    # Loop
    # ------------------------------------------------------------------ #
    def run(self, max_polls: int | None = None,
            interval: float | None = None) -> None:
        """
        Poll forever (or ``max_polls`` times), sleeping ``interval`` seconds
        between polls (default: ``inbound.poll_interval_seconds``).

        In production this can run under systemd/supervisor/cron;
        ``poll_once()`` alone is the cron-friendly tick.
        """
        if interval is None:
            interval = float(self.settings.get("poll_interval_seconds") or 120)
        polls = 0
        logger.info("Mail poller starting: %d account(s), interval=%.0fs",
                    len(self.accounts), interval)
        while True:
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 — the loop must survive
                logger.error("poll_once crashed: %s", exc)
            polls += 1
            if max_polls is not None and polls >= max_polls:
                break
            try:
                self._sleep(interval)
            except KeyboardInterrupt:
                logger.info("Mail poller interrupted — exiting cleanly")
                break


# ---------------------------------------------------------------------------
# CLI entry-point:  python -m email_system.mail_poller [--once]
# ---------------------------------------------------------------------------
if __name__ == "__main__":  # pragma: no cover
    import argparse

    from . import configure_email_logging

    parser = argparse.ArgumentParser(description="rupyz inbound mail poller")
    parser.add_argument("--once", action="store_true",
                        help="poll a single time and exit (cron-friendly)")
    parser.add_argument("--interval", type=float, default=None,
                        help="seconds between polls (default: config)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    configure_email_logging()

    poller = MailPoller()
    if not poller.accounts:
        raise SystemExit("No inbound accounts configured — add inbound.accounts "
                         "to config.yaml (see .env.example for credentials).")
    if args.once:
        poller.poll_once()
    else:
        poller.run(interval=args.interval)
