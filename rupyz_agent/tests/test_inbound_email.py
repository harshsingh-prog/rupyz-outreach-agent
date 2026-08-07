#!/usr/bin/env python3
"""
Comprehensive offline tests for the inbound Email Management System
(Modules 1–6: IMAP client, mail poller, thread matching, parser, persistence,
EmailManager integration).

Run directly (no network, no real IMAP/SMTP, no API keys):

    python tests/test_inbound_email.py

Exit code 0 = all passed, 1 = at least one failure.
"""

from __future__ import annotations

import imaplib
import json
import sqlite3
import sys
import tempfile
import traceback
import uuid
from email.message import EmailMessage as MimeMessage
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from email_system import (  # noqa: E402
    EmailManager,
    EmailStore,
    InboundProcessor,
    InboundStore,
    MailPoller,
    ThreadMatcher,
    clean_reply_text,
    parse_email,
)
from email_system.imap_client import IMAPClient, IMAPConfig  # noqa: E402
from email_system.models import EmailMessage  # noqa: E402
from email_system.smtp_client import SMTPClient, SMTPConfig  # noqa: E402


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
# Helpers — raw message builder
# ===========================================================================
def make_raw(*, subject: str = "Re: Quick question",
             sender: str = "Cust Omer <cust@brand.in>",
             to: str = "rupyz Bot <bot@rupyz.local>",
             text: str = "Sounds interesting.",
             html: str | None = None,
             message_id: str | None = None,
             omit_message_id: bool = False,
             in_reply_to: str | None = None,
             references: list[str] | None = None,
             date: str = "Mon, 06 Jul 2026 10:00:00 +0530",
             attachments: tuple = ()) -> bytes:
    m = MimeMessage()
    m["From"] = sender
    m["To"] = to
    m["Subject"] = subject
    if date:
        m["Date"] = date
    if not omit_message_id:
        m["Message-ID"] = message_id or f"<{uuid.uuid4().hex}@brand.in>"
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
    if references:
        m["References"] = " ".join(references)
    m.set_content(text)
    if html is not None:
        m.add_alternative(html, subtype="html")
    for filename, ctype, data in attachments:
        maintype, subtype = ctype.split("/", 1)
        m.add_attachment(data, maintype=maintype, subtype=subtype,
                         filename=filename)
    return m.as_bytes()


def make_html_only_raw(html: str, **kw) -> bytes:
    m = MimeMessage()
    m["From"] = kw.get("sender", "Cust <cust@brand.in>")
    m["To"] = kw.get("to", "bot@rupyz.local")
    m["Subject"] = kw.get("subject", "Re: Quick question")
    m["Date"] = kw.get("date", "Mon, 06 Jul 2026 10:00:00 +0530")
    m["Message-ID"] = kw.get("message_id", f"<{uuid.uuid4().hex}@brand.in>")
    m.set_content(html, subtype="html")
    return m.as_bytes()


def tmp_db() -> str:
    return tempfile.mktemp(suffix=".db")


def outbound_row(store: EmailStore, *, recipient="cust@brand.in",
                 subject="Quick question about distribution",
                 campaign="sequence:day1", lead_id="L1",
                 thread_id="thread-L1") -> str:
    """Insert one outbound email row directly; returns its message_id."""
    msg = EmailMessage(recipient=recipient, subject=subject, body="Hi there",
                       campaign=campaign, lead_id=lead_id, thread_id=thread_id)
    store.insert(msg, status="sent")
    return msg.message_id


def dry_manager(db: str) -> EmailManager:
    cfg = SMTPConfig(host="smtp.test", port=587, user="bot@test", password="x",
                     dry_run=True)
    return EmailManager(store=EmailStore(db), smtp_client=SMTPClient(config=cfg))


# ===========================================================================
# Helpers — fake IMAP server
# ===========================================================================
class FakeMessage:
    def __init__(self, uid: str, raw: bytes):
        self.uid = str(uid)
        self.raw = raw
        self.seen = False


class FakeIMAPState:
    """Shared mailbox state for one fake account (survives reconnects)."""

    def __init__(self, mailboxes: dict[str, list[bytes]],
                 fail_logins: int = 0, abort_first_fetch: bool = False):
        self.mailboxes = {
            mb: [FakeMessage(str(i + 1), raw) for i, raw in enumerate(raws)]
            for mb, raws in mailboxes.items()
        }
        self.fail_logins = fail_logins
        self.abort_first_fetch = abort_first_fetch
        self.logins = 0
        self.marked_seen: list[str] = []


class FakeIMAPConn:
    """Just enough of imaplib's surface for IMAPClient (UID-based ops)."""

    def __init__(self, state: FakeIMAPState):
        self.state = state
        self.selected: str | None = None

    def login(self, user, password):
        self.state.logins += 1
        if self.state.fail_logins > 0:
            self.state.fail_logins -= 1
            raise imaplib.IMAP4.error("authentication failed")
        return ("OK", [b"Logged in"])

    def select(self, mailbox):
        if mailbox not in self.state.mailboxes:
            return ("NO", [b"no such mailbox"])
        self.selected = mailbox
        return ("OK", [str(len(self.state.mailboxes[mailbox])).encode()])

    def uid(self, cmd, *args):
        cmd = str(cmd).lower()
        msgs = self.state.mailboxes[self.selected]
        if cmd == "search":
            unseen = " ".join(m.uid for m in msgs if not m.seen).encode()
            return ("OK", [unseen])
        if cmd == "fetch":
            uid = str(args[0])
            if self.state.abort_first_fetch:
                self.state.abort_first_fetch = False
                raise imaplib.IMAP4.abort("connection dropped")
            for m in msgs:
                if m.uid == uid:
                    header = f"{uid} (RFC822 {{{len(m.raw)}}}".encode()
                    return ("OK", [(header, m.raw), b")"])
            return ("NO", [b"not found"])
        if cmd == "store":
            uid = str(args[0])
            for m in msgs:
                if m.uid == uid:
                    m.seen = True
                    self.state.marked_seen.append(uid)
            return ("OK", [b""])
        return ("NO", [b"unsupported"])

    def logout(self):
        return ("BYE", [b""])


def factory_for(states: dict[str, FakeIMAPState]):
    """client_factory that binds each account name to its fake state."""
    def _make(cfg: IMAPConfig) -> IMAPClient:
        state = states[cfg.name]
        return IMAPClient(cfg, transport_factory=lambda h, p, t, s: FakeIMAPConn(state))
    return _make


def acct(name: str = "acct1", mailboxes=("INBOX",)) -> IMAPConfig:
    return IMAPConfig(host="imap.fake", port=993, user="bot@rupyz.local",
                      password="secret", name=name, mailboxes=tuple(mailboxes))


class Sleeper:
    def __init__(self):
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(float(seconds))


BASE_SETTINGS = {"mark_seen": True, "max_messages_per_poll": 50,
                 "connect_retries": 2, "retry_backoff_seconds": 3,
                 "poll_interval_seconds": 120}


def make_poller(states, accounts, db, settings=None, sleeper=None) -> tuple[MailPoller, InboundProcessor]:
    proc = InboundProcessor(inbound_store=InboundStore(db),
                            outbound_store=EmailStore(db))
    merged = dict(BASE_SETTINGS)
    if settings:
        merged.update(settings)
    poller = MailPoller(accounts=accounts, processor=proc, settings=merged,
                        client_factory=factory_for(states),
                        sleep=sleeper or Sleeper())
    return poller, proc


# ===========================================================================
# 1. PARSER (Module 4)
# ===========================================================================
@check("parser: extracts headers, addresses and ISO date")
def _():
    raw = make_raw(message_id="<abc123@brand.in>")
    p = parse_email(raw)
    assert p.message_id == "<abc123@brand.in>"
    assert p.sender == "cust@brand.in" and p.sender_name == "Cust Omer"
    assert p.recipients == ["bot@rupyz.local"]
    assert p.subject == "Re: Quick question"
    assert p.date_iso.startswith("2026-07-06T10:00:00"), p.date_iso
    assert "+05:30" in p.date_iso
    assert p.raw_size == len(raw)


@check("parser: extracts plain and html bodies from multipart")
def _():
    raw = make_raw(text="plain part here",
                   html="<p>html <b>part</b> here</p>")
    p = parse_email(raw)
    assert "plain part here" in p.text_body
    assert "<b>part</b>" in p.html_body
    assert "plain part here" in p.cleaned_text


@check("parser: extracts attachment metadata without polluting the body")
def _():
    pdf = b"%PDF-1.4 fake-bytes-here"
    raw = make_raw(text="see attached",
                   attachments=(("report.pdf", "application/pdf", pdf),))
    p = parse_email(raw)
    assert len(p.attachments) == 1, p.attachments
    a = p.attachments[0]
    assert a["filename"] == "report.pdf"
    assert a["content_type"] == "application/pdf"
    assert a["size"] == len(pdf)
    assert "PDF" not in p.text_body


@check("parser: strips quoted history (On ... wrote: and > lines)")
def _():
    text = ("Thanks, works for us.\n\n"
            "On Mon, Jul 6, 2026 at 9:00 AM rupyz Team <bot@rupyz.local> wrote:\n"
            "> original message line 1\n> original line 2\n")
    p = parse_email(make_raw(text=text))
    assert p.cleaned_text == "Thanks, works for us.", repr(p.cleaned_text)
    assert "original" in p.text_body            # full body still persisted


@check("parser: strips Outlook-style original-message block")
def _():
    text = ("Yes, let's talk Thursday.\n\n"
            "-----Original Message-----\n"
            "From: rupyz Team\nSent: Monday, July 6\nTo: cust@brand.in\n"
            "Subject: Quick question\nold content\n")
    assert clean_reply_text(text) == "Yes, let's talk Thursday."
    text2 = ("Sure.\n\nFrom: rupyz Team <bot@rupyz.local>\n"
             "Sent: Monday, July 6, 2026\nTo: cust@brand.in\nbody...\n")
    assert clean_reply_text(text2) == "Sure."


@check("parser: strips signatures (-- delimiter, mobile, sign-off block)")
def _():
    assert clean_reply_text("Interested in a demo.\n\n-- \nRavi Kumar\nHead of Sales") \
        == "Interested in a demo."
    assert clean_reply_text("Call me tomorrow.\n\nSent from my iPhone") \
        == "Call me tomorrow."
    assert clean_reply_text("Let's do Thursday.\n\nRegards,\nRavi Kumar") \
        == "Let's do Thursday."


@check("parser: synthesizes a deterministic Message-ID when missing")
def _():
    raw = make_raw(omit_message_id=True)
    p1, p2 = parse_email(raw), parse_email(raw)
    assert p1.message_id and p1.message_id == p2.message_id
    assert p1.message_id.endswith("@synthesized.rupyz.local>")


@check("parser: html-only message yields cleaned text via html fallback")
def _():
    p = parse_email(make_html_only_raw("<p>Hi team,</p><p>Please send pricing.</p>"))
    assert p.text_body == ""
    assert p.html_body
    assert "Please send pricing." in p.cleaned_text
    assert "<p>" not in p.cleaned_text


# ===========================================================================
# 2. THREAD MATCHING (Module 3)
# ===========================================================================
@check("matcher: In-Reply-To matches outbound message id (thread/lead/campaign)")
def _():
    db = tmp_db()
    out, inb = EmailStore(db), InboundStore(db)
    mid = outbound_row(out)
    m = ThreadMatcher(out, inb).match(parse_email(make_raw(in_reply_to=mid)))
    assert m.method == "in_reply_to"
    assert m.thread_id == "thread-L1"
    assert m.outbound_message_id == mid
    assert m.lead_id == "L1" and m.campaign == "sequence:day1"


@check("matcher: References matches when In-Reply-To is unknown")
def _():
    db = tmp_db()
    out, inb = EmailStore(db), InboundStore(db)
    mid = outbound_row(out)
    raw = make_raw(in_reply_to="<unknown@elsewhere>",
                   references=["<older@elsewhere>", mid])
    m = ThreadMatcher(out, inb).match(parse_email(raw))
    assert m.method == "references", m.method
    assert m.thread_id == "thread-L1" and m.outbound_message_id == mid


@check("matcher: reply-to-a-reply matches via inbound reference")
def _():
    db = tmp_db()
    out, inb = EmailStore(db), InboundStore(db)
    mid = outbound_row(out)
    proc = InboundProcessor(inbound_store=inb, outbound_store=out)
    first = proc.process_raw(make_raw(in_reply_to=mid, text="First reply"))
    raw2 = make_raw(in_reply_to=first["message_id"], text="Replying to my own mail")
    m = ThreadMatcher(out, inb).match(parse_email(raw2))
    assert m.method == "inbound_reference", m.method
    assert m.thread_id == "thread-L1"
    assert m.outbound_message_id == mid
    assert m.lead_id == "L1"


@check("matcher: subject+sender fallback matches recent outbound")
def _():
    db = tmp_db()
    out, inb = EmailStore(db), InboundStore(db)
    mid = outbound_row(out)          # subject "Quick question about distribution"
    raw = make_raw(subject="RE: Quick question about distribution")  # no headers
    m = ThreadMatcher(out, inb).match(parse_email(raw))
    assert m.method == "subject_sender", m.method
    assert m.outbound_message_id == mid and m.thread_id == "thread-L1"


@check("matcher: email address alone (different subject) does NOT match")
def _():
    db = tmp_db()
    out, inb = EmailStore(db), InboundStore(db)
    outbound_row(out)
    raw = make_raw(subject="Invoice #4521 attached")   # same sender, new topic
    m = ThreadMatcher(out, inb).match(parse_email(raw))
    assert m.method == "new", m.method
    assert m.outbound_message_id is None


@check("matcher: no linkage at all starts a new conversation")
def _():
    db = tmp_db()
    m = ThreadMatcher(EmailStore(db), InboundStore(db)).match(
        parse_email(make_raw(sender="Stranger <hello@newco.in>",
                             subject="Partnership idea")))
    assert m.method == "new"
    assert m.thread_id.startswith("conv-")
    assert m.lead_id is None and m.campaign is None


# ===========================================================================
# 3. PERSISTENCE (Module 5)
# ===========================================================================
@check("store: creates conversations and inbound_emails with required columns")
def _():
    db = tmp_db()
    InboundStore(db).init_db()
    con = sqlite3.connect(db)
    inbound_cols = [r[1] for r in con.execute("PRAGMA table_info(inbound_emails)")]
    conv_cols = [r[1] for r in con.execute("PRAGMA table_info(conversations)")]
    con.close()
    for col in ("message_id", "thread_id", "conversation_id", "in_reply_to",
                "references_json", "matched_outbound_message_id", "sender",
                "recipients_json", "subject", "sent_at", "received_at",
                "text_body", "html_body", "cleaned_text", "attachments_json",
                "raw_email"):
        assert col in inbound_cols, f"inbound_emails missing {col}"
    for col in ("thread_id", "lead_id", "campaign", "counterparty_email",
                "last_outbound_message_id", "message_count", "last_message_at"):
        assert col in conv_cols, f"conversations missing {col}"


@check("store: insert_reply persists parsed fields and raw bytes round-trip")
def _():
    db = tmp_db()
    inb = InboundStore(db)
    raw = make_raw(text="Persist me", message_id="<persist@brand.in>",
                   attachments=(("a.txt", "text/plain", b"xyz"),))
    parsed = parse_email(raw)
    cid = inb.get_or_create_conversation("thread-X", counterparty_email=parsed.sender)
    inb.insert_reply(parsed, raw=raw, thread_id="thread-X", conversation_id=cid,
                     matched_outbound_message_id=None, match_method="new",
                     account="acct1", mailbox="INBOX")
    row = inb.get_reply("<persist@brand.in>")
    assert row is not None
    assert row["thread_id"] == "thread-X" and row["conversation_id"] == cid
    assert bytes(row["raw_email"]) == raw               # raw round-trip
    assert "Persist me" in row["text_body"]
    assert row["received_at"] and row["sent_at"].startswith("2026-07-06")
    assert json.loads(row["attachments_json"])[0]["filename"] == "a.txt"
    assert row["account"] == "acct1" and row["mailbox"] == "INBOX"


@check("store: exists() detects duplicates by Message-ID")
def _():
    db = tmp_db()
    inb = InboundStore(db)
    raw = make_raw(message_id="<dup@brand.in>")
    parsed = parse_email(raw)
    assert inb.exists("<dup@brand.in>") is False
    cid = inb.get_or_create_conversation("t1")
    inb.insert_reply(parsed, raw=raw, thread_id="t1", conversation_id=cid,
                     matched_outbound_message_id=None, match_method="new")
    assert inb.exists("<dup@brand.in>") is True


@check("store: conversation created once, touched per reply, history ordered")
def _():
    db = tmp_db()
    inb = InboundStore(db)
    cid1 = inb.get_or_create_conversation("t9", counterparty_email="cust@brand.in",
                                          subject="Quick question")
    cid2 = inb.get_or_create_conversation("t9")
    assert cid1 == cid2
    for i, mid in enumerate(["<r1@b.in>", "<r2@b.in>"]):
        raw = make_raw(message_id=mid, text=f"reply {i+1}")
        inb.insert_reply(parse_email(raw), raw=raw, thread_id="t9",
                         conversation_id=cid1, matched_outbound_message_id=None,
                         match_method="new")
        inb.touch_conversation(cid1, f"2026-07-0{6+i}T10:00:00+00:00")
    conv = inb.conversation("t9")
    assert conv["message_count"] == 2
    assert conv["last_message_at"].startswith("2026-07-07")
    replies = inb.replies_for_thread("t9")
    assert [r["message_id"] for r in replies] == ["<r1@b.in>", "<r2@b.in>"]


@check("store: backward compatible — adds only two new tables, emails untouched")
def _():
    db = tmp_db()
    EmailStore(db).init_db()
    con = sqlite3.connect(db)
    before_tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    before_cols = [r[1] for r in con.execute("PRAGMA table_info(emails)")]
    con.close()
    InboundStore(db).init_db()
    con = sqlite3.connect(db)
    after_tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    after_cols = [r[1] for r in con.execute("PRAGMA table_info(emails)")]
    con.close()
    assert after_tables - before_tables == {"conversations", "inbound_emails"}
    assert before_cols == after_cols
    assert "leads" not in after_tables          # inbound never creates/touches leads


# ===========================================================================
# 4. PROCESSOR + EmailManager integration (Module 6)
# ===========================================================================
@check("processor: end-to-end reply matches outbound and marks it replied")
def _():
    db = tmp_db()
    mgr = dry_manager(db)
    q = mgr.queue_email("cust@brand.in", "Quick question", "Hi", campaign="seq:day1",
                        lead_id="L7", thread_id="thread-L7", enhance=False)
    mid = q["message_id"]
    assert mgr.send_now(mid)["sent"] is True
    proc = InboundProcessor(inbound_store=InboundStore(db), manager=mgr)
    res = proc.process_raw(make_raw(in_reply_to=mid, text="Yes, interested!"),
                           account="acct1", mailbox="INBOX")
    assert res["stored"] and res["match_method"] == "in_reply_to"
    assert res["thread_id"] == "thread-L7"
    assert res["matched_outbound_message_id"] == mid
    row = mgr.store.get(mid)
    assert row["status"] == "replied" and row["replied_at"], row["status"]
    assert "replied" in [e["event"] for e in mgr.store.events(mid)]
    conv = proc.inbound.conversation("thread-L7")
    assert conv["message_count"] == 1
    assert conv["last_outbound_message_id"] == mid
    assert conv["lead_id"] == "L7" and conv["campaign"] == "seq:day1"


@check("processor: duplicate raw is ingested once; replied event recorded once")
def _():
    db = tmp_db()
    mgr = dry_manager(db)
    q = mgr.queue_email("cust@brand.in", "Quick question", "Hi", campaign="c",
                        thread_id="thread-D", enhance=False)
    mid = q["message_id"]
    mgr.send_now(mid)
    proc = InboundProcessor(inbound_store=InboundStore(db), manager=mgr)
    raw = make_raw(in_reply_to=mid, message_id="<same@brand.in>")
    first = proc.process_raw(raw)
    second = proc.process_raw(raw)
    assert first["stored"] and not first["duplicate"]
    assert second["duplicate"] and not second["stored"]
    assert proc.inbound.counts()["inbound_emails"] == 1
    replied_events = [e for e in mgr.store.events(mid) if e["event"] == "replied"]
    assert len(replied_events) == 1, len(replied_events)


@check("processor: unmatched reply creates a new conversation, no tracker call")
def _():
    db = tmp_db()
    proc = InboundProcessor(inbound_store=InboundStore(db),
                            outbound_store=EmailStore(db))
    res = proc.process_raw(make_raw(sender="New Co <hello@newco.in>",
                                    subject="Partnership idea"))
    assert res["stored"] and res["match_method"] == "new"
    assert res["matched_outbound_message_id"] is None
    conv = proc.inbound.conversation(res["thread_id"])
    assert conv is not None and conv["counterparty_email"] == "hello@newco.in"
    assert proc.outbound.counts_by_status().get("replied", 0) == 0


@check("processor: conversation_history merges outbound and inbound in order")
def _():
    db = tmp_db()
    mgr = dry_manager(db)
    q = mgr.queue_email("cust@brand.in", "Quick question", "Hello!", campaign="c",
                        thread_id="thread-H", enhance=False)
    mgr.send_now(q["message_id"])
    proc = InboundProcessor(inbound_store=InboundStore(db), manager=mgr)
    proc.process_raw(make_raw(in_reply_to=q["message_id"], text="Great, call me."))
    history = proc.inbound.conversation_history("thread-H")
    assert len(history) == 2, history
    assert history[0]["direction"] == "outbound"
    assert history[1]["direction"] == "inbound"
    assert "call me" in history[1]["body"]


# ===========================================================================
# 5. IMAP CLIENT (Module 1)
# ===========================================================================
@check("imap: provider presets applied; generic requires an explicit host")
def _():
    g = IMAPConfig.from_account({"provider": "gmail", "user": "u", "password": "p"})
    assert (g.host, g.port, g.use_ssl) == ("imap.gmail.com", 993, True)
    assert g.configured
    o = IMAPConfig.from_account({"provider": "outlook", "user": "u", "password": "p"})
    assert o.host == "outlook.office365.com" and o.configured
    n = IMAPConfig.from_account({"provider": "generic", "user": "u", "password": "p"})
    assert not n.configured                       # no host supplied
    s = IMAPConfig.from_account({"provider": "gmail", "user": "u", "password": "p",
                                 "mailboxes": "INBOX"})
    assert s.mailboxes == ("INBOX",)


@check("imap: client passes use_ssl through to the transport factory")
def _():
    captured: list[tuple] = []
    state = FakeIMAPState({"INBOX": []})

    def recorder(host, port, timeout, use_ssl):
        captured.append((host, port, timeout, use_ssl))
        return FakeIMAPConn(state)

    for use_ssl, port in ((True, 993), (False, 143)):
        cfg = IMAPConfig(host="imap.fake", port=port, user="u", password="p",
                         use_ssl=use_ssl)
        client = IMAPClient(cfg, transport_factory=recorder)
        client.connect()
        client.close()
    assert captured[0] == ("imap.fake", 993, 30, True), captured[0]
    assert captured[1] == ("imap.fake", 143, 30, False), captured[1]


# ===========================================================================
# 6. MAIL POLLER (Module 2)
# ===========================================================================
@check("poller: poll_once ingests unseen mail and marks it seen")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw(), make_raw()]})}
    poller, proc = make_poller(states, [acct()], db)
    s = poller.poll_once()
    assert s["fetched"] == 2 and s["stored"] == 2 and s["duplicates"] == 0, s
    assert s["accounts"] == 1 and s["errors"] == 0
    assert sorted(states["acct1"].marked_seen) == ["1", "2"]
    assert proc.inbound.counts()["inbound_emails"] == 2
    s2 = poller.poll_once()                      # everything seen now
    assert s2["fetched"] == 0 and s2["stored"] == 0


@check("poller: duplicates skipped when the same message reappears unseen")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw(), make_raw()]})}
    poller, proc = make_poller(states, [acct()], db)
    poller.poll_once()
    for m in states["acct1"].mailboxes["INBOX"]:  # simulate lost \Seen flags
        m.seen = False
    s2 = poller.poll_once()
    assert s2["fetched"] == 2 and s2["duplicates"] == 2 and s2["stored"] == 0, s2
    assert proc.inbound.counts()["inbound_emails"] == 2


@check("poller: multiple mailboxes on one account are polled")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw()],
                                      "Support": [make_raw()]})}
    poller, proc = make_poller(states, [acct(mailboxes=("INBOX", "Support"))], db)
    s = poller.poll_once()
    assert s["mailboxes"] == 2 and s["stored"] == 2, s
    con = sqlite3.connect(db)
    boxes = sorted(r[0] for r in con.execute("SELECT mailbox FROM inbound_emails"))
    con.close()
    assert boxes == ["INBOX", "Support"]


@check("poller: multiple accounts polled; unconfigured account skipped gracefully")
def _():
    db = tmp_db()
    states = {"a1": FakeIMAPState({"INBOX": [make_raw()]}),
              "a2": FakeIMAPState({"INBOX": [make_raw()]})}
    bad = IMAPConfig(name="bad")                  # unconfigured
    poller, _ = make_poller(states, [acct("a1"), bad, acct("a2")], db)
    s = poller.poll_once()
    assert s["accounts"] == 2 and s["errors"] == 1 and s["stored"] == 2, s


@check("poller: login failure retries with backoff then succeeds")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw()]}, fail_logins=1)}
    sleeper = Sleeper()
    poller, _ = make_poller(states, [acct()], db, sleeper=sleeper)
    s = poller.poll_once()
    assert s["stored"] == 1 and s["errors"] == 0, s
    assert states["acct1"].logins == 2
    assert sleeper.waits == [3.0], sleeper.waits      # backoff * 2**0


@check("poller: dropped connection during fetch reconnects and completes")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw()]},
                                     abort_first_fetch=True)}
    poller, proc = make_poller(states, [acct()], db)
    s = poller.poll_once()
    assert s["stored"] == 1 and s["errors"] == 0, s
    assert states["acct1"].logins == 2                # reconnected once
    assert proc.inbound.counts()["inbound_emails"] == 1


@check("poller: run(max_polls) sleeps the configured interval between polls")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": []})}
    sleeper = Sleeper()
    poller, _ = make_poller(states, [acct()], db, sleeper=sleeper)
    poller.run(max_polls=2, interval=7)
    assert sleeper.waits == [7.0], sleeper.waits


@check("poller: mark_seen=false leaves flags untouched and dedupe still holds")
def _():
    db = tmp_db()
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw()]})}
    poller, proc = make_poller(states, [acct()], db,
                               settings={"mark_seen": False})
    s1 = poller.poll_once()
    assert s1["stored"] == 1
    assert states["acct1"].marked_seen == []
    assert states["acct1"].mailboxes["INBOX"][0].seen is False
    s2 = poller.poll_once()                       # refetched, deduped
    assert s2["fetched"] == 1 and s2["duplicates"] == 1 and s2["stored"] == 0, s2
    assert proc.inbound.counts()["inbound_emails"] == 1


@check("poller: matched replies are counted and outbound marked replied")
def _():
    db = tmp_db()
    mgr = dry_manager(db)
    q = mgr.queue_email("cust@brand.in", "Quick question", "Hi", campaign="c",
                        thread_id="thread-P", enhance=False)
    mid = q["message_id"]
    mgr.send_now(mid)
    states = {"acct1": FakeIMAPState({"INBOX": [make_raw(in_reply_to=mid)]})}
    proc = InboundProcessor(inbound_store=InboundStore(db), manager=mgr)
    poller = MailPoller(accounts=[acct()], processor=proc,
                        settings=dict(BASE_SETTINGS),
                        client_factory=factory_for(states), sleep=Sleeper())
    s = poller.poll_once()
    assert s["stored"] == 1 and s["matched"] == 1, s
    assert mgr.store.get(mid)["status"] == "replied"


# ===========================================================================
# Runner
# ===========================================================================
def main() -> int:
    passed = sum(1 for _, ok, _ in _results if ok)
    failed = [(n, m) for n, ok, m in _results if not ok]
    print(f"\nInbound-email tests: {passed}/{len(_results)} passed")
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
