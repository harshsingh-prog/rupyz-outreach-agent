"""
components.metrics
==================
Metric cards — the top row of every page.

These are hand-rolled rather than ``st.metric`` because the brief asks for a
SaaS-grade look: an icon chip, an uppercase micro-label, a tight numeric, and
a footnote that can carry either a delta or free text.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any, Sequence

import streamlit as st

from utils.formatting import compact_number, delta_markup


@dataclass(frozen=True, slots=True)
class Metric:
    """One metric card."""

    label: str
    value: Any
    icon: str = ""
    footnote: str = ""
    delta: float | None = None
    previous: float | None = None
    delta_unit: str = ""
    raw_value: bool = False

    def rendered_value(self) -> str:
        """Value as displayed — compacted unless ``raw_value`` is set."""
        if self.raw_value or isinstance(self.value, str):
            return str(self.value)
        return compact_number(self.value)

    def rendered_foot(self) -> str:
        """Footnote HTML, combining an optional delta with free text."""
        parts: list[str] = []
        if self.delta is not None and self.previous is not None:
            markup = delta_markup(self.delta, self.previous, unit=self.delta_unit)
            if markup:
                parts.append(markup)
        if self.footnote:
            parts.append(html.escape(self.footnote))
        return " · ".join(parts)


def metric_card(metric: Metric) -> None:
    """Render a single metric card."""
    icon_html = (
        f'<div class="rz-metric-icon">{html.escape(metric.icon)}</div>'
        if metric.icon else ""
    )
    foot = metric.rendered_foot()
    foot_html = f'<div class="rz-metric-foot">{foot}</div>' if foot else ""
    st.markdown(
        f"""
        <div class="rz-metric">
          <div class="rz-metric-top">
            <div class="rz-metric-label">{html.escape(metric.label)}</div>
            {icon_html}
          </div>
          <div class="rz-metric-value">{html.escape(metric.rendered_value())}</div>
          {foot_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def metric_row(metrics: Sequence[Metric], *, columns: int | None = None) -> None:
    """
    Render metrics across a responsive row.

    Parameters
    ----------
    metrics : Sequence[Metric]
        Cards to render.
    columns : int | None
        Force a column count; defaults to one column per metric (max 5 per row,
        wrapping onto further rows).
    """
    if not metrics:
        return
    per_row = columns or min(len(metrics), 5)
    for start in range(0, len(metrics), per_row):
        chunk = metrics[start : start + per_row]
        slots = st.columns(len(chunk), gap="small")
        for slot, metric in zip(slots, chunk):
            with slot:
                metric_card(metric)


def stat_strip(items: Sequence[tuple[str, Any]]) -> None:
    """
    Render a compact inline strip of ``label: value`` pairs.

    Used above tables where full cards would be too heavy.
    """
    if not items:
        return
    rendered = " &nbsp;•&nbsp; ".join(
        f'<span style="color:var(--rz-text-faint)">{html.escape(str(label))}</span> '
        f'<strong>{html.escape(str(value))}</strong>'
        for label, value in items
    )
    st.markdown(
        f'<div style="font-size:12.5px;color:var(--rz-text-muted);'
        f'padding:2px 0 10px;">{rendered}</div>',
        unsafe_allow_html=True,
    )
