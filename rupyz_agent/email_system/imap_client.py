"""
imap_client.py — Module 1 of the inbound Email Management System.

A small, reusable IMAP client for receiving replies from customer mailboxes.

Supported providers
-------------------
* **Gmail**            (``provider: gmail``   → imap.gmail.com:993, SSL)
* **Outlook / M365**   (``provider: outlook`` → outlook.office365.com:993, SSL)
* **Generic IMAP**     (``provider: generic`` → supply ``host``/``port``)

Design notes
------------
* Credentials are config-driven (``inbound.accounts`` in config.yaml, with
  ``${ENV_VAR}`` placeholders resolved by ``config_loader``); nothing is
  hard-coded.
* Secure by default: implicit SSL (``IMAP4_SSL``) when ``use_ssl`` is true,
  otherwise STARTTLS is negotiated before login.  Plaintext logins are never
  performed.
* All message operations are **UID-based** (stable across mailbox changes,
  unlike sequence numbers).
* The network transport is injectable (``transport_factory``) so every code
  path is testable offline with a fake IMAP server.

Only ingestion primitives live here — polling cadence, duplicate handling and
persistence are the poller's / processor's job.
"""

from __future__ import annotations

import imaplib
import logging
import os
import re
import ssl
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger("rupyz.email.inbound")

# Provider presets — applied by IMAPConfig.from_account.  "generic" supplies
# nothing and therefore requires an explicit host.
PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "gmail": {"host": "imap.gmail.com", "port": 993, "use_ssl": True},
    "google": {"host": "imap.gmail.com", "port": 993, "use_ssl": True},
    "outlook": {"host": "outlook.office365.com", "port": 993, "use_ssl": True},
    "office365": {"host": "outlook.office365.com", "port": 993, "use_ssl": True},
    "microsoft365": {"host": "outlook.office365.com", "port": 993, "use_ssl": True},
    "m365": {"host": "outlook.office365.com", "port": 993, "use_ssl": True},
    "generic": {},
}

_ENV_PLACEHOLDER = re.compile(r"^\$\{([A-Za-z0-9_]+)\}$")


def _expand_env(value: Any) -> Any:
    """Resolve a lone ``${ENV_VAR}`` placeholder (defensive double-check —
    config_loader already expands these, but accounts may also be built by
    hand)."""
    if isinstance(value, str):
        m = _ENV_PLACEHOLDER.match(value.strip())
        if m:
            return os.getenv(m.group(1), "")
    return value


def _to_bool(value: Any, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


@dataclass
class IMAPConfig:
    """Resolved connection settings for one mailbox account."""

    host: str = ""
    port: int = 993
    user: str = ""
    password: str = ""
    use_ssl: bool = True
    mailboxes: tuple[str, ...] = ("INBOX",)
    name: str = "default"
    provider: str = "generic"
    timeout: int = 30

    @property
    def configured(self) -> bool:
        """True when the account has everything needed to authenticate."""
        return bool(self.host and self.user and self.password)

    @classmethod
    def from_account(cls, account: dict[str, Any]) -> "IMAPConfig":
        """
        Build a config from one ``inbound.accounts`` entry, applying provider
        presets and coercing types.  Unknown providers behave like ``generic``.
        """
        provider = str(account.get("provider") or "generic").strip().lower()
        preset = PROVIDER_PRESETS.get(provider, {})

        host = str(_expand_env(account.get("host")) or preset.get("host", "") or "")

        port_raw = account.get("port") or preset.get("port", 993)
        try:
            port = int(port_raw)
        except (TypeError, ValueError):
            logger.warning("Invalid IMAP port %r for account %r — using 993",
                           port_raw, account.get("name"))
            port = 993

        use_ssl = _to_bool(account.get("use_ssl"), bool(preset.get("use_ssl", True)))

        user = str(_expand_env(account.get("user")) or "")
        password = str(_expand_env(account.get("password")) or "")

        raw_boxes = account.get("mailboxes") or ["INBOX"]
        if isinstance(raw_boxes, str):
            raw_boxes = [raw_boxes]
        mailboxes = tuple(str(m).strip() for m in raw_boxes if str(m).strip()) or ("INBOX",)

        name = str(account.get("name") or user or provider or "default")
        timeout_raw = account.get("timeout") or 30
        try:
            timeout = int(timeout_raw)
        except (TypeError, ValueError):
            timeout = 30

        return cls(host=host, port=port, user=user, password=password,
                   use_ssl=use_ssl, mailboxes=mailboxes, name=name,
                   provider=provider, timeout=timeout)


def _default_transport(host: str, port: int, timeout: int, use_ssl: bool):
    """Open a real IMAP connection: implicit SSL, or plain + STARTTLS."""
    if use_ssl:
        return imaplib.IMAP4_SSL(host, port, timeout=timeout)
    conn = imaplib.IMAP4(host, port, timeout=timeout)
    conn.starttls(ssl.create_default_context())
    return conn


class IMAPClient:
    """
    Thin, testable wrapper over one IMAP account.

    Parameters
    ----------
    config : IMAPConfig
        Connection settings for the account.
    transport_factory : callable | None
        ``f(host, port, timeout, use_ssl) -> imaplib-like connection``.
        Defaults to a real ``imaplib`` connection; tests inject a fake.
    """

    def __init__(self, config: IMAPConfig,
                 transport_factory: Callable[[str, int, int, bool], Any] | None = None):
        self.config = config
        self._factory = transport_factory or _default_transport
        self._conn: Any = None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    @property
    def connected(self) -> bool:
        return self._conn is not None

    def connect(self) -> None:
        """Open the transport and authenticate.  Raises on failure."""
        cfg = self.config
        if not cfg.configured:
            raise ValueError(
                f"IMAP account '{cfg.name}' is not configured "
                "(host, user and password are required)"
            )
        conn = self._factory(cfg.host, cfg.port, cfg.timeout, cfg.use_ssl)
        typ, _data = conn.login(cfg.user, cfg.password)
        if str(typ).upper() != "OK":
            raise imaplib.IMAP4.error(f"IMAP login failed for '{cfg.name}': {typ}")
        self._conn = conn
        logger.info("IMAP connected: account=%s host=%s:%s ssl=%s",
                    cfg.name, cfg.host, cfg.port, cfg.use_ssl)

    def close(self) -> None:
        """Log out and drop the connection (never raises)."""
        if self._conn is not None:
            try:
                self._conn.logout()
            except Exception:  # noqa: BLE001 — best-effort teardown
                pass
            self._conn = None

    def __enter__(self) -> "IMAPClient":
        self.connect()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Mailbox operations (UID-based)
    # ------------------------------------------------------------------ #
    def select(self, mailbox: str = "INBOX") -> None:
        """Select a mailbox for subsequent operations."""
        typ, data = self._require().select(mailbox)
        if str(typ).upper() != "OK":
            raise imaplib.IMAP4.error(f"cannot select mailbox {mailbox!r}: {data}")
        logger.debug("Selected mailbox %r on %s", mailbox, self.config.name)

    def unseen_uids(self) -> list[str]:
        """Return UIDs of unread messages in the selected mailbox."""
        typ, data = self._require().uid("search", None, "UNSEEN")
        if str(typ).upper() != "OK":
            raise imaplib.IMAP4.error(f"UNSEEN search failed: {typ}")
        blob = data[0] if data else b""
        if isinstance(blob, (bytes, bytearray)):
            blob = blob.decode("ascii", "ignore")
        return [u for u in str(blob or "").split() if u]

    def fetch_raw(self, uid: str) -> bytes:
        """Fetch the full RFC-822 bytes of one message by UID."""
        typ, data = self._require().uid("fetch", str(uid), "(RFC822)")
        if str(typ).upper() != "OK":
            raise imaplib.IMAP4.error(f"fetch failed for uid {uid}: {typ}")
        for part in data or []:
            if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                return bytes(part[1])
        raise imaplib.IMAP4.error(f"no RFC822 payload returned for uid {uid}")

    def mark_seen(self, uid: str) -> None:
        """Flag a message ``\\Seen`` so it is not re-read next poll."""
        self._require().uid("store", str(uid), "+FLAGS", "(\\Seen)")

    # ------------------------------------------------------------------ #
    def _require(self) -> Any:
        if self._conn is None:
            raise imaplib.IMAP4.error("IMAP client is not connected — call connect() first")
        return self._conn
