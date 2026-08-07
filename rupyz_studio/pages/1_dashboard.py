"""
Dashboard — pipeline health at a glance.

Reads only from the history database and the backend's lead statistics; it
never triggers agent work, so it stays fast and safe to leave open.
"""

from __future__ import annotations

import streamlit as st

from components import state
from components.charts import (
    activity_trend,
    donut,
    funnel,
    horizontal_bar,
    render,
    usage_bars,
)
from components.feedback import empty_state, notice_list
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from services.analytics import collect_dashboard
from utils.formatting import compact_number, duration, percent, relative_time

bootstrap("Dashboard")


def _kpi_cards(data) -> None:
    """Render the two KPI rows."""
    kpis = data.kpis
    leads = data.lead_stats
    metric_row(
        [
            Metric("Total searches", kpis.get("total_searches", 0), "🔍",
                   footnote=f"{kpis.get('completed_searches', 0)} completed"),
            Metric("Today's searches", kpis.get("today_searches", 0), "📅",
                   footnote=f"{compact_number(kpis.get('today_leads', 0))} leads today"),
            Metric("Total leads", kpis.get("total_leads", 0), "🏢",
                   footnote=f"avg score {kpis.get('avg_score', 0):.0f}/100"),
            Metric("Enriched leads", kpis.get("enriched_leads", 0), "✨",
                   footnote=percent(kpis.get("enriched_leads", 0), 0,
                                    kpis.get("total_leads", 0) or 1) + " of discovered"),
            Metric("Success rate", percent(kpis.get("success_rate", 0)), "📈",
                   raw_value=True,
                   footnote=f"{kpis.get('failed_searches', 0)} failed"),
        ]
    )
    metric_row(
        [
            Metric("Average runtime", duration(kpis.get("avg_runtime", 0)), "⏱",
                   raw_value=True, footnote="per completed search"),
            Metric("Qualified leads", kpis.get("qualified_leads", 0), "🎯",
                   footnote="above the score threshold"),
            Metric("In outreach", leads.get("contacted", 0), "📨",
                   footnote=f"{leads.get('total', 0)} in the lead database"),
            Metric("Replies", leads.get("replied", 0), "💬",
                   footnote=percent(leads.get("replied", 0), 0,
                                    leads.get("contacted", 0) or 1) + " reply rate"),
            Metric("API calls (30d)", data.api_usage.get("total", 0), "⚡",
                   footnote=f"{data.api_usage.get('failures', 0)} failed"),
        ]
    )


def render_page() -> None:
    """Compose the dashboard."""
    clicked = page_header(
        "Dashboard",
        "Discovery, enrichment and outreach across every run.",
        actions=(("refresh", "Refresh"),),
    )
    if clicked.get("refresh"):
        st.rerun()

    with st.spinner("Loading metrics…"):
        data = collect_dashboard(trend_days=14)

    if data.notices:
        notice_list(data.notices)

    if not data.has_activity:
        divider()
        empty_state(
            "No searches yet",
            "Run your first discovery to populate the dashboard.",
            icon="📊",
            action_label="Start a search",
            action_page="pages/2_new_search.py",
        )
        return

    _kpi_cards(data)
    divider()

    left, right = st.columns([1.6, 1])
    with left:
        section("Discovery activity", "Leads found and enriched over the last 14 days")
        render(activity_trend(data.trend, state.current_theme()), key="chart_trend")
    with right:
        section("Pipeline funnel", "From discovery to first reply")
        render(funnel(data.funnel, state.current_theme()), key="chart_funnel")

    lower_left, lower_right = st.columns(2)
    with lower_left:
        section("Lead categories", "Composition of the lead database")
        if data.category_breakdown:
            render(
                horizontal_bar(
                    data.category_breakdown[:10], label_key="category",
                    value_key="count", theme=state.current_theme(),
                ),
                key="chart_categories",
            )
        else:
            st.caption("No leads saved to the database yet.")
    with lower_right:
        section("API usage", "Provider calls per day, last 30 days")
        if data.api_usage.get("daily"):
            render(usage_bars(data.api_usage, state.current_theme()), key="chart_usage")
        else:
            st.caption("No API usage recorded yet.")

    if data.lead_stats.get("by_step"):
        section("Outreach stages", "Where leads sit in the six-step sequence")
        from config.constants import SEQUENCE_STEP_LABELS

        steps = [
            {"stage": SEQUENCE_STEP_LABELS.get(step, f"Step {step}"), "count": count}
            for step, count in sorted(data.lead_stats["by_step"].items())
        ]
        render(
            donut(steps, label_key="stage", value_key="count",
                  theme=state.current_theme(),
                  centre_label=f"{data.lead_stats.get('total', 0)} leads"),
            key="chart_steps",
        )

    divider()
    section("Recent runs")
    for run in data.recent_runs:
        columns = st.columns([3, 1, 1, 1, 1])
        with columns[0]:
            st.write(f"**{run.get('label') or run.get('run_id')}**")
        with columns[1]:
            st.write(str(run.get("status", "")).title())
        with columns[2]:
            st.write(f"{run.get('total_found', 0)} leads")
        with columns[3]:
            st.write(f"score {float(run.get('average_score') or 0):.0f}")
        with columns[4]:
            st.caption(relative_time(run.get("started_at")))


render_page()
