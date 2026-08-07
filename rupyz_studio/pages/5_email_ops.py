"""
Email Ops — the outbound side of your ``email_system`` package.

Your ``engagement_agent`` already sends through ``EmailManager`` whenever
``email.route_through_manager`` is true, so everything shown here is the real
queue your sequences write into — not a parallel system.
"""

from __future__ import annotations

import streamlit as st

from backend_adapter import email as email_adapter
from components import state
from components.feedback import confirm_button, empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.settings import get_settings
from services.credentials import get_store as credential_store
from utils.errors import safe_call
from utils.formatting import badge, relative_time, truncate

bootstrap("Email Ops")


def _config_strip() -> dict:
    """Render SMTP readiness and the manager's active policy."""
    config, error = safe_call(email_adapter.outbound_configured, default={},
                              context="email_config")
    if error:
        show_error(error, show_detail=False)
        return {}

    columns = st.columns(6)
    flags = (
        ("SMTP", config.get("ready"), config.get("host") or "not set"),
        ("Routed via manager", config.get("route_through_manager"), "engagement_agent"),
        ("Dry run", not config.get("dry_run"), "live" if not config.get("dry_run") else "simulated"),
        ("Reject disposable", config.get("reject_disposable"), ""),
        ("Reject role-based", config.get("reject_role_based"), ""),
        ("Batch size", True, str(config.get("batch_size"))),
    )
    for slot, (label, ok, detail) in zip(columns, flags):
        with slot:
            st.markdown(
                f'<div style="font-size:12px;color:var(--rz-text-muted);">'
                f'<span class="rz-dot" style="color:var(--rz-'
                f'{"success" if ok else "neutral"});"></span> {label}'
                + (f'<br/><span style="color:var(--rz-text-faint);font-size:11px;">'
                   f"{detail}</span>" if detail else "")
                + "</div>",
                unsafe_allow_html=True,
            )

    if config.get("dry_run"):
        st.info(
            "**Dry run is on** in `config.yaml` (`email.dry_run: true`). Messages are "
            "marked sent without opening a socket — useful for testing, but nothing "
            "actually leaves the building."
        )
    elif not config.get("ready"):
        st.warning(
            "**SMTP is not fully configured.** Set `smtp.host`, `smtp.user` and "
            "`smtp.password` in `config.yaml` (or the matching environment variables) "
            "before processing the queue."
        )
    return config


def _queue_panel(config: dict) -> None:
    """Render the queue counters and the worker-tick control."""
    stats, error = safe_call(email_adapter.outbound_stats, default={}, context="email_stats")
    if error:
        show_error(error, show_detail=False)
        return
    pending, _ = safe_call(email_adapter.pending_count, default=0, context="pending")
    due, _ = safe_call(email_adapter.due_count, default=0, context="due")

    metric_row(
        [
            Metric("Queued", stats.get("queued", 0), "📥", footnote=f"{due} due now"),
            Metric("Sent", stats.get("sent", 0), "📤"),
            Metric("Delivered", stats.get("delivered", 0), "✅"),
            Metric("Replied", stats.get("replied", 0), "💬"),
            Metric("Failed", stats.get("failed", 0), "🛑",
                   footnote=f"{stats.get('bounced', 0)} bounced"),
        ]
    )

    controls = st.columns([1.2, 3, 1.5])
    with controls[0]:
        limit = st.number_input(
            "Batch limit", 1, 500, int(config.get("batch_size") or 50), step=10,
            help="Maximum messages this worker tick will claim and send.",
        )
    with controls[1]:
        st.caption(
            "Runs `EmailManager.process_queue()` — the same worker tick a cron job "
            "would call. Claims due messages, sends via SMTP with your retry policy, "
            "and records every transition through `EmailTracker`."
        )
    with controls[2]:
        disabled = not (config.get("ready") or config.get("dry_run"))
        if st.button("Process queue", type="primary", use_container_width=True,
                     disabled=disabled, icon=":material/send:"):
            with st.spinner("Sending queued messages…"):
                summary, tick_error = safe_call(
                    email_adapter.process_queue, int(limit), default={},
                    context="process_queue",
                )
            if tick_error:
                show_error(tick_error, show_detail=False)
            else:
                st.success(
                    "Tick complete: "
                    + (", ".join(f"{k}={v}" for k, v in summary.items()) or "nothing due")
                )
                st.rerun()


def _message_rows(rows: list[dict]) -> None:
    """Render outbound messages as expandable rows with lifecycle history."""
    for row in rows:
        status = str(row.get("status") or "queued")
        tone = email_adapter.STATUS_TONES.get(status, "neutral")
        title = (
            f"{row.get('recipient', '?')} · {truncate(row.get('subject'), 48)} · {status}"
        )
        with st.expander(title, expanded=False):
            st.markdown(
                " ".join(
                    [
                        badge(status.title(), tone, dot=True),
                        badge(f"campaign: {row.get('campaign') or 'default'}", "neutral"),
                        badge(f"retries: {row.get('retry_count', 0)}", "neutral"),
                    ]
                ),
                unsafe_allow_html=True,
            )
            left, right = st.columns(2)
            with left:
                st.write(f"**To:** {row.get('recipient') or '—'}")
                st.write(f"**Subject:** {row.get('subject') or '—'}")
                st.write(f"**Created:** {relative_time(row.get('created_at'))}")
                st.write(f"**Sent:** {relative_time(row.get('sent_at'))}")
            with right:
                st.write(f"**Message ID:** `{row.get('message_id', '')}`")
                st.write(f"**Lead:** {row.get('lead_id') or '—'}")
                st.write(f"**Scheduled:** {row.get('scheduled_at') or 'immediate'}")
                if row.get("smtp_response"):
                    st.write(f"**SMTP:** {truncate(row['smtp_response'], 70)}")

            if row.get("body"):
                with st.expander("Body"):
                    st.write(row["body"])

            history, _ = safe_call(
                email_adapter.message_history, str(row.get("message_id")),
                default=[], context="history",
            )
            if history:
                st.markdown("**Lifecycle**")
                for event in history:
                    st.caption(
                        f"• {event.get('event')} · {relative_time(event.get('created_at'))}"
                        + (f" — {truncate(event.get('detail'), 60)}" if event.get("detail") else "")
                    )

            if status in {"queued", "scheduled", "failed"}:
                actions = st.columns([1, 1, 3])
                with actions[0]:
                    if st.button("Send now", key=f"snd_{row.get('message_id')}",
                                 use_container_width=True):
                        outcome, send_error = safe_call(
                            email_adapter.send_now, str(row.get("message_id")),
                            default={}, context="send_now",
                        )
                        if send_error:
                            show_error(send_error, show_detail=False)
                        else:
                            st.toast(f"Send attempted: {outcome.get('status', 'done')}",
                                     icon="📤")
                            st.rerun()
                with actions[1]:
                    if st.button("Cancel", key=f"cnl_{row.get('message_id')}",
                                 use_container_width=True):
                        _, cancel_error = safe_call(
                            email_adapter.cancel_message, str(row.get("message_id")),
                            context="cancel",
                        )
                        if cancel_error:
                            show_error(cancel_error, show_detail=False)
                        else:
                            st.toast("Message cancelled.", icon="⏹")
                            st.rerun()


def _messages_tab() -> None:
    """Browse the outbound table by status and campaign."""
    filters = st.columns([1.4, 1.6, 3])
    with filters[0]:
        status_filter = st.selectbox(
            "Status", ["All", *email_adapter.STATUS_ORDER],
            format_func=lambda s: s.title(),
        )
    with filters[1]:
        campaign_list, _ = safe_call(email_adapter.campaigns, default=[], context="campaigns")
        campaign_filter = st.selectbox("Campaign", ["All", *(campaign_list or [])])
    with filters[2]:
        search = st.text_input(
            "Search", placeholder="Recipient or subject…", label_visibility="collapsed"
        )

    if status_filter == "All":
        rows, error = safe_call(email_adapter.all_recent, default=[], context="all_recent")
    else:
        rows, error = safe_call(email_adapter.list_by_status, status_filter, 200,
                                default=[], context="list_by_status")
    if error:
        show_error(error, show_detail=False)
        return

    rows = rows or []
    if campaign_filter != "All":
        rows = [r for r in rows if str(r.get("campaign") or "") == campaign_filter]
    if search.strip():
        needle = search.strip().lower()
        rows = [
            r for r in rows
            if needle in str(r.get("recipient", "")).lower()
            or needle in str(r.get("subject", "")).lower()
        ]

    if not rows:
        empty_state(
            "No messages match",
            "Queue an email below, or run an outreach sequence to populate the queue.",
            icon="📭",
        )
        return
    section(f"{len(rows)} message(s)")
    _message_rows(rows[:200])


def _compose_tab(config: dict) -> None:
    """Compose, score and queue a message through the manager."""
    st.caption(
        "Queued through `EmailManager.queue_email()` — your validation, dedupe, "
        "enhancement and scoring all run exactly as they do from the pipeline."
    )
    with st.form("compose_email", border=False):
        row = st.columns([2, 1.4])
        with row[0]:
            recipient = st.text_input("Recipient", placeholder="owner@brand.co.in")
        with row[1]:
            campaign = st.text_input(
                "Campaign", value=str(config.get("default_campaign") or "default")
            )
        subject = st.text_input("Subject", placeholder="Quick idea for your distributor network")
        body = st.text_area("Body", height=200, placeholder="Hi …")

        options = st.columns([1, 1, 1, 1])
        with options[0]:
            enhance = st.checkbox("Enhance", value=True,
                                  help="Runs generation.enhance_email before queueing.")
        with options[1]:
            dedupe = st.checkbox("Dedupe", value=True,
                                 help="Skip if this recipient already got this campaign.")
        with options[2]:
            schedule = st.text_input("Schedule (ISO)", placeholder="optional")
        with options[3]:
            st.write("")

        buttons = st.columns([1, 1, 3])
        with buttons[0]:
            score_it = st.form_submit_button("Score draft", use_container_width=True)
        with buttons[1]:
            queue_it = st.form_submit_button("Queue email", type="primary",
                                             use_container_width=True)

    if score_it:
        if not (subject.strip() or body.strip()):
            st.warning("Add a subject or body to score.")
            return
        scores, error = safe_call(email_adapter.score_draft, subject, body,
                                  default={}, context="score_draft")
        if error:
            show_error(error, show_detail=False)
            return
        cols = st.columns(3)
        with cols[0]:
            spam = scores.get("spam_score")
            st.metric("Spam score", f"{spam:.2f}" if spam is not None else "—",
                      help="Lower is better. From generation.spam_score().")
        with cols[1]:
            pers = scores.get("personalization_score")
            st.metric("Personalisation", f"{pers:.2f}" if pers is not None else "—",
                      help="From generation.personalization_score().")
        with cols[2]:
            cta = scores.get("cta") or {}
            st.metric("CTA", "optimised" if cta.get("changed") else "unchanged")
        if scores.get("improved_subject") and scores["improved_subject"] != subject:
            st.info(f"**Suggested subject:** {scores['improved_subject']}")
        if (scores.get("cta") or {}).get("text"):
            st.caption(f"Detected CTA: {scores['cta']['text']}")

    if queue_it:
        if not recipient.strip() or not subject.strip() or not body.strip():
            st.error("Recipient, subject and body are all required.")
            return
        result, error = safe_call(
            email_adapter.queue_email, recipient.strip(), subject.strip(), body,
            campaign=campaign.strip() or None,
            scheduled_at=schedule.strip() or None,
            enhance=enhance, dedupe=dedupe,
            default={}, context="queue_email",
        )
        if error:
            show_error(error, show_detail=False)
            return
        if result.get("queued"):
            st.success(f"Queued as `{result.get('message_id')}`.")
            state.push_toast("Email queued.", "📥")
        else:
            st.warning(
                f"Not queued — {result.get('reason') or result.get('status') or 'rejected'}."
            )


def _validation_tab() -> None:
    """Validate addresses with the package's own rules."""
    st.caption(
        "Runs `validation.validate_email()` and `validation.is_sendable()` — the same "
        "checks the manager applies before anything is queued."
    )
    raw = st.text_area(
        "Addresses", height=140,
        placeholder="one per line\nowner@brand.co.in\ninfo@brand.co.in\nfoo@mailinator.com",
    )
    if not st.button("Validate", type="primary"):
        return
    addresses = [line.strip() for line in raw.splitlines() if line.strip()]
    if not addresses:
        st.warning("Add at least one address.")
        return
    results, error = safe_call(email_adapter.validate_many, addresses,
                               default=[], context="validate")
    if error:
        show_error(error, show_detail=False)
        return
    for item in results or []:
        columns = st.columns([2.6, 1, 1, 1, 2])
        with columns[0]:
            st.write(f"`{item.get('address', '')}`")
        with columns[1]:
            st.markdown(
                badge("Valid" if item.get("valid") else "Invalid",
                      "success" if item.get("valid") else "danger"),
                unsafe_allow_html=True,
            )
        with columns[2]:
            if item.get("is_disposable"):
                st.markdown(badge("Disposable", "warning"), unsafe_allow_html=True)
        with columns[3]:
            if item.get("is_role_based"):
                st.markdown(badge("Role", "info"), unsafe_allow_html=True)
        with columns[4]:
            st.caption(
                ("sendable" if item.get("sendable") else "blocked")
                + (f" · {item['reason']}" if item.get("reason") else "")
            )


def render_page() -> None:
    """Compose the Email Ops page."""
    page_header(
        "Email Ops",
        "The outbound queue your engagement sequences already write into.",
    )

    if not get_settings().backend_available:
        empty_state("Agent backend not found",
                    "Set RUPYZ_BACKEND_PATH to the rupyz_agent folder and restart.",
                    icon="🔌")
        return

    credential_store().apply_to_environment()
    config = _config_strip()
    divider()

    _queue_panel(config)
    divider()

    messages, compose, validate = st.tabs(["Messages", "Compose", "Validate addresses"])
    with messages:
        _messages_tab()
    with compose:
        _compose_tab(config)
    with validate:
        _validation_tab()

    divider()
    path, _ = safe_call(email_adapter.database_path, default="", context="db_path")
    st.caption(f"Email tables live in `{path or 'the configured lead database'}` — "
               "the same file your agents use.")


render_page()
