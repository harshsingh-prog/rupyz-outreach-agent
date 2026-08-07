"""
email_parser.py — Module 4 of the inbound Email Management System.

Parses raw RFC-822 bytes into a normalized :class:`ParsedEmail`:

* sender (address + display name) and recipients
* subject (MIME-decoded)
* plain-text and HTML bodies
* attachment **metadata** (filename, content type, size — content is not
  persisted in this milestone)
* Date header (ISO-8601) plus Message-ID / In-Reply-To / References /
  Thread-ID headers, normalized for matching
* ``cleaned_text`` — the reply with quoted history removed and signatures
  stripped where recognisable

Everything is stdlib (``email`` with ``policy.default``); no network, no AI.
"""

from __future__ import annotations

import hashlib
import html as _html
import logging
import re
from dataclasses import dataclass, field
from email import message_from_bytes, policy, utils
from typing import Any

logger = logging.getLogger("rupyz.email.inbound")

_MSGID_RE = re.compile(r"<[^<>\s]+>")


# ---------------------------------------------------------------------------
# Header normalization
# ---------------------------------------------------------------------------
def normalize_message_id(value: str | None) -> str:
    """
    Normalize a Message-ID-ish header to ``<local@domain>`` form.

    Extracts the first ``<...>`` token if present (headers sometimes carry
    comments), otherwise wraps the bare value in angle brackets.  Returns ``""``
    for empty input.
    """
    s = (value or "").strip()
    if not s:
        return ""
    m = _MSGID_RE.search(s)
    if m:
        return m.group(0)
    return f"<{s.strip('<>').strip()}>"


def extract_message_ids(value: str | None) -> list[str]:
    """All ``<...>`` message-ids in a header (e.g. References), in order."""
    return _MSGID_RE.findall(value or "")


def synthesized_message_id(raw: bytes) -> str:
    """
    Deterministic fallback id for messages that arrive without a Message-ID —
    stable across polls so duplicate detection still works.
    """
    digest = hashlib.sha256(raw or b"").hexdigest()[:24]
    return f"<{digest}@synthesized.rupyz.local>"


# ---------------------------------------------------------------------------
# Result object
# ---------------------------------------------------------------------------
@dataclass
class ParsedEmail:
    """Normalized view of one inbound message."""

    message_id: str
    in_reply_to: str = ""
    references: list[str] = field(default_factory=list)
    thread_id: str = ""                    # Thread-Id / X-GM-THRID style header, if any
    sender: str = ""                       # bare address
    sender_name: str = ""
    recipients: list[str] = field(default_factory=list)
    subject: str = ""
    date_iso: str = ""                     # Date: header as ISO-8601 ("" if absent)
    text_body: str = ""
    html_body: str = ""
    cleaned_text: str = ""                 # quotes + signature stripped
    attachments: list[dict[str, Any]] = field(default_factory=list)
    raw_size: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "in_reply_to": self.in_reply_to,
            "references": list(self.references),
            "thread_id": self.thread_id,
            "sender": self.sender,
            "sender_name": self.sender_name,
            "recipients": list(self.recipients),
            "subject": self.subject,
            "date_iso": self.date_iso,
            "text_body": self.text_body,
            "html_body": self.html_body,
            "cleaned_text": self.cleaned_text,
            "attachments": list(self.attachments),
            "raw_size": self.raw_size,
        }


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def parse_email(raw: bytes) -> ParsedEmail:
    """Parse raw RFC-822 bytes into a :class:`ParsedEmail`."""
    msg = message_from_bytes(raw or b"", policy=policy.default)

    message_id = normalize_message_id(msg.get("Message-ID")) or synthesized_message_id(raw)
    in_reply_to = normalize_message_id(msg.get("In-Reply-To"))
    references = extract_message_ids(msg.get("References"))
    thread_id = str(msg.get("Thread-Id") or msg.get("X-GM-THRID")
                    or msg.get("Thread-Index") or "").strip()

    sender_name, sender = utils.parseaddr(str(msg.get("From") or ""))
    recipients = [addr for _n, addr in
                  utils.getaddresses([str(v) for v in (msg.get_all("To") or [])])
                  if addr]

    subject = str(msg.get("Subject") or "")

    date_iso = ""
    date_hdr = msg.get("Date")
    if date_hdr:
        try:
            date_iso = utils.parsedate_to_datetime(str(date_hdr)).isoformat()
        except (TypeError, ValueError):
            logger.debug("Unparseable Date header: %r", date_hdr)

    text_body, html_body, attachments = _extract_parts(msg)
    base_text = text_body or html_to_text(html_body)
    cleaned = clean_reply_text(base_text)

    return ParsedEmail(
        message_id=message_id,
        in_reply_to=in_reply_to,
        references=references,
        thread_id=thread_id,
        sender=(sender or "").strip().lower(),
        sender_name=sender_name or "",
        recipients=[r.strip().lower() for r in recipients],
        subject=subject,
        date_iso=date_iso,
        text_body=text_body,
        html_body=html_body,
        cleaned_text=cleaned,
        attachments=attachments,
        raw_size=len(raw or b""),
    )


def _part_text(part: Any) -> str:
    """Best-effort decode of one text part."""
    try:
        return str(part.get_content())
    except Exception:  # noqa: BLE001 — charset edge cases
        payload = part.get_payload(decode=True)
        if not payload:
            return ""
        charset = part.get_content_charset() or "utf-8"
        try:
            return payload.decode(charset, "replace")
        except LookupError:
            return payload.decode("utf-8", "replace")


def _extract_parts(msg: Any) -> tuple[str, str, list[dict[str, Any]]]:
    """Walk the MIME tree → (text_body, html_body, attachments-metadata)."""
    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []

    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        if part.is_multipart():
            continue
        filename = part.get_filename()
        disposition = part.get_content_disposition()
        ctype = (part.get_content_type() or "").lower()

        if filename or disposition == "attachment":
            payload = part.get_payload(decode=True) or b""
            attachments.append({
                "filename": filename or "",
                "content_type": ctype,
                "size": len(payload),
            })
            continue

        if ctype == "text/plain":
            text_parts.append(_part_text(part))
        elif ctype == "text/html":
            html_parts.append(_part_text(part))
        # other inline types (images etc.) are ignored for body purposes

    return ("\n".join(p for p in text_parts if p).strip(),
            "\n".join(p for p in html_parts if p).strip(),
            attachments)


# ---------------------------------------------------------------------------
# HTML → text fallback
# ---------------------------------------------------------------------------
_HTML_BLOCK_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.I | re.S)
_HTML_BR_RE = re.compile(r"<\s*(br|/p|/div|/tr|/li)\s*/?\s*>", re.I)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def html_to_text(html_body: str) -> str:
    """Very small HTML→text conversion used only when no plain part exists."""
    if not html_body:
        return ""
    s = _HTML_BLOCK_RE.sub(" ", html_body)
    s = _HTML_BR_RE.sub("\n", s)
    s = _HTML_TAG_RE.sub(" ", s)
    s = _html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


# ---------------------------------------------------------------------------
# Reply cleaning — remove quoted history and signatures where possible
# ---------------------------------------------------------------------------
_ON_WROTE_RE = re.compile(r"^On .{0,300}wrote:\s*$", re.I)
_ORIGINAL_MSG_RE = re.compile(r"^-{2,}\s*(Original|Forwarded) Message\s*-{2,}\s*$", re.I)
_UNDERSCORE_RULE_RE = re.compile(r"^_{8,}\s*$")
_MOBILE_SIG_RE = re.compile(
    r"^\s*(Sent|Get)\s+(from|Outlook for)\s+(my\s+)?"
    r"(iPhone|iPad|Android|Samsung|Galaxy|mobile|iOS|Windows|Mail)", re.I)
_OUTLOOK_HDRS = ("sent:", "to:", "date:", "subject:", "cc:")
_CLOSERS = {
    "regards", "best regards", "warm regards", "kind regards",
    "thanks", "thank you", "many thanks", "thanks & regards",
    "cheers", "best", "sincerely", "yours sincerely",
}


def _quote_start(lines: list[str]) -> int:
    """Index at which quoted history begins, or len(lines)."""
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if s.startswith(">"):
            return i
        if _ON_WROTE_RE.match(s) or _ORIGINAL_MSG_RE.match(s) or _UNDERSCORE_RULE_RE.match(s):
            return i
        if s.lower().startswith("from:"):
            lookahead = [lines[j].strip().lower()
                         for j in range(i + 1, min(i + 5, len(lines)))]
            if any(l.startswith(_OUTLOOK_HDRS) for l in lookahead):
                return i
    return len(lines)


def clean_reply_text(text: str) -> str:
    """
    Strip quoted email history and (heuristically) signatures from a reply.

    Conservative by design: when in doubt the line is kept — the raw and full
    text bodies are always persisted alongside, so nothing is lost.
    """
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    # 1. Cut at the first quoted-history marker.
    lines = lines[:_quote_start(lines)]
    # Drop any stray quoted lines that appeared before the marker.
    lines = [l for l in lines if not l.lstrip().startswith(">")]

    # 2. RFC-3676 signature delimiter "-- ".
    for i, l in enumerate(lines):
        if l.rstrip() == "--" and l.startswith("--"):
            lines = lines[:i]
            break

    # 3. Mobile-client signatures.
    for i, l in enumerate(lines):
        if _MOBILE_SIG_RE.match(l):
            lines = lines[:i]
            break

    # 4. Trailing sign-off block ("Regards,\nName\nTitle") in the last lines.
    non_empty = [(i, l.strip()) for i, l in enumerate(lines) if l.strip()]
    for i, s in non_empty[-6:]:
        if s.rstrip(",.!:;").lower() in _CLOSERS and i > 0:
            lines = lines[:i]
            break

    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()
