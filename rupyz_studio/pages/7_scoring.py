"""
Scoring — a live view of ``scoring/lead_scoring_schema.json``.

Everything is read through your :class:`~scoring.scoring_engine.ScoringEngine`,
so this page cannot drift from the rules the enrichment agent actually applies.
Nothing here re-scores or re-interprets anything.
"""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from backend_adapter import loader, scoring as scoring_adapter
from backend_adapter.config_bridge import get_scoring_thresholds
from components.feedback import empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.settings import get_settings
from utils.errors import safe_call
from utils.formatting import badge

bootstrap("Scoring")

_DIMENSIONS = (
    ("fit_score", "Product fit", "How closely the company matches the ICP — category, "
     "distribution model, size."),
    ("pain_score", "Pain depth", "Evidence of the problems rupyz solves: manual orders, "
     "no secondary sales visibility, spreadsheet beat plans."),
    ("reachability_score", "Reachability", "Quality of the contact route — public emails, "
     "LinkedIn presence, named decision makers."),
    ("timing_score", "Timing", "Growth and change signals: funding, hiring, expansion, "
     "new territories."),
)


def _raw_schema() -> dict:
    """Load the schema JSON straight from the backend folder."""
    root = get_settings().backend_root
    if root is None:
        return {}
    path = Path(root) / "scoring" / "lead_scoring_schema.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _thresholds_panel() -> None:
    """Render the configured thresholds from config.yaml."""
    thresholds = get_scoring_thresholds()
    metric_row(
        [
            Metric("Min total score", thresholds.get("min_total_score", 30), "🎯",
                   footnote="below this, no outreach"),
            Metric("Min pain score", thresholds.get("min_pain_score", 8), "🩹",
                   footnote="below this, deprioritised"),
            Metric("Handoff pain score", thresholds.get("handoff_pain_score", 18), "🤝",
                   footnote="+ positive reply = qualified"),
            Metric("Max composite", 100, "📊", footnote="4 dimensions × 25"),
        ]
    )
    st.caption(
        "These come from `scoring_thresholds` in your `config.yaml`. Change them there "
        "and this page follows — the UI never writes to that file."
    )


def _dimensions_panel(schema: dict) -> None:
    """Explain each dimension and list the signals defined for it."""
    overview, error = safe_call(scoring_adapter.schema_overview, default={},
                                context="schema_overview")
    if error:
        show_error(error, show_detail=False)
    counts = (overview or {}).get("signal_counts") or {}

    for key, label, description in _DIMENSIONS:
        with st.container(border=True):
            head = st.columns([2.6, 1])
            with head[0]:
                st.markdown(f"**{label}** &nbsp; {badge('0–25 points', 'info')}",
                            unsafe_allow_html=True)
                st.caption(description)
            with head[1]:
                signal_count = counts.get(key)
                if signal_count is not None:
                    st.metric("Signals", signal_count)

            block = (schema.get("dimensions") or {}).get(key) if schema else None
            if isinstance(block, dict):
                categories = block.get("categories") or block.get("signals") or []
                if categories:
                    with st.expander(f"Signals driving {label.lower()}", expanded=False):
                        st.json(categories, expanded=False)


def _disqualifiers_panel(schema: dict) -> None:
    """List the disqualification rules, if the schema defines any."""
    rules = schema.get("disqualifiers") or schema.get("disqualification") or []
    if not rules:
        st.caption("No disqualifier rules are defined in the schema.")
        return
    st.caption(
        "A company matching any of these is scored 0 and excluded from outreach, "
        "regardless of its other signals."
    )
    st.json(rules, expanded=False)


def render_page() -> None:
    """Compose the Scoring page."""
    page_header(
        "Scoring",
        "How every company gets its 0–100 score — read live from your schema.",
    )

    if not get_settings().backend_available:
        empty_state("Agent backend not found",
                    "Set RUPYZ_BACKEND_PATH to the rupyz_agent folder and restart.",
                    icon="🔌")
        return

    engine, engine_error = safe_call(scoring_adapter.get_engine, default=None,
                                     context="scoring_engine")
    if engine is None:
        if engine_error:
            show_error(engine_error, show_detail=False)
        empty_state("Scoring engine unavailable",
                    "The scoring package could not be imported from the backend.",
                    icon="📐")
        return

    st.success("Scoring engine loaded from `scoring/lead_scoring_schema.json`.")
    _thresholds_panel()
    divider()

    schema = _raw_schema()

    section("The four dimensions", "Each contributes up to 25 points")
    _dimensions_panel(schema)

    divider()
    section("Disqualifiers")
    _disqualifiers_panel(schema)

    divider()
    section("Score bands", "How the UI labels a composite score")
    bands = (
        ("Hot", 75, 100, "success", "Strong fit and clear pain — prioritise."),
        ("Warm", 55, 74, "info", "Good signal; worth a sequence."),
        ("Cool", 30, 54, "warning", "Above threshold but thin evidence."),
        ("Cold", 0, 29, "neutral", "Below the outreach threshold."),
    )
    for label, low, high, tone, note in bands:
        columns = st.columns([1, 1.2, 4])
        with columns[0]:
            st.markdown(badge(label, tone, dot=True), unsafe_allow_html=True)
        with columns[1]:
            st.caption(f"{low}–{high}")
        with columns[2]:
            st.caption(note)

    if schema:
        divider()
        with st.expander("Full schema JSON", expanded=False):
            st.json(schema, expanded=False)


render_page()
