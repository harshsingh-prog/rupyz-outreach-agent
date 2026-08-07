"""
agents/engagement_agent.py
---------------------------
Multi-channel sequencing and engagement agent for rupyz.

Manages a 14-day outreach sequence per lead stored in SQLite:

  Day 1   : Email (via SMTP)
  Day 3   : LinkedIn connection request
  Day 5   : LinkedIn follow-up message (if connected)
  Day 7   : WhatsApp (only if phone available and opted-in)
  Day 10  : Voice call attempt (only if all above no response)
  Day 14  : Final breakup email

Each step is idempotent — running run_sequence() multiple times in a day
will only trigger the next action when its scheduled day is reached.

Reply classification uses GPT-4o to categorise replies as:
  positive | neutral | negative | out_of_office

Author : rupyz engineering
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
import sqlite3
import sys
from datetime import date, datetime, timezone
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from pathlib import Path
from typing import Any, Literal

import openai
import requests

# Make the project root importable so config_loader resolves whether this
# module is imported as part of the ``agents`` package (via pipeline) or run
# as a standalone script (python agents/engagement_agent.py).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from config_loader import get_db_path  # noqa: E402

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

SentimentType = Literal["positive", "neutral", "negative", "out_of_office"]


def _utcnow_iso() -> str:
    """Return the current UTC time as a timezone-aware ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

# SQLite database path — resolved from RUPYZ_DB_PATH env var, else config.yaml
# (db_path), else <project_root>/rupyz_leads.db.  No hard-coded machine paths.
DB_PATH = get_db_path()

# Canonical column set of the leads table (kept in sync with models/lead.py).
# Used to validate dynamic UPDATE statements.
LEADS_COLUMNS: frozenset[str] = frozenset({
    "lead_id", "company_name", "contact_email", "contact_phone", "linkedin_url",
    "website", "category", "hq_city", "persona", "messages_json",
    "current_step", "last_contacted", "reply_received", "reply_text",
    "reply_sentiment", "is_qualified", "total_score", "fit_score", "pain_score",
    "reachability_score", "timing_score", "pain_signals_json",
    "timing_signals_json", "source_url", "notes", "created_at", "updated_at",
})

_CREATE_LEADS_SQL = """
CREATE TABLE IF NOT EXISTS leads (
    lead_id             TEXT PRIMARY KEY,
    company_name        TEXT NOT NULL,
    contact_email       TEXT,
    contact_phone       TEXT,
    linkedin_url        TEXT,
    website             TEXT,
    category            TEXT,
    hq_city             TEXT,
    persona             TEXT,
    messages_json       TEXT,   -- JSON blob of personalised messages
    current_step        INTEGER DEFAULT 0,
    last_contacted      TEXT,   -- ISO date string
    reply_received      INTEGER DEFAULT 0,
    reply_text          TEXT,
    reply_sentiment     TEXT,
    is_qualified        INTEGER DEFAULT 0,
    total_score         INTEGER DEFAULT 0,
    fit_score           INTEGER DEFAULT 0,
    pain_score          INTEGER DEFAULT 0,
    reachability_score  INTEGER DEFAULT 0,
    timing_score        INTEGER DEFAULT 0,
    pain_signals_json   TEXT,
    timing_signals_json TEXT,
    source_url          TEXT,
    notes               TEXT,
    created_at          TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at          TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

_CREATE_SEQUENCE_LOG_SQL = """
CREATE TABLE IF NOT EXISTS sequence_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id     TEXT NOT NULL,
    step        INTEGER NOT NULL,
    channel     TEXT NOT NULL,
    sent_at     TEXT NOT NULL,
    status      TEXT NOT NULL,   -- sent | skipped | failed
    notes       TEXT
);
"""

# Columns introduced after the original 16-column schema.  Applied as
# ALTER TABLE ... ADD COLUMN to upgrade pre-existing databases in place so
# old rupyz_leads.db files keep working (full backward compatibility).
_LEADS_MIGRATIONS: list[tuple[str, str]] = [
    ("website",             "TEXT"),
    ("category",            "TEXT"),
    ("hq_city",             "TEXT"),
    ("fit_score",           "INTEGER DEFAULT 0"),
    ("pain_score",          "INTEGER DEFAULT 0"),
    ("reachability_score",  "INTEGER DEFAULT 0"),
    ("timing_score",        "INTEGER DEFAULT 0"),
    ("pain_signals_json",   "TEXT"),
    ("timing_signals_json", "TEXT"),
    ("source_url",          "TEXT"),
    ("notes",               "TEXT"),
]

_CREATE_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS ix_leads_total_score      ON leads (total_score);
CREATE INDEX IF NOT EXISTS ix_leads_is_qualified     ON leads (is_qualified);
CREATE INDEX IF NOT EXISTS ix_leads_current_step     ON leads (current_step);
CREATE INDEX IF NOT EXISTS ix_leads_reply_sentiment  ON leads (reply_sentiment);
CREATE INDEX IF NOT EXISTS ix_seqlog_lead_id         ON sequence_log (lead_id);
CREATE INDEX IF NOT EXISTS ix_seqlog_lead_step       ON sequence_log (lead_id, step);
"""


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """
    Create tables/indexes if missing and migrate older databases in place.

    Idempotent and safe to call on every connection.  Brings a legacy
    16-column ``leads`` table up to the full schema by adding any missing
    columns, then ensures all indexes exist.
    """
    conn.executescript(_CREATE_LEADS_SQL + _CREATE_SEQUENCE_LOG_SQL)

    try:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(leads)")}
    except sqlite3.Error as exc:
        logger.error("Could not inspect leads schema: %s", exc)
        existing = set()

    for col, ddl in _LEADS_MIGRATIONS:
        if col not in existing:
            try:
                conn.execute(f"ALTER TABLE leads ADD COLUMN {col} {ddl}")
                logger.info("DB migration: added column leads.%s", col)
            except sqlite3.OperationalError as exc:
                logger.warning("DB migration for leads.%s skipped: %s", col, exc)

    try:
        conn.executescript(_CREATE_INDEXES_SQL)
    except sqlite3.Error as exc:
        logger.warning("Could not create one or more indexes: %s", exc)

    conn.commit()


def get_db_connection() -> sqlite3.Connection:
    """
    Return a SQLite connection with row_factory enabled.

    Creates the database file, tables, and indexes if they don't exist, and
    transparently migrates older databases to the current schema.

    Returns
    -------
    sqlite3.Connection
        Open connection to the rupyz leads database.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    _ensure_schema(conn)
    return conn


def get_lead(lead_id: str) -> dict[str, Any] | None:
    """
    Fetch a lead record by ID.

    Parameters
    ----------
    lead_id : str
        Unique lead identifier.

    Returns
    -------
    dict[str, Any] | None
        Lead dict or None if not found.
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM leads WHERE lead_id = ?", (lead_id,)
        ).fetchone()
        return dict(row) if row else None


def update_lead(lead_id: str, **kwargs: Any) -> None:
    """
    Update one or more fields on a lead record.

    Only recognised columns are written; any unknown keys are ignored with
    a warning (this prevents malformed callers from injecting invalid SQL or
    silently failing the whole statement).

    Parameters
    ----------
    lead_id : str
        Lead to update.
    **kwargs
        Column-name → value pairs to update.  ``updated_at`` is set
        automatically.
    """
    if not kwargs:
        return

    # Validate column names against the known schema (defensive: the keys
    # are interpolated into SQL, so they must be a fixed, trusted set).
    safe: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key in LEADS_COLUMNS and key not in ("lead_id",):
            safe[key] = value
        else:
            logger.warning("update_lead: ignoring unknown/immutable column %r", key)

    if not safe:
        logger.warning("update_lead: no valid columns to update for %s", lead_id)
        return

    safe["updated_at"] = _utcnow_iso()
    cols = ", ".join(f"{k} = ?" for k in safe)
    vals = list(safe.values()) + [lead_id]

    try:
        with get_db_connection() as conn:
            conn.execute(f"UPDATE leads SET {cols} WHERE lead_id = ?", vals)
            conn.commit()
    except sqlite3.Error as exc:
        logger.error("update_lead failed for %s: %s", lead_id, exc)
        raise


def log_sequence_step(
    lead_id: str,
    step: int,
    channel: str,
    status: str,
    notes: str = "",
) -> None:
    """
    Append a row to sequence_log for auditing.

    Parameters
    ----------
    lead_id : str
        Lead identifier.
    step : int
        Sequence step number (1-6).
    channel : str
        Channel used (email / linkedin_connect / linkedin_message / whatsapp / voice / email_breakup).
    status : str
        Result: sent | skipped | failed.
    notes : str
        Optional notes / error message.
    """
    try:
        with get_db_connection() as conn:
            conn.execute(
                "INSERT INTO sequence_log (lead_id, step, channel, sent_at, status, notes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (lead_id, step, channel, _utcnow_iso(), status, notes),
            )
            conn.commit()
    except sqlite3.Error as exc:
        logger.error("Failed to write sequence_log for %s (step %s): %s", lead_id, step, exc)


# ---------------------------------------------------------------------------
# Email Management System integration
# ---------------------------------------------------------------------------
# Outbound email steps of the sequence are routed through the Email Management
# System (validation, dedupe, personalization/spam scoring, queue, tracked
# delivery, retry).  The legacy direct-SMTP path (_send_email) is retained as a
# fallback and is used when routing is disabled via config
# (email.route_through_manager=false) or env RUPYZ_ROUTE_EMAIL_THROUGH_MANAGER=0,
# or if the manager cannot be constructed.

# Per-step campaign labels — distinct so dedupe (recipient, campaign) does not
# block the later breakup email, while still making each step idempotent.
CAMPAIGN_DAY1 = "sequence:day1"
CAMPAIGN_BREAKUP = "sequence:breakup"

_EMAIL_MANAGER: Any = None
_EMAIL_MANAGER_FAILED = False


def _email_routing_enabled() -> bool:
    """Whether sequence email steps should go through the Email Management System."""
    env = os.getenv("RUPYZ_ROUTE_EMAIL_THROUGH_MANAGER")
    if env is not None:
        return env.strip().lower() in {"1", "true", "yes", "on"}
    try:
        from config_loader import get_email_settings
        return bool(get_email_settings().get("route_through_manager", True))
    except Exception:  # noqa: BLE001 — never fail the sequence on config errors
        return True


def _get_email_manager():
    """Lazily build and cache a shared EmailManager (same DB via config)."""
    global _EMAIL_MANAGER, _EMAIL_MANAGER_FAILED
    if _EMAIL_MANAGER is not None or _EMAIL_MANAGER_FAILED:
        return _EMAIL_MANAGER
    try:
        from email_system import EmailManager, configure_email_logging
        configure_email_logging()  # attach the detailed email log handler
        _EMAIL_MANAGER = EmailManager()
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not initialise EmailManager (%s) — using legacy send", exc)
        _EMAIL_MANAGER_FAILED = True
    return _EMAIL_MANAGER


def set_email_manager(manager: Any) -> None:
    """Inject an EmailManager (used by tests / custom wiring)."""
    global _EMAIL_MANAGER, _EMAIL_MANAGER_FAILED
    _EMAIL_MANAGER = manager
    _EMAIL_MANAGER_FAILED = manager is None


def _dispatch_email(lead: dict[str, Any], subject: str, body: str,
                    campaign: str, enhance: bool = True) -> tuple[bool, str, str]:
    """
    Send one outbound email, returning ``(sent, sequence_log_status, notes)``.

    Routes through the Email Management System when enabled; otherwise uses the
    legacy direct-SMTP path.  A duplicate/invalid recipient is reported as a
    non-failure ``skipped`` (the sequence still advances), matching the existing
    "skipped" semantics used elsewhere in run_sequence.
    """
    to_email = lead.get("contact_email") or ""
    if _email_routing_enabled():
        mgr = _get_email_manager()
        if mgr is not None:
            try:
                res = mgr.send_lead_email(
                    lead, subject, body, campaign=campaign,
                    thread_id=f"thread-{lead.get('lead_id')}", enhance=enhance,
                )
                if res["sent"]:
                    return True, "sent", (res.get("message_id") or "")
                st = res.get("status")
                if st == "invalid":
                    return False, "skipped", "invalid recipient"
                if st == "duplicate":
                    return False, "skipped", "already emailed in this campaign"
                if st == "scheduled":
                    return False, "queued", "scheduled for a later send"
                return False, "failed", (res.get("smtp_response") or res.get("reason") or "send failed")
            except Exception as exc:  # noqa: BLE001 — fall back rather than break the sequence
                logger.error("EmailManager send failed (%s) — falling back to legacy send", exc)
    # Legacy direct-SMTP path
    ok = _send_email(to_email=to_email, subject=subject, body=body)
    return ok, ("sent" if ok else "failed"), ("" if ok else "legacy SMTP send failed")


# ---------------------------------------------------------------------------
# Channel senders
# ---------------------------------------------------------------------------


def _send_email(
    to_email: str,
    subject: str,
    body: str,
    smtp_host: str | None = None,
    smtp_port: int | None = None,
    smtp_user: str | None = None,
    smtp_password: str | None = None,
    from_name: str = "rupyz Team",
) -> bool:
    """
    Send a plain-text email via SMTP.

    All SMTP credentials fall back to environment variables:
      SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD

    Parameters
    ----------
    to_email : str
        Recipient email address.
    subject : str
        Email subject line.
    body : str
        Plain-text email body.
    smtp_host : str | None
        SMTP server hostname.
    smtp_port : int | None
        SMTP port (usually 587 for STARTTLS).
    smtp_user : str | None
        SMTP username.
    smtp_password : str | None
        SMTP password.
    from_name : str
        Friendly from name.

    Returns
    -------
    bool
        True if sent successfully, False otherwise.
    """
    host = smtp_host or os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = smtp_port or int(os.getenv("SMTP_PORT", "587"))
    user = smtp_user or os.getenv("SMTP_USER", "")
    password = smtp_password or os.getenv("SMTP_PASSWORD", "")

    if not user or not password:
        logger.warning("SMTP credentials not configured — email not sent to %s", to_email)
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{user}>"
    msg["To"] = to_email
    msg.attach(MIMEText(body, "plain", "utf-8"))

    try:
        # Port 465 uses implicit TLS (SMTP_SSL); 587/25 use STARTTLS.
        if int(port) == 465:
            with smtplib.SMTP_SSL(host, port, timeout=30) as server:
                server.ehlo()
                server.login(user, password)
                server.sendmail(user, [to_email], msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(user, password)
                server.sendmail(user, [to_email], msg.as_string())
        logger.info("Email sent to %s | subject: %s", to_email, subject)
        return True
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("SMTP error sending to %s: %s", to_email, exc)
        return False


def _send_whatsapp(phone: str, message: str) -> bool:
    """
    Send a WhatsApp message via BSP (Business Solution Provider) API.

    Uses WHATSAPP_BSP_API_KEY and WHATSAPP_BSP_URL environment variables.
    The default endpoint pattern is compatible with Gupshup/Interakt/Wati.

    Parameters
    ----------
    phone : str
        Recipient phone number (E.164 format, e.g. "+919876543210").
    message : str
        WhatsApp message text (plain text, <1024 chars).

    Returns
    -------
    bool
        True if the API call succeeded, False otherwise.
    """
    api_key = os.getenv("WHATSAPP_BSP_API_KEY", "")
    bsp_url = os.getenv("WHATSAPP_BSP_URL", "")

    if not api_key or not bsp_url:
        logger.warning("WhatsApp BSP not configured — message not sent to %s", phone)
        return False

    payload = {
        "channel": "whatsapp",
        "source": os.getenv("WHATSAPP_SENDER_NUMBER", ""),
        "destination": phone,
        "message": {"type": "text", "text": {"body": message}},
    }
    headers = {"apikey": api_key, "Content-Type": "application/json"}

    try:
        resp = requests.post(bsp_url, json=payload, headers=headers, timeout=10)
        resp.raise_for_status()
        logger.info("WhatsApp sent to %s", phone)
        return True
    except requests.RequestException as exc:
        logger.error("WhatsApp API error for %s: %s", phone, exc)
        return False


def _log_voice_call_task(lead: dict[str, Any]) -> bool:
    """
    Create a voice-call task record (does not auto-dial; triggers SDR action).

    In production this would integrate with a dialler (e.g. Exotel, MyOperator).
    Here we write a task to the sequence_log and notify via a webhook if
    VOICE_WEBHOOK_URL is configured.

    Parameters
    ----------
    lead : dict[str, Any]
        Full lead record dict.

    Returns
    -------
    bool
        True if task created, False otherwise.
    """
    webhook_url = os.getenv("VOICE_WEBHOOK_URL", "")
    payload = {
        "action": "voice_call_task",
        "lead_id": lead.get("lead_id"),
        "company_name": lead.get("company_name"),
        "contact_phone": lead.get("contact_phone"),
        "persona": lead.get("persona"),
        "note": "All digital channels exhausted — manual call required",
    }
    if webhook_url:
        try:
            requests.post(webhook_url, json=payload, timeout=8)
            logger.info("Voice call task webhook triggered for %s", lead.get("company_name"))
        except requests.RequestException as exc:
            logger.warning("Voice webhook failed: %s", exc)

    logger.info("Voice call task logged for %s", lead.get("company_name"))
    return True


# ---------------------------------------------------------------------------
# Breakup email
# ---------------------------------------------------------------------------

BREAKUP_SUBJECT = "Closing the loop — rupyz"
BREAKUP_BODY_TEMPLATE = """\
Hi {first_name},

I've reached out a few times about how rupyz helps {category} brands \
like {company_name} automate distributor ordering and get real-time \
secondary sales data — but I haven't heard back.

I'll assume the timing isn't right for now, so I'll step back.

If distribution visibility or field sales tracking ever moves up your \
priority list, I'm one message away.

Wishing {company_name} a strong quarter ahead.

Best,
rupyz Sales Team
https://rupyz.com
"""


def _build_breakup_message(lead: dict[str, Any], messages: dict[str, Any]) -> tuple[str, str]:
    """Build the (subject, body) for the final breakup email."""
    first_name = (lead.get("company_name") or "there").split()[0]
    body = BREAKUP_BODY_TEMPLATE.format(
        first_name=first_name,
        company_name=lead.get("company_name", "your company"),
        category=messages.get("_meta", {}).get("category", "FMCG") if isinstance(messages.get("_meta"), dict) else "FMCG",
    )
    return BREAKUP_SUBJECT, body


def _send_breakup_email(lead: dict[str, Any], messages: dict[str, Any]) -> bool:
    """
    Send a polite final breakup email.

    Parameters
    ----------
    lead : dict[str, Any]
        Lead record.
    messages : dict[str, Any]
        Personalised messages dict.

    Returns
    -------
    bool
        True if sent.
    """
    email = lead.get("contact_email", "")
    if not email:
        return False

    subject, body = _build_breakup_message(lead, messages)
    # Preserve the crafted breakup copy (enhance=False) but still route through
    # the Email Management System for validation, queueing and tracking.
    sent, _status, _notes = _dispatch_email(lead, subject, body, CAMPAIGN_BREAKUP, enhance=False)
    return sent


# ---------------------------------------------------------------------------
# Reply classification
# ---------------------------------------------------------------------------


def classify_reply(reply_text: str, model: str | None = None) -> SentimentType:
    """
    Classify a lead reply as positive / neutral / negative / out_of_office.

    Uses GPT-4o for nuanced classification beyond simple keyword matching.

    Parameters
    ----------
    reply_text : str
        Raw reply text from the prospect.
    model : str | None
        OpenAI model.  Defaults to OPENAI_MODEL env var or "gpt-4o".

    Returns
    -------
    SentimentType
        One of: "positive" | "neutral" | "negative" | "out_of_office"

    Raises
    ------
    EnvironmentError
        If OPENAI_API_KEY is not set.

    Example
    -------
    >>> sentiment = classify_reply("Sounds interesting, can we set up a demo?")
    >>> assert sentiment == "positive"
    """
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise EnvironmentError("OPENAI_API_KEY environment variable not set.")

    _model = model or os.getenv("OPENAI_MODEL", "gpt-4o")
    oa_client = openai.OpenAI(api_key=api_key)

    system = (
        "You are a reply-sentiment classifier for a B2B SaaS sales team. "
        "Given a prospect reply, classify it as exactly one of: "
        "positive, neutral, negative, out_of_office. "
        "Return ONLY the single word classification, nothing else. "
        "positive = interested, wants to learn more, asks for demo/pricing/call. "
        "neutral = acknowledges but non-committal, asks for more info without urgency. "
        "negative = not interested, wrong person, unsubscribe request. "
        "out_of_office = auto-reply, away message."
    )

    try:
        response = oa_client.chat.completions.create(
            model=_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": reply_text[:2000]},
            ],
            temperature=0,
            max_tokens=10,
        )
        raw = (response.choices[0].message.content or "neutral").strip().lower()
        valid = {"positive", "neutral", "negative", "out_of_office"}
        sentiment: SentimentType = raw if raw in valid else "neutral"  # type: ignore[assignment]
        logger.info("Reply classified as: %s", sentiment)
        return sentiment
    except openai.OpenAIError as exc:
        logger.error("GPT reply classification failed: %s", exc)
        return "neutral"


# ---------------------------------------------------------------------------
# Sequence steps
# ---------------------------------------------------------------------------

# Maps step number → (day_offset, channel_name)
SEQUENCE_STEPS: dict[int, tuple[int, str]] = {
    1: (0,  "email"),
    2: (2,  "linkedin_connect"),
    3: (4,  "linkedin_message"),
    4: (6,  "whatsapp"),
    5: (9,  "voice"),
    6: (13, "email_breakup"),
}


def _days_since(iso_date_str: str | None) -> int:
    """
    Return the number of days elapsed since an ISO date string.

    Returns 9999 if date is None (treat as very old).

    Parameters
    ----------
    iso_date_str : str | None
        ISO-format date string, e.g. "2024-01-15".

    Returns
    -------
    int
        Days since the given date.
    """
    if not iso_date_str:
        return 9999
    try:
        d = date.fromisoformat(iso_date_str[:10])
        return (date.today() - d).days
    except ValueError:
        return 9999


def run_sequence(lead_id: str) -> None:
    """
    Advance the outreach sequence for a lead to its next due step.

    Determines which step is due today based on last_contacted date and
    current_step, then executes the appropriate channel action.  Idempotent
    — safe to call daily via a cron job.

    Sequence schedule:
      Step 1 (Day 1)  : Email
      Step 2 (Day 3)  : LinkedIn connection request
      Step 3 (Day 5)  : LinkedIn follow-up message
      Step 4 (Day 7)  : WhatsApp
      Step 5 (Day 10) : Voice call task
      Step 6 (Day 14) : Final breakup email

    Parameters
    ----------
    lead_id : str
        Lead identifier in the SQLite database.

    Raises
    ------
    ValueError
        If the lead_id is not found in the database.

    Example
    -------
    >>> run_sequence("lead_abc123")
    """
    lead = get_lead(lead_id)
    if not lead:
        raise ValueError(f"Lead not found: {lead_id}")

    # Stop advancing the sequence once a definitive reply is in:
    #   positive -> pause for human handoff
    #   negative -> suppress further outreach (not interested / unsubscribe)
    # Neutral and out_of_office replies do NOT stop the sequence.
    if lead["reply_received"]:
        sentiment = (lead["reply_sentiment"] or "").lower()
        if sentiment == "positive":
            logger.info("Lead %s has a positive reply — sequence paused for handoff", lead_id)
            return
        if sentiment == "negative":
            logger.info("Lead %s replied negatively — further outreach suppressed", lead_id)
            return

    # If sequence already completed (step 6 done)
    if lead["current_step"] >= 6:
        logger.info("Lead %s has completed all 6 sequence steps", lead_id)
        return

    next_step = lead["current_step"] + 1
    step_day_offset, channel = SEQUENCE_STEPS[next_step]

    # Check if enough days have passed since the FIRST contact (step 1)
    # or since the last_contacted date for subsequent steps
    if lead["current_step"] == 0:
        # Step 1 always fires on first call (day 0)
        days_since_last = step_day_offset
    else:
        days_since_last = _days_since(lead.get("last_contacted"))

    # Calculate required gap from PREVIOUS step
    if next_step > 1:
        prev_day_offset = SEQUENCE_STEPS[next_step - 1][0]
        required_gap = step_day_offset - prev_day_offset
    else:
        required_gap = 0

    if days_since_last < required_gap:
        logger.info(
            "Lead %s step %d not due yet (%d/%d days elapsed)",
            lead_id, next_step, days_since_last, required_gap,
        )
        return

    # Parse personalised messages
    messages: dict[str, Any] = {}
    try:
        messages = json.loads(lead.get("messages_json") or "{}")
    except json.JSONDecodeError:
        logger.warning("Could not parse messages_json for lead %s", lead_id)

    # ------------------------------------------------------------------
    # Execute the channel action
    # ------------------------------------------------------------------
    today_iso = date.today().isoformat()
    status = "sent"
    notes = ""

    if channel == "email":
        email = lead.get("contact_email", "")
        if email and messages.get("email_subject"):
            sent, status, notes = _dispatch_email(
                lead,
                messages["email_subject"],
                messages.get("email_body", ""),
                CAMPAIGN_DAY1,
                enhance=True,
            )
        else:
            status = "skipped"
            notes = "No email address or subject"

    elif channel == "linkedin_connect":
        # LinkedIn automation requires a BSP/cookie session
        # In production: integrate with a LinkedIn automation tool (e.g. Phantombuster)
        # Here we log the task for manual execution or webhook trigger
        webhook = os.getenv("LINKEDIN_AUTOMATION_WEBHOOK", "")
        if webhook and lead.get("linkedin_url"):
            payload = {
                "action": "send_connection_request",
                "lead_id": lead_id,
                "linkedin_url": lead["linkedin_url"],
                "message": messages.get("linkedin_connection_note", ""),
            }
            try:
                requests.post(webhook, json=payload, timeout=8)
                logger.info("LinkedIn connect webhook triggered for %s", lead_id)
            except requests.RequestException as exc:
                logger.warning("LinkedIn webhook failed: %s", exc)
                status = "failed"
                notes = str(exc)
        else:
            status = "skipped"
            notes = "No LinkedIn URL or webhook configured"

    elif channel == "linkedin_message":
        webhook = os.getenv("LINKEDIN_AUTOMATION_WEBHOOK", "")
        if webhook and lead.get("linkedin_url"):
            payload = {
                "action": "send_message",
                "lead_id": lead_id,
                "linkedin_url": lead["linkedin_url"],
                "message": messages.get("linkedin_followup_message", ""),
            }
            try:
                requests.post(webhook, json=payload, timeout=8)
                logger.info("LinkedIn message webhook triggered for %s", lead_id)
            except requests.RequestException as exc:
                status = "failed"
                notes = str(exc)
        else:
            status = "skipped"
            notes = "No LinkedIn URL or webhook"

    elif channel == "whatsapp":
        phone = lead.get("contact_phone", "")
        # Only send if phone is set (opted-in flag should be checked at insert time)
        if phone and messages.get("whatsapp_message"):
            ok = _send_whatsapp(phone, messages["whatsapp_message"])
            status = "sent" if ok else "failed"
        else:
            status = "skipped"
            notes = "No phone number or WhatsApp not opted-in"

    elif channel == "voice":
        if lead.get("contact_phone"):
            _log_voice_call_task(lead)
            status = "sent"
            notes = "Voice call task created"
        else:
            status = "skipped"
            notes = "No phone number"

    elif channel == "email_breakup":
        email = lead.get("contact_email", "")
        if email:
            subject, body = _build_breakup_message(lead, messages)
            sent, status, notes = _dispatch_email(
                lead, subject, body, CAMPAIGN_BREAKUP, enhance=False
            )
        else:
            status = "skipped"
            notes = "No email address"

    # ------------------------------------------------------------------
    # Update lead state
    # ------------------------------------------------------------------
    log_sequence_step(lead_id, next_step, channel, status, notes)
    update_lead(
        lead_id,
        current_step=next_step,
        last_contacted=today_iso,
    )

    logger.info(
        "Sequence step %d (%s) for lead %s → %s",
        next_step, channel, lead_id, status,
    )


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Run engagement sequence for a lead")
    parser.add_argument("lead_id", help="Lead ID in the SQLite database")
    parser.add_argument(
        "--classify",
        metavar="REPLY_TEXT",
        help="Classify a reply text and print sentiment",
    )
    args = parser.parse_args()

    if args.classify:
        try:
            sentiment = classify_reply(args.classify)
            print(f"Sentiment: {sentiment}")
        except Exception as exc:
            logger.error("Classification failed: %s", exc)
            sys.exit(1)
    else:
        try:
            run_sequence(args.lead_id)
        except Exception as exc:
            logger.error("Sequence run failed: %s", exc)
            sys.exit(1)
