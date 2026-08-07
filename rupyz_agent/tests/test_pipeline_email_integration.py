#!/usr/bin/env python3
"""
Integration tests: the engagement sequence's email steps routed through the
Email Management System.

Run directly (offline, no network, no real SMTP or OpenAI needed):

    python tests/test_pipeline_email_integration.py

Verifies that run_sequence() sends first-touch and breakup emails via
EmailManager (persisting to the emails / email_events tables and stamping
sequence_log), that the legacy path is used when routing is disabled, and that
invalid/failed sends are handled without breaking the sequence.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import traceback
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# engagement_agent imports `openai` at module load; these tests never call the
# API, so provide a minimal stub if the package isn't installed.
try:  # pragma: no cover
    import openai  # noqa: F401
except Exception:  # noqa: BLE001
    _stub = types.ModuleType("openai")
    _stub.OpenAI = type("OpenAI", (), {"__init__": lambda self, *a, **k: None})
    _stub.APIError = Exception
    sys.modules["openai"] = _stub

# Point the DB at a temp file BEFORE importing engagement (its module-level
# DB_PATH is captured at import time).
os.environ["RUPYZ_DB_PATH"] = tempfile.mktemp(suffix=".db")

import agents.engagement_agent as ea  # noqa: E402
from email_system import EmailManager, EmailStore  # noqa: E402
from email_system.smtp_client import SMTPConfig, SMTPClient  # noqa: E402


# ===========================================================================
# Tiny runner
# ===========================================================================
_results: list[tuple[str, bool, str]] = []


def check(name: str):
    def deco(fn):
        try:
            fn()
            _results.append((name, True, ""))
        except AssertionError as exc:
            _results.append((name, False, f"assertion: {exc}"))
        except Exception:  # noqa: BLE001
            _results.append((name, False, traceback.format_exc().splitlines()[-1]))
        return fn
    return deco


# ===========================================================================
# Helpers
# ===========================================================================
def fresh_db() -> str:
    """New temp DB, pointed at by engagement, with the leads schema created."""
    db = tempfile.mktemp(suffix=".db")
    ea.DB_PATH = Path(db)                # engagement reads this global at call time (a Path)
    con = ea.get_db_connection()         # ensures leads + sequence_log schema
    con.close()
    return db


def insert_lead(db: str, lead_id: str, email: str, *, subject="Quick question",
                body="Hi, saw you are scaling distribution.", current_step=0,
                reply_received=0, reply_sentiment="", last_contacted=None,
                company="Brand Co") -> None:
    messages = {"email_subject": subject, "email_body": body}
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO leads (lead_id, company_name, contact_email, messages_json, "
        "current_step, last_contacted, reply_received, reply_sentiment) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (lead_id, company, email, json.dumps(messages), current_step,
         last_contacted, reply_received, reply_sentiment),
    )
    con.commit()
    con.close()


def dry_run_manager(db: str) -> EmailManager:
    cfg = SMTPConfig(host="smtp.test", port=587, user="bot@test", password="x",
                     dry_run=True)
    return EmailManager(store=EmailStore(db), smtp_client=SMTPClient(config=cfg))


def unconfigured_manager(db: str) -> EmailManager:
    # No host/user/password => SMTPClient.send() fails permanently (no network).
    cfg = SMTPConfig(host="", port=587, user="", password="")
    return EmailManager(store=EmailStore(db), smtp_client=SMTPClient(config=cfg))


def emails_rows(db: str) -> list[dict]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM emails")]
    except sqlite3.OperationalError:
        rows = []  # table never created
    con.close()
    return rows


def seqlog_rows(db: str, lead_id: str) -> list[dict]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM sequence_log WHERE lead_id=? ORDER BY id", (lead_id,))]
    con.close()
    return rows


def lead_row(db: str, lead_id: str) -> dict:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    row = dict(con.execute("SELECT * FROM leads WHERE lead_id=?", (lead_id,)).fetchone())
    con.close()
    return row


def _reset_routing_env() -> None:
    os.environ.pop("RUPYZ_ROUTE_EMAIL_THROUGH_MANAGER", None)


# ===========================================================================
# Tests
# ===========================================================================
@check("day-1 email is sent via EmailManager and persisted to the emails table")
def _():
    _reset_routing_env()
    db = fresh_db()
    insert_lead(db, "L1", "founder@brandco.in")
    ea.set_email_manager(dry_run_manager(db))
    ea.run_sequence("L1")

    rows = emails_rows(db)
    assert len(rows) == 1, f"expected 1 email row, got {len(rows)}"
    r = rows[0]
    assert r["recipient"] == "founder@brandco.in"
    assert r["status"] == "sent", r["status"]
    assert r["lead_id"] == "L1"
    assert r["campaign"] == ea.CAMPAIGN_DAY1
    assert r["sent_at"] and r["queued_at"]          # per-state timestamps stamped
    # sequence_log + lead advancement preserved
    sl = seqlog_rows(db, "L1")
    assert sl and sl[0]["step"] == 1 and sl[0]["channel"] == "email" and sl[0]["status"] == "sent"
    assert lead_row(db, "L1")["current_step"] == 1


@check("email event trail is recorded (queued -> sending -> sent)")
def _():
    _reset_routing_env()
    db = fresh_db()
    insert_lead(db, "L2", "owner@brandco.in")
    ea.set_email_manager(dry_run_manager(db))
    ea.run_sequence("L2")
    mid = emails_rows(db)[0]["message_id"]
    con = sqlite3.connect(db)
    events = [r[0] for r in con.execute(
        "SELECT event FROM email_events WHERE message_id=? ORDER BY id", (mid,))]
    con.close()
    for expected in ("queued", "sending", "sent"):
        assert expected in events, f"missing event {expected} in {events}"


@check("routing disabled -> legacy SMTP path used, nothing persisted to emails")
def _():
    db = fresh_db()
    insert_lead(db, "L3", "founder@brandco.in")
    os.environ["RUPYZ_ROUTE_EMAIL_THROUGH_MANAGER"] = "0"
    calls: list[tuple] = []
    original = ea._send_email
    ea._send_email = lambda **kw: (calls.append(kw) or True)  # record + succeed
    try:
        ea.run_sequence("L3")
    finally:
        ea._send_email = original
        _reset_routing_env()
    assert len(calls) == 1 and calls[0]["to_email"] == "founder@brandco.in"
    assert emails_rows(db) == []          # manager not used
    sl = seqlog_rows(db, "L3")
    assert sl and sl[0]["status"] == "sent"


@check("invalid recipient -> skipped, no email row, sequence still advances")
def _():
    _reset_routing_env()
    db = fresh_db()
    insert_lead(db, "L4", "not-a-valid-email")
    ea.set_email_manager(dry_run_manager(db))
    ea.run_sequence("L4")
    assert emails_rows(db) == []          # invalid never persisted
    sl = seqlog_rows(db, "L4")
    assert sl and sl[0]["status"] == "skipped", sl
    assert "invalid" in (sl[0]["notes"] or "").lower()
    assert lead_row(db, "L4")["current_step"] == 1   # advanced regardless


@check("SMTP failure -> email row marked failed, sequence_log failed")
def _():
    _reset_routing_env()
    db = fresh_db()
    insert_lead(db, "L5", "founder@brandco.in")
    ea.set_email_manager(unconfigured_manager(db))   # send fails (not configured)
    ea.run_sequence("L5")
    rows = emails_rows(db)
    assert len(rows) == 1 and rows[0]["status"] == "failed", rows
    assert rows[0]["failed_at"]
    sl = seqlog_rows(db, "L5")
    assert sl and sl[0]["status"] == "failed"


@check("breakup email (step 6) routes through EmailManager under its own campaign")
def _():
    _reset_routing_env()
    db = fresh_db()
    # current_step=5 so the next due step is 6 (email_breakup); last_contacted
    # far enough back to satisfy the 4-day gap.
    insert_lead(db, "L6", "founder@brandco.in", current_step=5,
                last_contacted="2024-01-01")
    ea.set_email_manager(dry_run_manager(db))
    ea.run_sequence("L6")
    rows = emails_rows(db)
    assert len(rows) == 1, f"expected 1 breakup email, got {len(rows)}"
    assert rows[0]["campaign"] == ea.CAMPAIGN_BREAKUP
    assert rows[0]["status"] == "sent"
    sl = seqlog_rows(db, "L6")
    assert sl and sl[-1]["step"] == 6 and sl[-1]["channel"] == "email_breakup"
    assert lead_row(db, "L6")["current_step"] == 6


@check("day-1 and breakup use distinct campaigns so dedupe does not block breakup")
def _():
    _reset_routing_env()
    db = fresh_db()
    insert_lead(db, "L7", "founder@brandco.in")
    mgr = dry_run_manager(db)
    ea.set_email_manager(mgr)
    ea.run_sequence("L7")                        # step 1 (day1)
    # jump to step 5 and set last_contacted old, then run step 6 (breakup)
    con = sqlite3.connect(db)
    con.execute("UPDATE leads SET current_step=5, last_contacted='2024-01-01' WHERE lead_id='L7'")
    con.commit(); con.close()
    ea.run_sequence("L7")                        # step 6 (breakup)
    rows = emails_rows(db)
    campaigns = sorted(r["campaign"] for r in rows)
    assert campaigns == sorted([ea.CAMPAIGN_DAY1, ea.CAMPAIGN_BREAKUP]), campaigns
    assert all(r["status"] == "sent" for r in rows)


@check("positive reply still suppresses the sequence (no email sent)")
def _():
    _reset_routing_env()
    db = fresh_db()
    insert_lead(db, "L8", "founder@brandco.in", reply_received=1, reply_sentiment="positive")
    ea.set_email_manager(dry_run_manager(db))
    ea.run_sequence("L8")
    assert emails_rows(db) == []                 # paused for handoff, nothing sent
    assert lead_row(db, "L8")["current_step"] == 0


# ===========================================================================
# Runner
# ===========================================================================
def main() -> int:
    passed = sum(1 for _, ok, _ in _results if ok)
    failed = [(n, m) for n, ok, m in _results if not ok]
    print(f"\nPipeline↔Email integration tests: {passed}/{len(_results)} passed")
    for name, ok, _ in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    if failed:
        print("\nFailures:")
        for name, msg in failed:
            print(f"  - {name}: {msg}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
