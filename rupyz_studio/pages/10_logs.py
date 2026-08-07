"""
Logs — live agent output and the backend's own log files.

Three sources, one page:

* **Session** — everything the agents logged since the app started, captured by
  the ring-buffer handler attached to the root logger.
* **Backend files** — ``logs/pipeline.log`` and ``logs/email.log`` from the
  rupyz_agent project, tailed read-only.
* **App events** — Studio-level events recorded in the history database.
"""

from __future__ import annotations

import streamlit as st

from components.console import log_console
from components.feedback import empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.settings import get_settings
from database.repository import get_repository
from utils.errors import safe_call
from utils.formatting import relative_time
from utils.logging_utils import get_root_handler, read_log_file

bootstrap("Logs")

_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def _session_logs() -> None:
    """Render the in-memory capture of this session's agent output."""
    handler = get_root_handler()
    controls = st.columns([1.2, 3, 1.1, 1.1])
    with controls[0]:
        level = st.selectbox("Minimum level", _LEVELS, index=1)
    with controls[1]:
        needle = st.text_input(
            "Filter", placeholder="Filter by text or logger name…",
            label_visibility="collapsed",
        )
    with controls[2]:
        show_logger = st.checkbox("Show source", value=True)
    with controls[3]:
        if st.button("Clear", use_container_width=True):
            handler.clear()
            st.rerun()

    entries = handler.snapshot(min_level=level, contains=needle, limit=800)
    counts = {name: 0 for name in _LEVELS}
    for entry in handler.snapshot():
        if entry.level in counts:
            counts[entry.level] += 1

    metric_row(
        [
            Metric("Captured lines", len(handler), "📜"),
            Metric("Warnings", counts["WARNING"], "⚠️"),
            Metric("Errors", counts["ERROR"], "🛑"),
            Metric("Showing", len(entries), "👁"),
        ]
    )

    if not entries:
        st.caption("Nothing matches this filter yet.")
        return

    log_console(entries, height=520, show_logger=show_logger)
    st.download_button(
        "Download this view",
        data="\n".join(e.format() for e in entries).encode("utf-8"),
        file_name="rupyz_session.log", mime="text/plain",
    )


def _backend_logs() -> None:
    """Tail the log files the backend writes."""
    settings = get_settings()
    if not settings.backend_root:
        empty_state(
            "Backend not located",
            "Set RUPYZ_BACKEND_PATH to read the agents' own log files.",
            icon="🔌",
        )
        return

    log_dir = settings.backend_root / "logs"
    candidates = sorted(log_dir.glob("*.log")) if log_dir.is_dir() else []
    if not candidates:
        empty_state(
            "No backend log files yet",
            f"Looked in {log_dir}. Files appear after the first pipeline run.",
            icon="📁",
        )
        return

    controls = st.columns([2.4, 1.2, 1.2])
    with controls[0]:
        chosen = st.selectbox(
            "File", candidates, format_func=lambda p: p.name,
        )
    with controls[1]:
        tail = st.selectbox("Lines", [200, 500, 1000, 2000], index=1)
    with controls[2]:
        st.caption(f"{chosen.stat().st_size / 1024:.0f} KB")

    lines = read_log_file(chosen, max_lines=int(tail))
    st.code("\n".join(lines) or "(empty)", language="log", height=520)
    st.download_button(
        "Download file", data=chosen.read_bytes(), file_name=chosen.name,
        mime="text/plain",
    )


def _app_events() -> None:
    """Render Studio-level events from the history database."""
    repository, error = safe_call(get_repository, default=None, context="history_db")
    if repository is None:
        if error:
            show_error(error, show_detail=False)
        return
    events, events_error = safe_call(
        repository.recent_events, 200, default=[], context="recent_events"
    )
    if events_error:
        show_error(events_error, show_detail=False)
        return
    if not events:
        st.caption("No application events recorded yet.")
        return
    for event in events:
        columns = st.columns([1, 1.2, 5, 1.3])
        with columns[0]:
            st.caption(str(event.get("level", "")))
        with columns[1]:
            st.caption(str(event.get("source", "")))
        with columns[2]:
            st.write(str(event.get("message", "")))
        with columns[3]:
            st.caption(relative_time(event.get("created_at")))


def render_page() -> None:
    """Compose the Logs page."""
    page_header("Logs", "Exactly what the agents emitted — nothing summarised away.")
    session_tab, backend_tab, events_tab = st.tabs(
        ["This session", "Backend files", "App events"]
    )
    with session_tab:
        _session_logs()
    with backend_tab:
        _backend_logs()
    with events_tab:
        _app_events()
    divider()
    st.caption(
        "Session logs live in memory and reset when the app restarts. Backend files "
        "are written by the agents themselves and are never modified here."
    )


render_page()
