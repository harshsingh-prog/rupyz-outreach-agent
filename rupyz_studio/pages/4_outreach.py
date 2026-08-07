"""
Outreach — advance sequences and run the handoff scan.

Wraps the two operations ``pipeline.py`` exposes as its ``outreach`` mode:
``engagement_agent.run_sequence`` across active leads, and
``handoff_agent.scan_and_handoff_all``.  Both run on a background job so the
page stays responsive and cancellable.
"""

from __future__ import annotations

import time

import streamlit as st

from backend_adapter import leads as leads_adapter
from backend_adapter.config_bridge import get_config, get_smtp_settings
from components import state
from components.console import progress_panel
from components.feedback import confirm_button, empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.constants import CHANNEL_ICONS, SEQUENCE_STEP_LABELS
from config.settings import get_settings
from services.credentials import get_store
from services.job_runner import Job
from utils.errors import safe_call
from utils.formatting import relative_time

bootstrap("Outreach")


def _channel_readiness() -> None:
    """Show which outreach channels are actually configured."""
    config = get_config()
    smtp = get_smtp_settings()
    checks = (
        ("Email (SMTP)", bool(smtp.get("host") and smtp.get("user"))),
        ("WhatsApp", bool((config.get("whatsapp") or {}).get("bsp_api_key"))),
        ("LinkedIn", bool((config.get("linkedin") or {}).get("automation_webhook"))),
        ("Voice", bool((config.get("voice") or {}).get("webhook_url"))),
        ("Slack handoff", bool(config.get("slack_webhook_url"))),
        ("CRM", bool((config.get("crm") or {}).get("provider"))),
    )
    columns = st.columns(len(checks))
    for slot, (label, ready) in zip(columns, checks):
        with slot:
            st.markdown(
                f'<div style="font-size:12px;color:var(--rz-text-muted);">'
                f'<span class="rz-dot" style="color:var(--rz-'
                f'{"success" if ready else "neutral"});"></span> {label}</div>',
                unsafe_allow_html=True,
            )
    if not any(ready for _, ready in checks):
        st.info(
            "No outreach channel is configured in the backend's `config.yaml`. "
            "Sequence steps will be logged as skipped rather than sent."
        )


def _start_outreach_job(daily_limit: int) -> None:
    """Kick off the daily tick on a background job."""
    get_store().apply_to_environment()

    def _work(reporter):
        reporter.stage("persist", "Advancing outreach sequences")

        def _progress(done: int, total: int, name: str) -> None:
            reporter.advance(done / max(1, total), f"{done}/{total} · {name}")
            reporter.counter(enriched=done)

        summary = leads_adapter.advance_all(
            daily_limit=daily_limit, on_progress=_progress,
            cancel_event=reporter.cancel_event,
        )
        reporter.note(
            f"Outreach tick complete: {summary['processed']} advanced, "
            f"{summary['failed']} failed."
        )
        return summary

    state.set_value(state.OUTREACH_JOB, Job(_work, name="rupyz-outreach").start())
    st.rerun()


def _render_running() -> None:
    """Poll and render the running outreach job."""
    job = state.get(state.OUTREACH_JOB)
    snapshot = job.snapshot()
    section("Outreach in progress")
    if progress_panel(snapshot, on_cancel_key="cancel_outreach"):
        job.cancel()
        st.rerun()

    if snapshot.finished:
        if snapshot.error is not None and snapshot.status == "failed":
            st.session_state["_rz_outreach_error"] = snapshot.error
        elif snapshot.result:
            summary = snapshot.result
            state.push_toast(
                f"{summary.get('processed', 0)} leads advanced.", "📨"
            )
        state.set_value(state.OUTREACH_JOB, None)
        st.rerun()

    time.sleep(get_settings().poll_interval_seconds)
    st.rerun()


def render_page() -> None:
    """Compose the Outreach page."""
    page_header(
        "Outreach",
        "Advance the six-step sequence and hand qualified leads to sales.",
    )

    if not get_settings().backend_available:
        empty_state(
            "Agent backend not found",
            "Set RUPYZ_BACKEND_PATH to the rupyz_agent folder and restart.",
            icon="🔌",
        )
        return

    error = st.session_state.pop("_rz_outreach_error", None)
    if error is not None:
        show_error(error, show_detail=False)

    if state.get(state.OUTREACH_JOB) is not None:
        _render_running()
        return

    stats, stats_error = safe_call(leads_adapter.lead_statistics, default={},
                                   context="lead_statistics")
    if stats_error:
        show_error(stats_error, show_detail=False)
        return

    active = sum(count for step, count in (stats.get("by_step") or {}).items() if step < 6)
    metric_row(
        [
            Metric("Leads in database", stats.get("total", 0), "🏢"),
            Metric("Awaiting next step", active, "⏭",
                   footnote="steps 0-5, not yet qualified"),
            Metric("Contacted", stats.get("contacted", 0), "📨"),
            Metric("Replied", stats.get("replied", 0), "💬"),
            Metric("Qualified", stats.get("qualified", 0), "🎯"),
        ]
    )

    if not stats.get("total"):
        divider()
        empty_state(
            "No leads to work",
            "Save leads from a search first, then return here to start sequences.",
            icon="📭",
            action_label="Run a search",
            action_page="pages/2_new_search.py",
        )
        return

    divider()
    section("Channel readiness", "Configured in the backend's config.yaml")
    _channel_readiness()

    divider()
    section("Daily tick", "Advances every eligible lead to its next due step")
    default_limit = int(get_config().get("daily_outreach_limit", 100) or 100)
    row = st.columns([1.2, 2, 1.4])
    with row[0]:
        limit = st.number_input(
            "Daily limit", 1, 1000, default_limit, step=10,
            help="Caps how many leads are touched in one tick, matching the "
                 "backend's daily_outreach_limit.",
        )
    with row[1]:
        st.caption(
            "Runs `engagement_agent.run_sequence` for leads below step 6 that are not "
            "yet qualified, highest score first — the same rule the CLI uses."
        )
    with row[2]:
        if st.button("Run outreach tick", type="primary", use_container_width=True,
                     icon=":material/send:"):
            _start_outreach_job(int(limit))

    divider()
    section("Handoff scan", "Flags qualified leads and notifies Slack / CRM")
    handoff_row = st.columns([3, 1.4])
    with handoff_row[0]:
        st.caption(
            "Runs `handoff_agent.scan_and_handoff_all`, which builds a dossier, "
            "generates demo talking points and posts to the configured destinations."
        )
    with handoff_row[1]:
        if confirm_button("Run handoff scan", key="handoff_scan",
                          confirm_label="Yes, scan now", danger=False):
            with st.spinner("Scanning leads for qualification…"):
                summary, handoff_error = safe_call(
                    leads_adapter.run_handoff_scan, default={}, context="handoff_scan"
                )
            if handoff_error:
                show_error(handoff_error, show_detail=False)
            else:
                st.success(
                    "Scan complete: "
                    + ", ".join(f"{k}={v}" for k, v in (summary or {}).items())
                )

    divider()
    section("Recent outreach activity")
    activity, activity_error = safe_call(
        leads_adapter.recent_activity, 40, default=[], context="recent_activity"
    )
    if activity_error:
        show_error(activity_error, show_detail=False)
    elif not activity:
        st.caption("No sequence steps have run yet.")
    else:
        for entry in activity:
            icon = CHANNEL_ICONS.get(str(entry.get("channel")), "•")
            columns = st.columns([2.5, 1.4, 1, 1, 1.2])
            with columns[0]:
                st.write(f"{icon} **{entry.get('company_name') or 'Unknown'}**")
            with columns[1]:
                st.caption(str(entry.get("channel") or ""))
            with columns[2]:
                st.caption(SEQUENCE_STEP_LABELS.get(int(entry.get("step") or 0), ""))
            with columns[3]:
                st.caption(str(entry.get("status") or ""))
            with columns[4]:
                st.caption(relative_time(entry.get("sent_at")))


render_page()
