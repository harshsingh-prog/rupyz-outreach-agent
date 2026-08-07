"""
Leads — browse the backend's lead database.

Everything on this page is a read (or a delegated write) through
:mod:`backend_adapter.leads`; the SQLite schema belongs to the engagement
agent and is never altered here.
"""

from __future__ import annotations

import streamlit as st

from backend_adapter import leads as leads_adapter
from components.feedback import empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.constants import CHANNEL_ICONS, PERSONA_LABELS, SEQUENCE_STEP_LABELS
from services.export_service import MIME_TYPES, csv_bytes, excel_bytes
from utils.errors import safe_call
from utils.formatting import badge, join_list, relative_time, score_band

bootstrap("Leads")

_LEAD_COLUMNS = (
    "company_name", "total_score", "category", "hq_city", "contact_email",
    "persona", "current_step", "reply_received", "is_qualified", "updated_at",
)


def _stats_row() -> dict:
    """Render the KPI row and return the raw statistics."""
    stats, error = safe_call(leads_adapter.lead_statistics, default={},
                             context="lead_statistics")
    if error:
        show_error(error, show_detail=False)
        return {}
    metric_row(
        [
            Metric("Total leads", stats.get("total", 0), "🏢"),
            Metric("In outreach", stats.get("contacted", 0), "📨",
                   footnote="sequence started"),
            Metric("Replied", stats.get("replied", 0), "💬"),
            Metric("Qualified", stats.get("qualified", 0), "🎯",
                   footnote="handed to sales"),
            Metric("Average score", f"{stats.get('avg_score', 0):.0f}", "📊",
                   raw_value=True, footnote=f"best {stats.get('max_score', 0)}"),
        ]
    )
    return stats


def _filters() -> dict:
    """Render the filter controls and return query kwargs."""
    row = st.columns([3, 1.2, 1.2, 1.2, 1.2])
    with row[0]:
        search = st.text_input(
            "Search", placeholder="Company, city, category or email…",
            label_visibility="collapsed",
        )
    with row[1]:
        min_score = st.number_input("Min score", 0, 100, 0, step=5)
    with row[2]:
        order_by = st.selectbox(
            "Sort", ["total_score", "company_name", "updated_at", "current_step"],
            format_func=lambda c: c.replace("_", " ").title(),
        )
    with row[3]:
        qualified_only = st.checkbox("Qualified only")
    with row[4]:
        replied_only = st.checkbox("Replied only")
    return {
        "search": search, "min_score": int(min_score), "order_by": order_by,
        "qualified_only": qualified_only, "replied_only": replied_only,
    }


def _lead_row(lead: dict) -> None:
    """Render one lead as an expandable row."""
    score = int(lead.get("total_score") or 0)
    tier, tone = score_band(score)
    step = int(lead.get("current_step") or 0)
    title = (
        f"{lead.get('company_name', 'Unknown')} · {score}/100 · "
        f"{SEQUENCE_STEP_LABELS.get(step, f'Step {step}')}"
    )

    with st.expander(title, expanded=False):
        chips = [badge(f"{tier} · {score}", tone, dot=True)]
        if lead.get("is_qualified"):
            chips.append(badge("Qualified", "success"))
        if lead.get("reply_received"):
            sentiment = str(lead.get("reply_sentiment") or "reply")
            chips.append(badge(sentiment.title(), "info"))
        if lead.get("persona"):
            chips.append(badge(PERSONA_LABELS.get(str(lead["persona"]), str(lead["persona"])),
                               "neutral"))
        st.markdown(" ".join(chips), unsafe_allow_html=True)

        left, right = st.columns(2)
        with left:
            st.write(f"**Category:** {lead.get('category') or '—'}")
            st.write(f"**City:** {lead.get('hq_city') or '—'}")
            st.write(f"**Email:** {lead.get('contact_email') or '—'}")
            st.write(f"**Phone:** {lead.get('contact_phone') or '—'}")
            if lead.get("website"):
                st.write(f"**Website:** {lead['website']}")
        with right:
            st.write(
                f"**Scores:** fit {lead.get('fit_score', 0)} · pain "
                f"{lead.get('pain_score', 0)} · reach {lead.get('reachability_score', 0)} "
                f"· timing {lead.get('timing_score', 0)}"
            )
            st.write(f"**Pain signals:** {join_list(lead.get('pain_signals_json')) or '—'}")
            st.write(f"**Last contacted:** {relative_time(lead.get('last_contacted'))}")
            st.write(f"**Updated:** {relative_time(lead.get('updated_at'))}")

        messages = leads_adapter.parse_messages(lead)
        copy_fields = {
            k: v for k, v in messages.items()
            if k.startswith(("email_", "linkedin_", "whatsapp_", "voice_")) and v
        }
        if copy_fields:
            st.markdown("**Outreach copy**")
            for field, value in copy_fields.items():
                with st.expander(field.replace("_", " ").title()):
                    st.write(value)

        history, error = safe_call(
            leads_adapter.fetch_sequence_log, lead["lead_id"], default=[],
            context="sequence_log",
        )
        if history:
            st.markdown("**Outreach history**")
            for entry in history:
                icon = CHANNEL_ICONS.get(str(entry.get("channel")), "•")
                st.caption(
                    f"{icon} Step {entry.get('step')} · {entry.get('channel')} · "
                    f"{entry.get('status')} · {relative_time(entry.get('sent_at'))}"
                )

        actions = st.columns([1, 1, 2])
        with actions[0]:
            if st.button("Advance sequence", key=f"adv_{lead['lead_id']}",
                         use_container_width=True):
                _, advance_error = safe_call(
                    leads_adapter.advance_sequence, lead["lead_id"], context="run_sequence"
                )
                if advance_error:
                    show_error(advance_error, show_detail=False)
                else:
                    st.toast("Sequence advanced.", icon="📨")
                    st.rerun()
        with actions[1]:
            if st.button("Check handoff", key=f"ho_{lead['lead_id']}",
                         use_container_width=True):
                outcome, handoff_error = safe_call(
                    leads_adapter.handoff_lead, lead["lead_id"], context="handoff"
                )
                if handoff_error:
                    show_error(handoff_error, show_detail=False)
                else:
                    st.toast(f"Handoff evaluated: {outcome}", icon="🎯")

        with st.form(f"reply_{lead['lead_id']}", border=False):
            reply = st.text_area(
                "Log an inbound reply", placeholder="Paste the prospect's reply…",
                height=80,
            )
            if st.form_submit_button("Save reply") and reply.strip():
                sentiment, reply_error = safe_call(
                    leads_adapter.record_reply, lead["lead_id"], reply.strip(),
                    default="", context="record_reply",
                )
                if reply_error:
                    show_error(reply_error, show_detail=False)
                else:
                    st.toast(f"Reply saved · sentiment: {sentiment or 'unclassified'}",
                             icon="💬")
                    st.rerun()


def render_page() -> None:
    """Compose the Leads page."""
    page_header(
        "Leads",
        "Every company saved to the backend's lead database, with its outreach state.",
    )

    stats = _stats_row()
    if not stats:
        empty_state(
            "Lead database not reachable",
            "It is created the first time a search saves leads.",
            icon="🗄",
            action_label="Run a search",
            action_page="pages/2_new_search.py",
        )
        return

    if not stats.get("total"):
        empty_state(
            "No leads saved yet",
            "Tick 'Save to lead database' on a search to populate this page.",
            icon="🏢",
            action_label="Run a search",
            action_page="pages/2_new_search.py",
        )
        return

    divider()
    filters = _filters()
    page_size = 25
    page = int(st.session_state.get("leads_page", 1))

    leads, error = safe_call(
        leads_adapter.fetch_leads, limit=page_size, offset=(page - 1) * page_size,
        default=[], context="fetch_leads", **filters,
    )
    if error:
        show_error(error, show_detail=False)
        return

    controls = st.columns([1, 1, 3, 1.4, 1.4])
    with controls[0]:
        if st.button("Previous", disabled=page <= 1, use_container_width=True):
            st.session_state["leads_page"] = page - 1
            st.rerun()
    with controls[1]:
        if st.button("Next", disabled=len(leads) < page_size, use_container_width=True):
            st.session_state["leads_page"] = page + 1
            st.rerun()
    with controls[2]:
        st.caption(f"Page {page} · showing {len(leads)} leads")
    if leads:
        with controls[3]:
            st.download_button(
                "Excel", data=excel_bytes(leads, columns=list(_LEAD_COLUMNS)),
                file_name=f"rupyz_leads_page{page}.xlsx", mime=MIME_TYPES["xlsx"],
                use_container_width=True,
            )
        with controls[4]:
            st.download_button(
                "CSV", data=csv_bytes(leads), file_name=f"rupyz_leads_page{page}.csv",
                mime=MIME_TYPES["csv"], use_container_width=True,
            )

    divider()
    if not leads:
        empty_state("No leads match these filters", "Try clearing the search or score filter.",
                    icon="🫙")
        return

    section("Lead records")
    for lead in leads:
        _lead_row(lead)


render_page()
