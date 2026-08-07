"""
About — architecture, agent inventory, scoring model and versions.

Doubles as living documentation: the agent list and module health come from
probing the real backend, not from a hard-coded table, so this page cannot
drift from what is installed.
"""

from __future__ import annotations

import platform
import sys

import streamlit as st

from backend_adapter import loader, scoring
from backend_adapter.config_bridge import effective_model, get_scoring_thresholds
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.settings import get_settings
from utils.formatting import badge

bootstrap("About")

_AGENTS = (
    ("ICP Agent", "agents/icp_agent.py", "extract_icp()",
     "Reads a clients CSV and asks OpenAI for a structured ideal-customer profile."),
    ("Discovery Agent", "agents/discovery_agent.py", "discover_lookalikes()",
     "Builds SERP queries from the ICP, then dedupes and fit-scores every result."),
    ("Enrichment Agent", "agents/enrichment_agent.py", "enrich_company()",
     "Fetches websites, jobs and news, extracts contacts, and scores 0-100."),
    ("Personalization Agent", "agents/personalization_agent.py", "personalize_messages()",
     "Writes persona-specific copy for six outreach channels."),
    ("Engagement Agent", "agents/engagement_agent.py", "run_sequence()",
     "Executes the six-step sequence and classifies inbound replies."),
    ("Handoff Agent", "agents/handoff_agent.py", "scan_and_handoff_all()",
     "Builds a dossier for qualified leads and notifies Slack and the CRM."),
)

_LAYERS = (
    ("pages/", "Rendering only. Composes components; never imports an agent."),
    ("components/", "Reusable UI: layout, metrics, charts, tables, console, forms."),
    ("services/", "Orchestration: credentials, jobs, search runs, exports, analytics."),
    ("backend_adapter/", "The single bridge to rupyz_agent. Imports and calls; never rewrites."),
    ("database/", "The Studio's own SQLite history — separate from rupyz_leads.db."),
    ("utils/", "Pure helpers: error translation, formatting, validation, Excel."),
    ("config/", "Settings, constants and the design system."),
)


def _stack_panel() -> None:
    """Render backend health and environment versions."""
    settings = get_settings()
    status = loader.probe()

    metric_row(
        [
            Metric("Studio version", settings.app_version, "🏷", raw_value=True),
            Metric("Backend modules", f"{len(status.modules_ok)}/"
                   f"{len(status.modules_ok) + len(status.modules_failed)}",
                   "🧩", raw_value=True),
            Metric("Python", platform.python_version(), "🐍", raw_value=True),
            Metric("Streamlit", getattr(st, "__version__", "?"), "⚡", raw_value=True),
            Metric("Model", effective_model(), "🤖", raw_value=True),
        ]
    )

    if status.available:
        st.caption(f"Backend located at `{status.root}`")
        if status.modules_failed:
            st.warning(status.message)
            for name, reason in status.modules_failed:
                st.caption(f"• `{name}` — {reason}")
        else:
            st.success(status.message + f" · {loader.backend_version()}")
    else:
        st.error(
            "**Agent backend not found.** " + status.message
            + "\n\n**What to do:** set `RUPYZ_BACKEND_PATH` to the rupyz_agent folder "
            "and restart."
        )


def _agents_panel() -> None:
    """List the agents with a live import check for each."""
    for name, path, entry_point, description in _AGENTS:
        module = "agents." + path.split("/")[-1].removesuffix(".py")
        available = loader.try_load(module) is not None
        with st.container(border=True):
            head = st.columns([2.4, 1])
            with head[0]:
                st.markdown(f"**{name}**")
                st.caption(description)
            with head[1]:
                st.markdown(
                    badge("Loaded" if available else "Unavailable",
                          "success" if available else "danger", dot=True),
                    unsafe_allow_html=True,
                )
            st.caption(f"`{path}` → `{entry_point}`")


def _scoring_panel() -> None:
    """Explain the scoring model, reading it from the backend's schema."""
    thresholds = get_scoring_thresholds()
    overview = scoring.schema_overview()

    columns = st.columns(3)
    with columns[0]:
        st.metric("Minimum total score", thresholds.get("min_total_score", 30),
                  help="Leads below this are not pushed into outreach.")
    with columns[1]:
        st.metric("Minimum pain score", thresholds.get("min_pain_score", 8),
                  help="Below this a lead is deprioritised.")
    with columns[2]:
        st.metric("Handoff pain score", thresholds.get("handoff_pain_score", 18),
                  help="Above this, plus a positive reply, qualifies a lead.")

    st.markdown(
        "Every company is scored on four dimensions worth 25 points each — "
        "**fit**, **pain**, **reachability** and **timing** — summing to a 0-100 "
        "composite. The rules live in the backend's `scoring/lead_scoring_schema.json`; "
        "this app only reads them."
    )

    if overview.get("available") and overview.get("signal_counts"):
        st.caption("Signals defined per dimension:")
        for dimension, count in overview["signal_counts"].items():
            st.caption(f"• {dimension.replace('_', ' ').title()} — {count} signals")
    elif not overview.get("available"):
        st.caption("Scoring schema unavailable — the backend could not be imported.")


def render_page() -> None:
    """Compose the About page."""
    settings = get_settings()
    page_header(
        f"About {settings.app_name}",
        "A control surface for the rupyz multi-agent outreach pipeline.",
    )

    st.markdown(
        """
Rupyz Studio does not contain any agent logic. It is a presentation and
orchestration layer that imports the existing `rupyz_agent` project and calls
its functions directly — the prompts, SERP queries, scoring schema and outreach
sequence all remain exactly where they were written.
"""
    )

    divider()
    section("Environment")
    _stack_panel()

    divider()
    section("Agents", "Discovered by importing the backend, not hard-coded")
    _agents_panel()

    divider()
    section("Scoring model")
    _scoring_panel()

    divider()
    section("Architecture", "One rule: only backend_adapter imports rupyz_agent")
    for layer, description in _LAYERS:
        columns = st.columns([1.2, 4])
        with columns[0]:
            st.markdown(f"`{layer}`")
        with columns[1]:
            st.caption(description)

    divider()
    section("Pipeline flow")
    st.markdown(
        """
```
Clients CSV ──► ICP Agent ─────┐
                               ├──► Discovery Agent ──► Enrichment Agent ──► Scoring
Search form ──► ICP synthesis ─┘                                              │
                                                                              ▼
                          Handoff Agent ◄── Engagement Agent ◄── Personalization Agent
                                │                    │
                          Slack / CRM          Email · LinkedIn · WhatsApp · Voice
```
"""
    )

    divider()
    section("Support")
    st.markdown(
        f"""
- **Backend path override:** `RUPYZ_BACKEND_PATH`
- **Data directory override:** `RUPYZ_STUDIO_DATA_DIR`
- **Studio data:** `{settings.data_dir}`
- **Python:** {sys.version.split()[0]} on {platform.system()} {platform.release()}
"""
    )


render_page()
