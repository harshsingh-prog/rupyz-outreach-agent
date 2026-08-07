"""
email_system.smtp_client
-------------------------
Production SMTP sender.

Improvements over the original one-shot ``engagement_agent._send_email``:

* **Retry logic** with exponential backoff for *transient* failures only.
* **Timeout handling** — per-connection socket timeout; timeouts are transient.
* **SSL / TLS** — implicit SSL (465) or STARTTLS (587), configurable.
* **Exception classification** — 5xx / auth / refused → *permanent* (no retry);
  connection/disconnect/timeout / 4xx → *transient* (retry).  Each attempt's
  SMTP code + message is captured on the :class:`SMTPResult`.
* **Configurable** — reads ``smtp:`` and ``email:`` config via config_loader.
* **Testable** — a ``transport_factory`` can be injected so retry/timeout/TLS
  behaviour is exercised offline with a fake transport (no sockets).

The client never raises on send failure; it returns an :class:`SMTPResult`
describing what happened, so callers (queue/tracking) can decide retry vs fail.
"""

from __future__ import annotations

import logging
import smtplib
import socket
import ssl
import sys
import time
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from .models import SMTPResult

# Allow importing config_loader whether run as a package or standalone.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from config_loader import get_email_settings, get_smtp_settings  # noqa: E402

logger = logging.getLogger("rupyz.email")

# SMTP reply codes we treat as permanent (do not retry).
_PERMANENT_CODES = {500, 501, 502, 503, 510, 511, 521, 530, 535, 538,
                    550, 551, 552, 553, 554}


@dataclass
class SMTPConfig:
    """Resolved SMTP transport configuration."""

    host: str
    port: int
    user: str
    password: str
    from_name: str = "rupyz Team"
    use_ssl: bool = False
    use_tls: bool = True
    timeout: int = 30
    max_retries: int = 3
    retry_backoff: float = 5.0
    retry_multiplier: float = 2.0
    dry_run: bool = False

    @classmethod
    def from_config(cls, config_path=None) -> "SMTPConfig":
        smtp = get_smtp_settings(config_path)
        email = get_email_settings(config_path)
        return cls(
            host=smtp["host"],
            port=int(smtp["port"]),
            user=smtp["user"],
            password=smtp["password"],
            from_name=smtp["from_name"],
            use_ssl=bool(email["use_ssl"]),
            use_tls=bool(email["use_tls"]),
            timeout=int(email["timeout_seconds"]),
            max_retries=int(email["max_retries"]),
            retry_backoff=float(email["retry_backoff_seconds"]),
            retry_multiplier=float(email["retry_backoff_multiplier"]),
            dry_run=bool(email["dry_run"]),
        )

    @property
    def configured(self) -> bool:
        return bool(self.host and self.user and self.password)


def _default_transport(host: str, port: int, timeout: int, use_ssl: bool):
    """Create a real smtplib transport (implicit SSL or plain+STARTTLS)."""
    if use_ssl:
        return smtplib.SMTP_SSL(host, port, timeout=timeout,
                                context=ssl.create_default_context())
    return smtplib.SMTP(host, port, timeout=timeout)


class SMTPClient:
    """
    SMTP sender with retry, timeout and TLS handling.

    Parameters
    ----------
    config : SMTPConfig | None
        Transport configuration.  Defaults to :meth:`SMTPConfig.from_config`.
    transport_factory : callable | None
        ``factory(host, port, timeout, use_ssl) -> SMTP-like`` object providing
        ``ehlo``/``starttls``/``login``/``sendmail``/``quit`` and usable as a
        context manager.  Injected in tests to simulate failures without a
        network.  Defaults to a real smtplib transport.
    sleep : callable | None
        ``sleep(seconds)`` hook (injected in tests to avoid real waiting).
    """

    def __init__(self, config: SMTPConfig | None = None,
                 transport_factory=None, sleep=None):
        self.config = config or SMTPConfig.from_config()
        self._transport_factory = transport_factory or _default_transport
        self._sleep = sleep or time.sleep

    # ------------------------------------------------------------------ #
    def _build_message(self, to_email: str, subject: str, body: str,
                       message_id: str | None, from_addr: str) -> MIMEMultipart:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"{self.config.from_name} <{from_addr}>"
        msg["To"] = to_email
        if message_id:
            msg["Message-ID"] = message_id
        msg.attach(MIMEText(body, "plain", "utf-8"))
        return msg

    def _attempt(self, to_email: str, from_addr: str, raw: str) -> SMTPResult:
        """One connect→send cycle.  Returns an SMTPResult (never raises)."""
        cfg = self.config
        try:
            server = self._transport_factory(cfg.host, cfg.port, cfg.timeout, cfg.use_ssl)
            try:
                server.ehlo()
                if not cfg.use_ssl and cfg.use_tls:
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                if cfg.user and cfg.password:
                    server.login(cfg.user, cfg.password)
                server.sendmail(from_addr, [to_email], raw)
            finally:
                try:
                    server.quit()
                except Exception:  # noqa: BLE001 — quit errors are non-fatal
                    pass
            return SMTPResult(ok=True, code=250, response="250 OK")

        except smtplib.SMTPResponseException as exc:
            code = int(getattr(exc, "smtp_code", 0) or 0)
            text = _decode(getattr(exc, "smtp_error", b"")) or str(exc)
            permanent = code in _PERMANENT_CODES or 500 <= code < 600
            return SMTPResult(ok=False, code=code, response=text,
                              error=text, permanent=permanent)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused,
                smtplib.SMTPAuthenticationError, smtplib.SMTPNotSupportedError) as exc:
            return SMTPResult(ok=False, code=_first_code(exc), response=str(exc),
                              error=str(exc), permanent=True)
        except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected,
                smtplib.SMTPHeloError) as exc:
            return SMTPResult(ok=False, response=str(exc), error=str(exc),
                              permanent=False)
        except (socket.timeout, TimeoutError) as exc:
            return SMTPResult(ok=False, response="timeout", error=str(exc) or "timeout",
                              permanent=False)
        except (OSError, smtplib.SMTPException) as exc:
            # Unknown connection/transport error — treat as transient.
            return SMTPResult(ok=False, response=str(exc), error=str(exc),
                              permanent=False)

    # ------------------------------------------------------------------ #
    def send(self, to_email: str, subject: str, body: str,
             message_id: str | None = None, from_addr: str | None = None) -> SMTPResult:
        """
        Send one email, retrying transient failures with exponential backoff.

        Returns an :class:`SMTPResult` with the final outcome and attempt count.
        """
        cfg = self.config
        from_addr = from_addr or cfg.user

        if cfg.dry_run:
            logger.info("[dry-run] would send to %s | subject=%r", to_email, subject)
            return SMTPResult(ok=True, code=250, response="dry-run", attempts=0)

        if not cfg.configured:
            logger.warning("SMTP not configured — cannot send to %s", to_email)
            return SMTPResult(ok=False, response="SMTP not configured",
                              error="missing host/user/password", permanent=True,
                              attempts=0)

        raw = self._build_message(to_email, subject, body, message_id, from_addr).as_string()

        attempts = 0
        backoff = cfg.retry_backoff
        last = SMTPResult(ok=False, response="not attempted")
        # total tries = 1 initial + max_retries
        for i in range(cfg.max_retries + 1):
            attempts += 1
            last = self._attempt(to_email, from_addr, raw)
            last.attempts = attempts
            if last.ok:
                logger.info("Email sent to %s (attempt %d) | %s", to_email, attempts,
                            message_id or "-")
                return last
            if last.permanent:
                logger.error("Permanent SMTP failure to %s (attempt %d): %s",
                             to_email, attempts, last.error)
                return last
            # transient — retry unless this was the last attempt
            if i < cfg.max_retries:
                logger.warning("Transient SMTP failure to %s (attempt %d): %s — "
                               "retrying in %.1fs", to_email, attempts, last.error, backoff)
                self._sleep(backoff)
                backoff *= cfg.retry_multiplier
        logger.error("SMTP failed to %s after %d attempts: %s",
                     to_email, attempts, last.error)
        return last


def _decode(val) -> str:
    if isinstance(val, bytes):
        try:
            return val.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return str(val)
    return str(val or "")


def _first_code(exc) -> int | None:
    """Best-effort extraction of an SMTP code from a refusal exception."""
    recips = getattr(exc, "recipients", None)
    if isinstance(recips, dict) and recips:
        first = next(iter(recips.values()))
        if isinstance(first, (tuple, list)) and first:
            try:
                return int(first[0])
            except (TypeError, ValueError):
                return None
    code = getattr(exc, "smtp_code", None)
    try:
        return int(code) if code is not None else None
    except (TypeError, ValueError):
        return None
