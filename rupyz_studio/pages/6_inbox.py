"""
Inbox — inbound reply ingestion from your ``email_system`` package.

Reads the ``conversations`` and ``inbound_emails`` tables that
:class:`~email_system.inbound_store.InboundStore` owns, and triggers
``MailPoller.poll_once()`` to fetch new replies over IMAP.

Ingestion only, matching your package's stated scope — parsing, thread matching
and storage. No AI classification happens here; reply sentiment remains the
engagement agent's job on the Leads page.
"""

from __future__ import annotations

import streamlit as st

from backend_adapter import email as email_adapter
from components.feedback import empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.settings import get_settings
from services.credentials import get_store as credential_store
from utils.errors import safe_call
from utils.formatting import badge, relative_time, truncate

bootstrap("Inbox")


def _accounts_panel() -> dict:
    """Show configured IMAP accounts and the poll control."""
    config, error = safe_call(email_adapter.inbound_configured, default={},
                              context="inbound_config")
    if error:
        show_error(error, show_detail=False)
        return {}

    accounts = config.get("accounts") or []
    if not accounts:
        st.info(
            "**No IMAP accounts configured.** Add them under `inbound.accounts` in "
            "`config.yaml`, with `IMAP_USER` and `IMAP_PASSWORD` set in your "
            "environment, then reload this page."
        )
    else:
        columns = st.columns(min(len(accounts), 4))
        for slot, account in zip(columns, accounts):
            with slot:
                st.markdown(
                    f'<div style="font-size:12px;color:var(--rz-text-muted);">'
                    f'<span class="rz-dot" style="color:var(--rz-'
                    f'{"success" if account["ready"] else "danger"});"></span> '
                    f'<strong>{account["name"]}</strong><br/>'
                    f'<span style="color:var(--rz-text-faint);font-size:11px;">'
                    f'{account["provider"]} · {account["user"] or "no user"} · '
                    f'{", ".join(account["mailboxes"])}</span></div>',
                    unsafe_allow_html=True,
                )

    if not config.get("enabled"):
        st.caption(
            "`inbound.enabled` is false in config.yaml. That only gates the long-running "
            "poller service — a manual poll below still works."
        )

    controls = st.columns([3, 1.5])
    with controls[0]:
        st.caption(
            "Runs `MailPoller.poll_once()`: connects to each configured mailbox, fetches "
            "UNSEEN messages, parses them, matches them to outbound threads, stores them, "
            "and marks the matched outbound email `replied`."
        )
    with controls[1]:
        if st.button("Poll inbox now", type="primary", use_container_width=True,
                     disabled=not config.get("any_ready"), icon=":material/refresh:"):
            with st.spinner("Fetching unread replies…"):
                summary, poll_error = safe_call(
                    email_adapter.poll_inbox, default={}, context="poll_inbox"
                )
            if poll_error:
                show_error(poll_error, show_detail=False)
            else:
                st.success(
                    "Poll complete: "
                    + (", ".join(f"{k}={v}" for k, v in summary.items()) or "nothing new")
                )
                st.rerun()
    return config


def _conversations_tab() -> None:
    """Browse conversation threads and their full history."""
    threads, error = safe_call(email_adapter.conversations, 100, default=[],
                               context="conversations")
    if error:
        show_error(error, show_detail=False)
        return
    if not threads:
        empty_state(
            "No conversations yet",
            "Threads appear once a reply is ingested and matched to an outbound email.",
            icon="🧵",
        )
        return

    search = st.text_input(
        "Search", placeholder="Counterparty or subject…", label_visibility="collapsed"
    )
    if search.strip():
        needle = search.strip().lower()
        threads = [
            t for t in threads
            if needle in str(t.get("counterparty_email", "")).lower()
            or needle in str(t.get("subject", "")).lower()
        ]

    section(f"{len(threads)} conversation(s)")
    for thread in threads:
        title = (
            f"{thread.get('counterparty_email') or 'unknown'} · "
            f"{truncate(thread.get('subject'), 46)} · "
            f"{relative_time(thread.get('last_message_at'))}"
        )
        with st.expander(title, expanded=False):
            st.markdown(
                " ".join(
                    [
                        badge(f"{thread.get('message_count', 0)} messages", "info"),
                        badge(f"thread: {truncate(thread.get('thread_id'), 28)}", "neutral"),
                    ]
                ),
                unsafe_allow_html=True,
            )
            if thread.get("lead_id"):
                st.caption(f"Linked lead: `{thread['lead_id']}`")

            history, hist_error = safe_call(
                email_adapter.conversation_history, str(thread.get("thread_id")),
                default=[], context="conversation_history",
            )
            if hist_error:
                show_error(hist_error, show_detail=False)
                continue
            for message in history or []:
                direction = str(message.get("direction") or "inbound")
                icon = "📥" if direction == "inbound" else "📤"
                st.markdown(
                    f"{icon} **{message.get('from_email') or message.get('recipient') or '?'}** "
                    f"· {relative_time(message.get('received_at') or message.get('sent_at'))}"
                )
                text = message.get("clean_body") or message.get("body_text") or message.get("body")
                if text:
                    st.caption(truncate(text, 500))
                st.markdown('<hr class="rz-divider"/>', unsafe_allow_html=True)


def _replies_tab() -> None:
    """List raw ingested replies newest-first."""
    replies, error = safe_call(email_adapter.recent_replies, 150, default=[],
                               context="recent_replies")
    if error:
        show_error(error, show_detail=False)
        return
    if not replies:
        empty_state("No replies ingested", "Run a poll once a prospect has answered.",
                    icon="📨")
        return

    section(f"{len(replies)} reply(ies)")
    for reply in replies:
        title = (
            f"{reply.get('from_email') or '?'} · "
            f"{truncate(reply.get('subject'), 46)} · "
            f"{relative_time(reply.get('received_at'))}"
        )
        with st.expander(title, expanded=False):
            left, right = st.columns(2)
            with left:
                st.write(f"**From:** {reply.get('from_email') or '—'}")
                st.write(f"**To:** {reply.get('to_email') or '—'}")
                st.write(f"**Received:** {relative_time(reply.get('received_at'))}")
            with right:
                st.write(f"**Thread:** `{truncate(reply.get('thread_id'), 34)}`")
                st.write(f"**Message ID:** `{truncate(reply.get('message_id'), 34)}`")
                if reply.get("matched_message_id"):
                    st.write(f"**Matched outbound:** `{truncate(reply['matched_message_id'], 30)}`")
            body = reply.get("clean_body") or reply.get("body_text") or ""
            if body:
                st.markdown("**Reply text** (quoted history stripped)")
                st.write(body)


def render_page() -> None:
    """Compose the Inbox page."""
    page_header("Inbox", "Replies ingested over IMAP, parsed and matched to threads.")

    if not get_settings().backend_available:
        empty_state("Agent backend not found",
                    "Set RUPYZ_BACKEND_PATH to the rupyz_agent folder and restart.",
                    icon="🔌")
        return

    credential_store().apply_to_environment()

    counts, error = safe_call(email_adapter.inbound_counts, default={}, context="inbound_counts")
    if error:
        show_error(error, show_detail=False)
        return
    outbound, _ = safe_call(email_adapter.outbound_stats, default={}, context="outbound_stats")

    metric_row(
        [
            Metric("Conversations", (counts or {}).get("conversations", 0), "🧵"),
            Metric("Replies ingested", (counts or {}).get("inbound_emails", 0), "📥"),
            Metric("Outbound replied", (outbound or {}).get("replied", 0), "💬",
                   footnote="marked by the matcher"),
            Metric("Outbound sent", (outbound or {}).get("sent", 0), "📤"),
        ]
    )
    divider()

    _accounts_panel()
    divider()

    conversations_tab, replies_tab = st.tabs(["Conversations", "All replies"])
    with conversations_tab:
        _conversations_tab()
    with replies_tab:
        _replies_tab()

    divider()
    st.caption(
        "Ingestion only — parsing, thread matching and storage, matching your package's "
        "documented scope. Reply sentiment is classified by `engagement_agent."
        "classify_reply()` on the Leads page."
    )


render_page()
