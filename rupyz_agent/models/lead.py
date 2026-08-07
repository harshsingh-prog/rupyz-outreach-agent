"""
models/lead.py
--------------
SQLAlchemy ORM models for the rupyz outreach system.

Two tables:
  leads        — one row per prospect company
  sequence_log — one row per outreach action taken

Also provides:
  - Alembic migration initialisation helpers (run_migrations)
  - A CLI command to initialise the database: python models/lead.py init

The SQLite database path is read from the RUPYZ_DB_PATH environment variable
or defaults to ``rupyz_leads.db`` in the project root.

Author : rupyz engineering
"""

from __future__ import annotations

import enum
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, relationship, sessionmaker

# ---------------------------------------------------------------------------
# Database URL
# ---------------------------------------------------------------------------

try:
    import sys as _sys
    from pathlib import Path as _Path
    _ROOT = _Path(__file__).resolve().parent.parent
    if str(_ROOT) not in _sys.path:
        _sys.path.insert(0, str(_ROOT))
    from config_loader import get_db_path as _get_db_path
    _DB_FILE = str(_get_db_path())
except Exception:  # noqa: BLE001 — fall back to env/default if loader unavailable
    _DB_FILE = os.getenv("RUPYZ_DB_PATH", "rupyz_leads.db")
DATABASE_URL = f"sqlite:///{_DB_FILE}"


def _utcnow() -> datetime:
    """
    Deprecation-free UTC timestamp.

    Returns a *naive* UTC datetime (to match the naive ``DateTime`` columns)
    while avoiding the deprecated ``datetime.utcnow()``.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)

# ---------------------------------------------------------------------------
# SQLAlchemy setup
# ---------------------------------------------------------------------------


class Base(DeclarativeBase):
    """Abstract base for all ORM models."""
    __allow_unmapped__ = True


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Replysentiment(str, enum.Enum):
    """GPT-classified sentiment of the most recent prospect reply."""
    positive = "positive"
    neutral = "neutral"
    negative = "negative"
    out_of_office = "out_of_office"


class SequenceChannel(str, enum.Enum):
    """Outreach channel used in each sequence step."""
    email = "email"
    linkedin_connect = "linkedin_connect"
    linkedin_message = "linkedin_message"
    whatsapp = "whatsapp"
    voice = "voice"
    email_breakup = "email_breakup"


class SequenceStatus(str, enum.Enum):
    """Result of a sequence step attempt."""
    sent = "sent"
    skipped = "skipped"
    failed = "failed"


class Persona(str, enum.Enum):
    """Target buyer persona for personalised messaging."""
    founder = "founder"
    sales_head = "sales_head"
    dist_head = "dist_head"
    finance = "finance"
    digital = "digital"


# ---------------------------------------------------------------------------
# Lead model
# ---------------------------------------------------------------------------


class Lead(Base):
    """
    Represents a single prospect company in the outreach pipeline.

    Each lead progresses through up to 6 sequence steps tracked by
    ``current_step``.  When a lead is qualified (positive reply + signals),
    ``is_qualified`` is set to True and the handoff agent creates a CRM
    task and posts a Slack dossier.

    Attributes
    ----------
    lead_id : str
        UUID primary key.
    company_name : str
        Target company's name (unique).
    contact_email : str | None
        Best email address found during enrichment.
    contact_phone : str | None
        Mobile/WhatsApp number (E.164 format) if available.
    linkedin_url : str | None
        LinkedIn company or decision-maker profile URL.
    website : str | None
        Company website URL.
    category : str | None
        FMCG sub-category (e.g. "Personal Care", "Packaged Foods").
    hq_city : str | None
        Headquarters city.
    persona : Persona | None
        Target buyer persona for message personalisation.
    messages_json : str | None
        JSON blob of personalised outreach messages (all channels).
    current_step : int
        Last completed sequence step (0 = not started, 6 = complete).
    last_contacted : datetime | None
        Timestamp of the most recent outreach action.
    reply_received : bool
        True once any reply (any sentiment) has been received.
    reply_text : str | None
        Raw text of the prospect's most recent reply.
    reply_sentiment : ReplysentimentEnum | None
        GPT-classified sentiment of the reply.
    is_qualified : bool
        True when the lead meets qualification criteria for sales handoff.
    total_score : int
        Composite 0-100 ICP fit + pain + reachability + timing score.
    fit_score : int
        Product-market fit sub-score (0-25).
    pain_score : int
        Pain-signal depth sub-score (0-25).
    reachability_score : int
        Contact quality sub-score (0-25).
    timing_score : int
        Growth/timing signal sub-score (0-25).
    pain_signals_json : str | None
        JSON list of detected pain keywords.
    timing_signals_json : str | None
        JSON list of detected timing keywords.
    source_url : str | None
        SERP result URL where this company was discovered.
    notes : str | None
        Free-text notes added by sales reps post-handoff.
    created_at : datetime
        Row creation timestamp (UTC).
    updated_at : datetime
        Last update timestamp (UTC).
    """

    __tablename__ = "leads"

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------
    lead_id: str = Column(String(36), primary_key=True, comment="UUID primary key")
    company_name: str = Column(
        String(255), nullable=False, unique=True, index=True,
        comment="Target company name",
    )

    # ------------------------------------------------------------------
    # Contact info
    # ------------------------------------------------------------------
    contact_email: Optional[str] = Column(String(255), comment="Best email found")
    contact_phone: Optional[str] = Column(String(30), comment="WhatsApp/mobile (E.164)")
    linkedin_url: Optional[str] = Column(String(512), comment="LinkedIn URL")
    website: Optional[str] = Column(String(512), comment="Company website")

    # ------------------------------------------------------------------
    # Company metadata
    # ------------------------------------------------------------------
    category: Optional[str] = Column(String(100), comment="FMCG sub-category")
    hq_city: Optional[str] = Column(String(100), comment="HQ city")

    # ------------------------------------------------------------------
    # Personalisation
    # ------------------------------------------------------------------
    persona: Optional[str] = Column(
        Enum(Persona, values_callable=lambda x: [e.value for e in x]),
        comment="Target buyer persona",
    )
    messages_json: Optional[str] = Column(
        Text, comment="JSON blob of all personalised channel messages"
    )

    # ------------------------------------------------------------------
    # Sequence state
    # ------------------------------------------------------------------
    current_step: int = Column(
        Integer, default=0, nullable=False,
        comment="Last completed step (0=not started, 6=sequence complete)",
    )
    last_contacted: Optional[datetime] = Column(
        DateTime, comment="UTC timestamp of last outreach action"
    )

    # ------------------------------------------------------------------
    # Reply tracking
    # ------------------------------------------------------------------
    reply_received: bool = Column(
        Boolean, default=False, nullable=False,
        comment="True once any reply received",
    )
    reply_text: Optional[str] = Column(Text, comment="Raw reply text")
    reply_sentiment: Optional[str] = Column(
        String(20), comment="GPT-classified reply sentiment: positive|neutral|negative|out_of_office"
    )

    # ------------------------------------------------------------------
    # Qualification
    # ------------------------------------------------------------------
    is_qualified: bool = Column(
        Boolean, default=False, nullable=False,
        comment="True when handed off to sales",
    )

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------
    total_score: int = Column(Integer, default=0, comment="Composite 0-100 score")
    fit_score: int = Column(Integer, default=0, comment="Product-market fit 0-25")
    pain_score: int = Column(Integer, default=0, comment="Pain depth 0-25")
    reachability_score: int = Column(Integer, default=0, comment="Contact quality 0-25")
    timing_score: int = Column(Integer, default=0, comment="Growth/timing 0-25")

    # ------------------------------------------------------------------
    # Signals (stored as JSON arrays)
    # ------------------------------------------------------------------
    pain_signals_json: Optional[str] = Column(
        Text, comment="JSON list of detected pain keywords"
    )
    timing_signals_json: Optional[str] = Column(
        Text, comment="JSON list of detected timing keywords"
    )

    # ------------------------------------------------------------------
    # Discovery metadata
    # ------------------------------------------------------------------
    source_url: Optional[str] = Column(String(1024), comment="SERP source URL")
    notes: Optional[str] = Column(Text, comment="Sales rep free-text notes")

    # ------------------------------------------------------------------
    # Audit timestamps
    # ------------------------------------------------------------------
    created_at: datetime = Column(
        DateTime, default=_utcnow, nullable=False
    )
    updated_at: datetime = Column(
        DateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )

    # ------------------------------------------------------------------
    # Relationship
    # ------------------------------------------------------------------
    sequence_logs: list[SequenceLog] = relationship(
        "SequenceLog",
        back_populates="lead",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )

    # ------------------------------------------------------------------
    # Indexes
    # ------------------------------------------------------------------
    __table_args__ = (
        Index("ix_leads_total_score", "total_score"),
        Index("ix_leads_is_qualified", "is_qualified"),
        Index("ix_leads_current_step", "current_step"),
        Index("ix_leads_reply_sentiment", "reply_sentiment"),
    )

    def __repr__(self) -> str:
        return (
            f"<Lead id={self.lead_id!r} company={self.company_name!r} "
            f"step={self.current_step} score={self.total_score}>"
        )


# ---------------------------------------------------------------------------
# SequenceLog model
# ---------------------------------------------------------------------------


class SequenceLog(Base):
    """
    Audit log for every outreach action taken per lead.

    One row is written per step attempt — whether sent, skipped, or failed.

    Attributes
    ----------
    id : int
        Auto-incrementing primary key.
    lead_id : str
        Foreign key → leads.lead_id.
    step : int
        Sequence step number (1–6).
    channel : str
        Channel used (email, linkedin_connect, …).
    sent_at : datetime
        UTC timestamp of the attempt.
    status : str
        Result: sent | skipped | failed.
    notes : str | None
        Error message or skip reason.
    """

    __tablename__ = "sequence_log"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    lead_id: str = Column(
        String(36),
        ForeignKey("leads.lead_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step: int = Column(Integer, nullable=False, comment="Sequence step 1-6")
    channel: str = Column(String(30), nullable=False, comment="Outreach channel")
    sent_at: datetime = Column(DateTime, default=_utcnow, nullable=False)
    status: str = Column(
        String(10), nullable=False, default="sent",
        comment="sent | skipped | failed",
    )
    notes: Optional[str] = Column(Text, comment="Error message or skip reason")

    # Relationship back to Lead
    lead: Lead = relationship("Lead", back_populates="sequence_logs")

    __table_args__ = (
        Index("ix_seqlog_lead_step", "lead_id", "step"),
    )

    def __repr__(self) -> str:
        return (
            f"<SequenceLog id={self.id} lead={self.lead_id!r} "
            f"step={self.step} channel={self.channel!r} status={self.status!r}>"
        )


# ---------------------------------------------------------------------------
# Engine / Session factory
# ---------------------------------------------------------------------------


def get_engine(db_url: str | None = None):
    """
    Create and return a SQLAlchemy engine.

    Parameters
    ----------
    db_url : str | None
        Database URL.  Defaults to DATABASE_URL (SQLite file).

    Returns
    -------
    sqlalchemy.engine.Engine
    """
    url = db_url or DATABASE_URL
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False} if "sqlite" in url else {},
        echo=False,
    )
    return engine


def get_session_factory(engine=None):
    """
    Return a scoped Session factory.

    Parameters
    ----------
    engine : Engine | None
        SQLAlchemy engine.  Defaults to a new SQLite engine.

    Returns
    -------
    sessionmaker
    """
    _engine = engine or get_engine()
    return sessionmaker(bind=_engine, autoflush=True, autocommit=False)


# ---------------------------------------------------------------------------
# Migration helpers
# ---------------------------------------------------------------------------


def init_db(db_url: str | None = None) -> None:
    """
    Create all tables if they do not exist.

    Safe to run multiple times (uses CREATE IF NOT EXISTS semantics).

    Parameters
    ----------
    db_url : str | None
        Database URL.  Defaults to DATABASE_URL.
    """
    engine = get_engine(db_url)
    Base.metadata.create_all(bind=engine)
    print(f"Database initialised at: {db_url or DATABASE_URL}")


def run_migrations(db_url: str | None = None) -> None:
    """
    Apply incremental schema migrations.

    Checks for columns added in later versions and applies ALTER TABLE
    statements if missing.  This is a lightweight alternative to Alembic
    for single-file deployments.

    For production deployments with frequent schema changes, prefer
    Alembic:
        alembic init alembic
        alembic revision --autogenerate -m "add column X"
        alembic upgrade head

    Parameters
    ----------
    db_url : str | None
        Database URL.
    """
    engine = get_engine(db_url)
    # First ensure all base tables exist
    Base.metadata.create_all(bind=engine)

    # Migrations — add new columns introduced after v1.0
    migrations: list[tuple[str, str, str]] = [
        # (table, column_name, ADD COLUMN SQL snippet)
        ("leads", "fit_score",          "INTEGER DEFAULT 0"),
        ("leads", "pain_score",         "INTEGER DEFAULT 0"),
        ("leads", "reachability_score", "INTEGER DEFAULT 0"),
        ("leads", "timing_score",       "INTEGER DEFAULT 0"),
        ("leads", "pain_signals_json",  "TEXT"),
        ("leads", "timing_signals_json","TEXT"),
        ("leads", "website",            "TEXT"),
        ("leads", "category",           "VARCHAR(100)"),
        ("leads", "hq_city",            "VARCHAR(100)"),
        ("leads", "source_url",         "TEXT"),
        ("leads", "notes",              "TEXT"),
    ]

    # Snapshot existing columns per table up front (fresh inspector) so the
    # membership check does not rely on a stale cached inspector while we are
    # adding columns inside the loop.
    inspector = inspect(engine)
    tables = {table for table, _, _ in migrations}
    existing: dict[str, set[str]] = {
        table: {c["name"] for c in inspector.get_columns(table)} for table in tables
    }

    with engine.connect() as conn:
        for table, col, col_def in migrations:
            if col not in existing.get(table, set()):
                sql = f"ALTER TABLE {table} ADD COLUMN {col} {col_def}"
                conn.execute(text(sql))
                existing.setdefault(table, set()).add(col)
                print(f"Migration applied: {table}.{col} added")
        conn.commit()

    print("All migrations complete.")


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="rupyz database management")
    parser.add_argument(
        "command",
        choices=["init", "migrate", "inspect"],
        help=(
            "init     — create tables\n"
            "migrate  — apply incremental schema migrations\n"
            "inspect  — print table schema"
        ),
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help=f"Database URL (default: {DATABASE_URL})",
    )
    args = parser.parse_args()

    if args.command == "init":
        init_db(args.db_url)

    elif args.command == "migrate":
        run_migrations(args.db_url)

    elif args.command == "inspect":
        engine = get_engine(args.db_url)
        insp = inspect(engine)
        for table in insp.get_table_names():
            print(f"\n[{table}]")
            for col in insp.get_columns(table):
                print(f"  {col['name']:30s} {col['type']}")
