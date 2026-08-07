#!/usr/bin/env python3
"""
Offline tests for the outbound Email Management System.

Run directly (no third-party runner, no network, no real SMTP):

    python tests/test_email_system.py

A fake SMTP transport and temporary SQLite databases are used throughout, so
retry/timeout/TLS behaviour and the full queue→send→track lifecycle are
exercised deterministically.
"""

from __future__ import annotations

import os
import smtplib
import socket
import sys
import tempfile
import traceback
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Isolated DB by default so we never touch a real rupyz_leads.db.
os.environ.setdefault("RUPYZ_DB_PATH", str(Path(tempfile.mkdtemp()) / "email_tests.db"))

from email_system import (  # noqa: E402
    EmailManager, EmailStatus, SMTPClient, SMTPConfig, validation, generation,
)
from email_system.models import EmailMessage, utcnow_iso  # noqa: E402
from email_system.store import EmailStore  # noqa: E402
from email_system.queue import EmailQueue  # noqa: E402
from email_system.tracking import EmailTracker  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402


# ===========================================================================
# Test runner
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


def fresh_store() -> EmailStore:
    return EmailStore(str(Path(tempfile.mkdtemp()) / f"e_{uuid.uuid4().hex}.db"))


def future_iso(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def past_iso(minutes: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


# ===========================================================================
# Fake SMTP transport
# ===========================================================================
class _FakeServer:
    def __init__(self, outcome: str, parent: "FakeTransportFactory"):
        self.outcome = outcome
        self.parent = parent

    def ehlo(self):
        if self.outcome == "connect_disconnect":
            raise smtplib.SMTPServerDisconnected("connect failed")

    def starttls(self, context=None):
        self.parent.starttls_calls += 1

    def login(self, user, password):
        if self.outcome == "auth":
            raise smtplib.SMTPAuthenticationError(535, b"auth failed")

    def sendmail(self, from_addr, to_addrs, msg):
        o = self.outcome
        if o == "ok":
            self.parent.sent += 1
            return {}
        if o == "disconnect":
            raise smtplib.SMTPServerDisconnected("disconnected mid-send")
        if o == "timeout":
            raise socket.timeout("timed out")
        if o == "refused":
            raise smtplib.SMTPRecipientsRefused({to_addrs[0]: (550, b"No such user")})
        if o == "resp550":
            raise smtplib.SMTPResponseException(550, b"Mailbox unavailable")
        if o == "resp421":
            raise smtplib.SMTPResponseException(421, b"Service not available")
        self.parent.sent += 1
        return {}

    def quit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeTransportFactory:
    """Callable transport factory returning a scripted server per attempt."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.sent = 0
        self.starttls_calls = 0
        self.last_use_ssl = None

    def __call__(self, host, port, timeout, use_ssl):
        self.last_use_ssl = use_ssl
        idx = self.calls
        self.calls += 1
        outcome = self.outcomes[idx] if idx < len(self.outcomes) else self.outcomes[-1]
        return _FakeServer(outcome, self)


class SleepCounter:
    def __init__(self):
        self.calls = 0
        self.waits: list[float] = []

    def __call__(self, seconds):
        self.calls += 1
        self.waits.append(seconds)


def make_client(outcomes, **cfg_over) -> tuple[SMTPClient, FakeTransportFactory, SleepCounter]:
    cfg = SMTPConfig(host="smtp.test", port=587, user="me@rupyz.com",
                     password="secret", max_retries=cfg_over.pop("max_retries", 3),
                     retry_backoff=cfg_over.pop("retry_backoff", 1.0),
                     retry_multiplier=cfg_over.pop("retry_multiplier", 2.0),
                     **cfg_over)
    factory = FakeTransportFactory(outcomes)
    sleeper = SleepCounter()
    return SMTPClient(config=cfg, transport_factory=factory, sleep=sleeper), factory, sleeper


# ===========================================================================
# 1. VALIDATION
# ===========================================================================
@check("validation: valid address passes and normalizes")
def _():
    r = validation.validate_email("  Owner@BrandCo.IN ")
    assert r.valid and r.normalized == "owner@brandco.in", r.to_dict()


@check("validation: rejects malformed addresses")
def _():
    for bad in ["", "   ", "no-at-sign", "a@@b.com", "a@b", "a@.com",
                "a..b@c.com", ".a@c.com", "a@b..c.com", "a b@c.com", "a@b_c"]:
        assert not validation.validate_email(bad).valid, f"should reject {bad!r}"


@check("validation: detects disposable domains (and subdomains)")
def _():
    assert validation.validate_email("x@mailinator.com").is_disposable
    assert validation.validate_email("x@inbox.mailinator.com").is_disposable
    assert not validation.validate_email("x@brand.co.in").is_disposable


@check("validation: detects role-based addresses")
def _():
    assert validation.validate_email("sales@brand.com").is_role_based
    assert validation.validate_email("info@brand.com").is_role_based
    assert not validation.validate_email("rahul@brand.com").is_role_based


@check("validation: is_sendable honours policy flags")
def _():
    disp = validation.validate_email("x@mailinator.com")
    role = validation.validate_email("sales@brand.com")
    assert not validation.is_sendable(disp, reject_disposable=True)
    assert validation.is_sendable(disp, reject_disposable=False)
    assert validation.is_sendable(role, reject_role_based=False)
    assert not validation.is_sendable(role, reject_role_based=True)


@check("validation: batch de-duplicates and partitions")
def _():
    batch = ["a@brand.com", "A@BRAND.com", "sales@brand.com",
             "x@mailinator.com", "bad@@x", "b@brand.com"]
    out = validation.validate_batch(batch, reject_disposable=True, reject_role_based=True)
    assert "a@brand.com" in out["sendable"]
    assert "b@brand.com" in out["sendable"]
    assert "a@brand.com" in out["duplicates"]        # second A@BRAND.com
    assert "sales@brand.com" in out["skipped"]        # role
    assert "x@mailinator.com" in out["skipped"]       # disposable
    assert out["sendable"].count("a@brand.com") == 1


# ===========================================================================
# 2. GENERATION IMPROVEMENTS
# ===========================================================================
@check("generation: improve_subject strips spam words and caps length")
def _():
    s = generation.improve_subject("FREE guaranteed ACT NOW!!!!", {"company_name": "Acme"})
    assert "free" not in s.lower() and "guaranteed" not in s.lower()
    assert "!!!!" not in s
    assert len(s) <= generation.SUBJECT_MAX_LEN


@check("generation: improve_subject personalizes a generic subject")
def _():
    s = generation.improve_subject("quick question", {"company_name": "Acme Foods"})
    assert "acme foods" in s.lower()


@check("generation: personalization_score rewards tailored copy")
def _():
    company = {"company_name": "Acme Foods",
               "pain_signals_detected": ["whatsapp orders", "manual reporting"],
               "category": "snacks"}
    high = generation.personalization_score(
        "Acme Foods distribution",
        "Saw Acme Foods still runs whatsapp orders and manual reporting in snacks.",
        company)
    low = generation.personalization_score(
        "Hello", "We are a leading one-stop world-class provider of solutions.", company)
    assert high > low
    assert high >= 50 and 0 <= low <= 100


@check("generation: spam_score rises with spammy content")
def _():
    clean = generation.spam_score("Quick idea for Acme", "Hi, a short relevant note about distribution and field sales operations for your team.")
    spammy = generation.spam_score("FREE MONEY!!!", "ACT NOW! CLICK HERE for GUARANTEED CASH!!! 100% FREE $$$")
    assert spammy > clean
    assert spammy >= 50


@check("generation: optimize_cta appends when missing, preserves when present")
def _():
    body_no_cta = "Hi there. We help FMCG brands digitize distribution."
    new_body, cta, had = generation.optimize_cta(body_no_cta)
    assert not had and cta == generation.DEFAULT_CTA and cta in new_body

    body_with_cta = "Hi there. Worth a quick 15-minute call next week?"
    same_body, cta2, had2 = generation.optimize_cta(body_with_cta)
    assert had2 and same_body == body_with_cta.rstrip()


@check("generation: enhance_email returns improved content + scores")
def _():
    c = generation.enhance_email({"company_name": "Acme"}, "quick question",
                                 "Hi. We help with distribution.")
    assert c.subject and 0 <= c.personalization_score <= 100 and 0 <= c.spam_score <= 100
    assert c.cta  # a CTA is present (appended or detected)


# ===========================================================================
# 3. STORE / DATABASE
# ===========================================================================
@check("store: emails table has all required columns")
def _():
    store = fresh_store()
    with store.connect() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(emails)")}
    required = {"message_id", "thread_id", "subject", "body", "recipient", "campaign",
                "status", "retry_count", "smtp_response", "max_retries",
                "queued_at", "sent_at", "delivered_at", "failed_at", "bounced_at", "replied_at"}
    assert required <= cols, required - cols


@check("store: insert persists a queued email and initial event")
def _():
    store = fresh_store()
    msg = EmailMessage(recipient="a@brand.com", subject="s", body="b", campaign="c1")
    mid = store.insert(msg)
    row = store.get(mid)
    assert row["status"] == "queued" and row["recipient"] == "a@brand.com"
    assert row["queued_at"] and row["created_at"]
    evts = store.events(mid)
    assert evts and evts[0]["event"] == "queued"


@check("store: exists_for_campaign ignores failed (allows retry) but blocks active")
def _():
    store = fresh_store()
    m1 = EmailMessage(recipient="dup@brand.com", subject="s", body="b", campaign="camp")
    store.insert(m1)
    assert store.exists_for_campaign("dup@brand.com", "camp") is True
    store.update_status(m1.message_id, EmailStatus.FAILED.value)
    assert store.exists_for_campaign("dup@brand.com", "camp") is False  # failed doesn't block
    assert store.exists_for_campaign("dup@brand.com", "other") is False


@check("store: counts_by_status aggregates")
def _():
    store = fresh_store()
    for i in range(3):
        store.insert(EmailMessage(recipient=f"a{i}@b.com", subject="s", body="b", campaign="k"))
    counts = store.counts_by_status("k")
    assert counts.get("queued") == 3


# ===========================================================================
# 4. QUEUE
# ===========================================================================
@check("queue: enqueue sets queued and increments pending")
def _():
    q = EmailQueue(fresh_store())
    q.enqueue(EmailMessage(recipient="a@b.com", subject="s", body="b"))
    assert q.pending_count() == 1
    assert q.due_count() == 1


@check("queue: scheduled email is not due until its time")
def _():
    q = EmailQueue(fresh_store())
    mid = q.schedule(EmailMessage(recipient="a@b.com", subject="s", body="b"),
                     future_iso(60))
    assert q.store.get(mid)["status"] == "scheduled"
    assert q.due_count() == 0
    # a past schedule is due
    q.schedule(EmailMessage(recipient="c@b.com", subject="s", body="b"), past_iso(5))
    assert q.due_count() == 1


@check("queue: claim_batch leases due rows as 'sending' and respects limit")
def _():
    q = EmailQueue(fresh_store())
    for i in range(5):
        q.enqueue(EmailMessage(recipient=f"a{i}@b.com", subject="s", body="b"))
    claimed = q.claim_batch(3)
    assert len(claimed) == 3
    assert all(r["status"] == "sending" for r in claimed)
    # claimed rows are no longer due; 2 remain
    assert q.due_count() == 2
    # a second worker claims the rest
    assert len(q.claim_batch(10)) == 2


# ===========================================================================
# 5. SMTP
# ===========================================================================
@check("smtp: successful send returns ok in one attempt")
def _():
    client, factory, sleeper = make_client(["ok"])
    res = client.send("to@brand.com", "Subj", "Body", message_id="<m1@x>")
    assert res.ok and res.attempts == 1 and sleeper.calls == 0
    assert factory.sent == 1


@check("smtp: STARTTLS path calls starttls; SSL path does not")
def _():
    client, factory, _ = make_client(["ok"], use_ssl=False, use_tls=True)
    client.send("to@brand.com", "s", "b")
    assert factory.starttls_calls == 1 and factory.last_use_ssl is False

    client2, factory2, _ = make_client(["ok"], use_ssl=True, use_tls=False)
    client2.send("to@brand.com", "s", "b")
    assert factory2.starttls_calls == 0 and factory2.last_use_ssl is True


@check("smtp: permanent failure (550/refused) does not retry")
def _():
    client, factory, sleeper = make_client(["refused"], max_retries=3)
    res = client.send("to@brand.com", "s", "b")
    assert not res.ok and res.permanent and res.attempts == 1
    assert sleeper.calls == 0

    client2, _, _ = make_client(["resp550"], max_retries=3)
    res2 = client2.send("to@brand.com", "s", "b")
    assert not res2.ok and res2.permanent and res2.code == 550


@check("smtp: dry_run returns ok without touching transport")
def _():
    factory = FakeTransportFactory(["ok"])
    cfg = SMTPConfig(host="h", port=587, user="u@x", password="p", dry_run=True)
    client = SMTPClient(config=cfg, transport_factory=factory, sleep=lambda s: None)
    res = client.send("to@brand.com", "s", "b")
    assert res.ok and res.response == "dry-run" and factory.calls == 0


@check("smtp: missing configuration fails permanently without sending")
def _():
    cfg = SMTPConfig(host="", port=587, user="", password="")
    client = SMTPClient(config=cfg, transport_factory=FakeTransportFactory(["ok"]),
                        sleep=lambda s: None)
    res = client.send("to@brand.com", "s", "b")
    assert not res.ok and res.permanent and "not configured" in res.response


# ===========================================================================
# 6. RETRY
# ===========================================================================
@check("retry: transient failure then success retries and succeeds")
def _():
    client, factory, sleeper = make_client(["disconnect", "ok"], max_retries=3)
    res = client.send("to@brand.com", "s", "b")
    assert res.ok and res.attempts == 2 and sleeper.calls == 1


@check("retry: exhausts max_retries on persistent transient failure")
def _():
    client, factory, sleeper = make_client(["timeout"], max_retries=2)
    res = client.send("to@brand.com", "s", "b")
    # total attempts = 1 + max_retries; sleeps between = max_retries
    assert not res.ok and res.attempts == 3 and sleeper.calls == 2
    assert not res.permanent


@check("retry: backoff grows exponentially")
def _():
    client, factory, sleeper = make_client(
        ["disconnect", "disconnect", "disconnect", "ok"],
        max_retries=3, retry_backoff=2.0, retry_multiplier=2.0)
    res = client.send("to@brand.com", "s", "b")
    assert res.ok and sleeper.waits == [2.0, 4.0, 8.0], sleeper.waits


@check("retry: 4xx response is transient and retried")
def _():
    client, factory, sleeper = make_client(["resp421", "ok"], max_retries=3)
    res = client.send("to@brand.com", "s", "b")
    assert res.ok and res.attempts == 2 and sleeper.calls == 1


# ===========================================================================
# 7. TRACKING
# ===========================================================================
@check("tracking: explicit transitions stamp timestamps and log events")
def _():
    store = fresh_store()
    mid = store.insert(EmailMessage(recipient="a@b.com", subject="s", body="b"))
    tr = EmailTracker(store)
    tr.mark_sent(mid, smtp_response="250 OK")
    tr.mark_delivered(mid)
    row = store.get(mid)
    assert row["status"] == "delivered"
    assert row["sent_at"] and row["delivered_at"]
    events = [e["event"] for e in tr.history(mid)]
    assert events[:1] == ["queued"] and "sent" in events and "delivered" in events


@check("tracking: bounced and replied states are supported")
def _():
    store = fresh_store()
    mid1 = store.insert(EmailMessage(recipient="a@b.com", subject="s", body="b"))
    mid2 = store.insert(EmailMessage(recipient="c@b.com", subject="s", body="b"))
    tr = EmailTracker(store)
    tr.mark_bounced(mid1, detail="hard bounce")
    tr.mark_replied(mid2, detail="prospect replied")
    assert store.get(mid1)["status"] == "bounced" and store.get(mid1)["bounced_at"]
    assert store.get(mid2)["status"] == "replied" and store.get(mid2)["replied_at"]


@check("tracking: record_smtp_result(ok) marks sent")
def _():
    from email_system.models import SMTPResult
    store = fresh_store()
    mid = store.insert(EmailMessage(recipient="a@b.com", subject="s", body="b"))
    tr = EmailTracker(store)
    status = tr.record_smtp_result(mid, SMTPResult(ok=True, code=250, response="250 OK", attempts=1))
    assert status == "sent" and store.get(mid)["status"] == "sent"


@check("tracking: record_smtp_result(permanent) marks failed")
def _():
    from email_system.models import SMTPResult
    store = fresh_store()
    mid = store.insert(EmailMessage(recipient="a@b.com", subject="s", body="b"))
    tr = EmailTracker(store)
    status = tr.record_smtp_result(
        mid, SMTPResult(ok=False, code=550, response="550", permanent=True, attempts=1))
    assert status == "failed" and store.get(mid)["failed_at"]


@check("tracking: transient result requeues until retries exhausted")
def _():
    from email_system.models import SMTPResult
    store = fresh_store()
    mid = store.insert(EmailMessage(recipient="a@b.com", subject="s", body="b", max_retries=2))
    tr = EmailTracker(store)
    transient = SMTPResult(ok=False, response="disconnected", permanent=False, attempts=1)
    assert tr.record_smtp_result(mid, transient) == "queued"   # retry_count 1
    assert tr.record_smtp_result(mid, transient) == "queued"   # retry_count 2
    assert tr.record_smtp_result(mid, transient) == "failed"   # retry_count 3 > cap 2
    assert store.get(mid)["retry_count"] == 3
    events = [e["event"] for e in tr.history(mid)]
    assert events.count("retry") == 3 and "failed" in events


# ===========================================================================
# 8. MANAGER INTEGRATION (end-to-end, offline)
# ===========================================================================
@check("manager: queue_email skips invalid recipient")
def _():
    mgr = EmailManager(store=fresh_store(),
                       smtp_client=make_client(["ok"])[0])
    r = mgr.queue_email("not-an-email", "s", "b", campaign="c")
    assert not r["queued"] and r["status"] == "invalid"


@check("manager: queue_email dedupes within a campaign")
def _():
    store = fresh_store()
    mgr = EmailManager(store=store, smtp_client=make_client(["ok"])[0])
    r1 = mgr.queue_email("owner@brand.com", "s", "b", campaign="c")
    r2 = mgr.queue_email("owner@brand.com", "s2", "b2", campaign="c")
    assert r1["queued"] and not r2["queued"] and r2["status"] == "duplicate"


@check("manager: queue_email attaches personalization + spam scores")
def _():
    store = fresh_store()
    mgr = EmailManager(store=store, smtp_client=make_client(["ok"])[0])
    company = {"company_name": "Acme Foods",
               "pain_signals_detected": ["whatsapp orders"], "category": "snacks"}
    r = mgr.queue_email("owner@acme.com", "quick question",
                        "Acme Foods runs whatsapp orders in snacks.",
                        campaign="c", company=company)
    row = store.get(r["message_id"])
    assert row["personalization_score"] is not None and row["spam_score"] is not None


@check("manager: process_queue sends due emails and tracks them")
def _():
    store = fresh_store()
    client, factory, _ = make_client(["ok"])
    mgr = EmailManager(store=store, smtp_client=client)
    for i in range(3):
        mgr.queue_email(f"user{i}@brand.com", "Subj", "Body", campaign="c")
    summary = mgr.process_queue()
    assert summary["claimed"] == 3 and summary["sent"] == 3 and summary["failed"] == 0
    assert factory.sent == 3
    assert mgr.stats("c").get("sent") == 3


@check("manager: process_queue requeues transient then sends on next pass")
def _():
    store = fresh_store()
    # Isolate the QUEUE-level (cross-tick) requeue tier from the SMTP in-call
    # retry tier: client max_retries=0 means one attempt per process_queue pass,
    # so a transient failure surfaces to the manager and is requeued for the
    # next pass. (The in-call retry+backoff tier is covered by the SMTP tests.)
    client, factory, _ = make_client(["disconnect", "ok"], max_retries=0)
    mgr = EmailManager(store=store, smtp_client=client)
    r = mgr.queue_email("user@brand.com", "s", "b", campaign="c")
    s1 = mgr.process_queue()
    assert s1["requeued"] == 1 and s1["sent"] == 0, s1
    assert mgr.status(r["message_id"]) == "queued"
    s2 = mgr.process_queue()
    assert s2["sent"] == 1, s2
    assert mgr.status(r["message_id"]) == "sent"


@check("manager: process_queue marks permanent failures failed")
def _():
    store = fresh_store()
    client, _, _ = make_client(["refused"])
    mgr = EmailManager(store=store, smtp_client=client)
    r = mgr.queue_email("user@brand.com", "s", "b", campaign="c")
    summary = mgr.process_queue()
    assert summary["failed"] == 1
    assert mgr.status(r["message_id"]) == "failed"


@check("manager: queue_for_lead bridges lead + messages dict")
def _():
    store = fresh_store()
    mgr = EmailManager(store=store, smtp_client=make_client(["ok"])[0])
    lead = {"lead_id": "L1", "contact_email": "founder@brand.co.in",
            "company_name": "Brand Co", "pain_signals_detected": ["manual reporting"]}
    messages = {"email_subject": "quick question",
                "email_body": "Brand Co still on manual reporting?"}
    r = mgr.queue_for_lead(lead, messages, campaign="seq1")
    assert r["queued"]
    row = store.get(r["message_id"])
    assert row["lead_id"] == "L1" and row["recipient"] == "founder@brand.co.in"


@check("manager: scheduled email is not sent before its time")
def _():
    store = fresh_store()
    client, factory, _ = make_client(["ok"])
    mgr = EmailManager(store=store, smtp_client=client)
    r = mgr.queue_email("user@brand.com", "s", "b", campaign="c",
                        scheduled_at=future_iso(60))
    assert r["status"] == "scheduled"
    summary = mgr.process_queue()
    assert summary["claimed"] == 0 and factory.sent == 0
    assert mgr.status(r["message_id"]) == "scheduled"


# ===========================================================================
# 8. INLINE SEND (send_now / send_lead_email) — pipeline integration surface
# ===========================================================================
@check("manager: send_now sends a specific queued message and marks it sent")
def _():
    store = fresh_store()
    client, factory, _ = make_client(["ok"])
    mgr = EmailManager(store=store, smtp_client=client)
    r = mgr.queue_email("user@brand.com", "s", "b", campaign="c")
    out = mgr.send_now(r["message_id"])
    assert out["sent"] is True and out["status"] == "sent", out
    assert mgr.status(r["message_id"]) == "sent"
    assert factory.sent == 1


@check("manager: send_now marks a permanent failure failed without requeue")
def _():
    store = fresh_store()
    client, _, _ = make_client(["refused"])
    mgr = EmailManager(store=store, smtp_client=client)
    r = mgr.queue_email("user@brand.com", "s", "b", campaign="c")
    out = mgr.send_now(r["message_id"])
    assert out["sent"] is False and out["status"] == "failed", out
    assert mgr.status(r["message_id"]) == "failed"


@check("manager: send_lead_email queues + sends and returns scores")
def _():
    store = fresh_store()
    client, factory, _ = make_client(["ok"])
    mgr = EmailManager(store=store, smtp_client=client)
    lead = {"lead_id": "L9", "contact_email": "founder@brand.com",
            "company_name": "Brand Co"}
    out = mgr.send_lead_email(lead, "Quick question", "Body about distribution",
                              campaign="seq:day1")
    assert out["sent"] is True and out["status"] == "sent", out
    assert out["personalization_score"] is not None  # enhanced by default
    row = store.get(out["message_id"])
    assert row["lead_id"] == "L9" and row["status"] == "sent"


@check("manager: send_lead_email skips invalid recipient (not sent, not queued)")
def _():
    store = fresh_store()
    client, factory, _ = make_client(["ok"])
    mgr = EmailManager(store=store, smtp_client=client)
    out = mgr.send_lead_email({"lead_id": "L1", "contact_email": "not-an-email"},
                              "s", "b", campaign="seq:day1")
    assert out["sent"] is False and out["status"] == "invalid", out
    assert factory.sent == 0
    assert store.counts_by_status().get("invalid", 0) == 0  # nothing persisted


@check("manager: send_lead_email dedupes a repeat in the same campaign")
def _():
    store = fresh_store()
    client, factory, _ = make_client(["ok", "ok"])
    mgr = EmailManager(store=store, smtp_client=client)
    lead = {"lead_id": "L2", "contact_email": "founder@brand.com"}
    first = mgr.send_lead_email(lead, "s", "b", campaign="seq:day1")
    second = mgr.send_lead_email(lead, "s", "b", campaign="seq:day1")
    assert first["sent"] is True
    assert second["sent"] is False and second["status"] == "duplicate", second
    assert factory.sent == 1  # only the first actually went out


# ===========================================================================
# Runner
# ===========================================================================
def main() -> int:
    passed = sum(1 for _, ok, _ in _results if ok)
    failed = [(n, m) for n, ok, m in _results if not ok]
    print(f"\nEmail-system tests: {passed}/{len(_results)} passed")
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
