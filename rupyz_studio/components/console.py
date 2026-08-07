"""
components.console
==================
The live log console and the run-progress panel.

Both read from a :class:`~services.job_runner.JobSnapshot`, which is a
consistent point-in-time view — so a panel never shows a progress bar from one
instant and a counter from another.
"""

from __future__ import annotations

import html
from typing import Sequence

import streamlit as st

from services.job_runner import JobSnapshot
from utils.formatting import compact_number, duration
from utils.logging_utils import LogEntry


def log_console(entries: Sequence[LogEntry], *, height: int = 340,
                show_logger: bool = False) -> None:
    """
    Render log entries in a monospaced, colour-coded console.

    Parameters
    ----------
    entries : Sequence[LogEntry]
        Lines to display, oldest first.
    height : int
        Maximum console height in pixels before it scrolls.
    show_logger : bool
        Include the emitting logger name on each line.
    """
    if not entries:
        st.markdown(
            f'<div class="rz-console" style="max-height:{height}px;">'
            '<span class="rz-log-DEBUG">Waiting for output…</span></div>',
            unsafe_allow_html=True,
        )
        return

    lines: list[str] = []
    for entry in entries:
        source = (
            f'<span class="rz-log-DEBUG">{html.escape(entry.logger_name)}</span> '
            if show_logger else ""
        )
        lines.append(
            f'<span class="rz-log-time">{entry.clock}</span> '
            f'<span class="rz-log-{html.escape(entry.level)}">{html.escape(entry.level):<8}</span> '
            f"{source}{html.escape(entry.message)}"
        )
    st.markdown(
        f'<div class="rz-console" style="max-height:{height}px;">'
        + "<br/>".join(lines)
        + "</div>",
        unsafe_allow_html=True,
    )


def progress_panel(snapshot: JobSnapshot, *, on_cancel_key: str = "cancel_run") -> bool:
    """
    Render the full processing panel: progress bar, stage, counters, live logs.

    Returns
    -------
    bool
        True when the Cancel button was pressed on this rerun.
    """
    from components.feedback import live_indicator

    header = st.columns([3, 1])
    with header[0]:
        if snapshot.running:
            live_indicator(snapshot.stage_label)
        else:
            st.markdown(f"**{html.escape(snapshot.stage_label)}**")
    with header[1]:
        cancelled = False
        if snapshot.running:
            cancelled = st.button(
                "Cancel run", key=on_cancel_key, use_container_width=True,
                help="Stops after the current step. Results gathered so far are kept.",
            )

    st.progress(
        snapshot.progress,
        text=f"{snapshot.progress * 100:.0f}% · {snapshot.detail or snapshot.stage_label}",
    )

    counters = st.columns(4)
    with counters[0]:
        st.metric("Companies found", compact_number(snapshot.counters.get("companies_found", 0)))
    with counters[1]:
        st.metric("Enriched", compact_number(snapshot.counters.get("enriched", 0)))
    with counters[2]:
        st.metric("Time elapsed", duration(snapshot.elapsed))
    with counters[3]:
        st.metric("Status", snapshot.status.title())

    st.markdown("**Live log**")
    log_console(snapshot.log_tail, height=260)
    return cancelled


def stage_tracker(snapshot: JobSnapshot) -> None:
    """Render the pipeline stages as a compact horizontal checklist."""
    from config.constants import PIPELINE_STAGES

    current = snapshot.stage_key
    keys = [stage.key for stage in PIPELINE_STAGES]
    try:
        current_index = keys.index(current)
    except ValueError:
        current_index = 0

    chips: list[str] = []
    for index, stage in enumerate(PIPELINE_STAGES):
        if snapshot.status == "completed" or index < current_index:
            mark, tone = "✓", "success"
        elif index == current_index and snapshot.running:
            mark, tone = "●", "info"
        elif index == current_index:
            mark, tone = "○", "warning"
        else:
            mark, tone = "○", "neutral"
        chips.append(
            f'<span class="rz-badge {tone}">{mark} {html.escape(stage.label)}</span>'
        )
    st.markdown(
        '<div style="display:flex;gap:6px;flex-wrap:wrap;padding:2px 0 10px;">'
        + "".join(chips)
        + "</div>",
        unsafe_allow_html=True,
    )
