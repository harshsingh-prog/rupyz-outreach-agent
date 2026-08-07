"""
components.charts
=================
Plotly figures, themed to match the app.

Every builder returns a ``go.Figure`` with the app's palette already applied
and chrome stripped back, so pages only decide *what* to plot.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import plotly.graph_objects as go

from config.theme import CHART_SEQUENCE, palette_for


def _base_layout(theme: str, *, height: int = 260, show_legend: bool = False) -> dict[str, Any]:
    """Shared layout: transparent background, muted grid, tight margins."""
    palette = palette_for(theme)  # type: ignore[arg-type]
    return {
        "height": height,
        "margin": {"l": 8, "r": 8, "t": 16, "b": 8},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": "Inter, Segoe UI, sans-serif", "size": 12,
                 "color": palette.text_muted},
        "showlegend": show_legend,
        "legend": {"orientation": "h", "yanchor": "bottom", "y": 1.02,
                   "xanchor": "right", "x": 1},
        "hoverlabel": {"bgcolor": palette.surface_alt, "bordercolor": palette.border,
                       "font": {"color": palette.text, "size": 12}},
        "xaxis": {"gridcolor": palette.border, "zeroline": False,
                  "linecolor": palette.border, "tickfont": {"size": 11}},
        "yaxis": {"gridcolor": palette.border, "zeroline": False,
                  "linecolor": "rgba(0,0,0,0)", "tickfont": {"size": 11}},
    }


def activity_trend(series: Sequence[Mapping[str, Any]], theme: str = "dark") -> go.Figure:
    """Area + line chart of daily leads discovered and enriched."""
    palette = palette_for(theme)  # type: ignore[arg-type]
    days = [row["day"][5:] for row in series]
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=days, y=[row["leads"] for row in series], name="Discovered",
            mode="lines", line={"color": palette.accent, "width": 2.4, "shape": "spline"},
            fill="tozeroy", fillcolor=palette.accent_soft,
            hovertemplate="%{x}<br>%{y} discovered<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=days, y=[row["enriched"] for row in series], name="Enriched",
            mode="lines", line={"color": palette.success, "width": 2, "dash": "dot",
                                "shape": "spline"},
            hovertemplate="%{x}<br>%{y} enriched<extra></extra>",
        )
    )
    figure.update_layout(**_base_layout(theme, height=280, show_legend=True))
    return figure


def score_distribution(buckets: Sequence[Mapping[str, Any]], theme: str = "dark") -> go.Figure:
    """Bar chart of lead counts per score band, tinted by band."""
    palette = palette_for(theme)  # type: ignore[arg-type]
    colours = []
    for bucket in buckets:
        low = int(str(bucket["band"]).split("-")[0])
        colours.append(
            palette.success if low >= 70 else
            palette.accent if low >= 50 else
            palette.warning if low >= 30 else palette.neutral
        )
    figure = go.Figure(
        go.Bar(
            x=[b["band"] for b in buckets], y=[b["count"] for b in buckets],
            marker={"color": colours, "line": {"width": 0}},
            hovertemplate="Score %{x}<br>%{y} companies<extra></extra>",
        )
    )
    figure.update_layout(**_base_layout(theme, height=240), bargap=0.28)
    return figure


def donut(items: Sequence[Mapping[str, Any]], *, label_key: str, value_key: str,
          theme: str = "dark", centre_label: str = "") -> go.Figure:
    """Donut chart with an optional centred caption."""
    palette = palette_for(theme)  # type: ignore[arg-type]
    figure = go.Figure(
        go.Pie(
            labels=[str(i[label_key]) for i in items],
            values=[i[value_key] for i in items],
            hole=0.62,
            marker={"colors": list(CHART_SEQUENCE), "line": {"color": palette.surface, "width": 2}},
            textinfo="percent", textfont={"size": 11},
            hovertemplate="%{label}<br>%{value} (%{percent})<extra></extra>",
        )
    )
    layout = _base_layout(theme, height=260, show_legend=True)
    layout["margin"] = {"l": 8, "r": 8, "t": 8, "b": 8}
    figure.update_layout(**layout)
    if centre_label:
        figure.add_annotation(
            text=centre_label, showarrow=False,
            font={"size": 15, "color": palette.text, "family": "Inter"},
        )
    return figure


def horizontal_bar(items: Sequence[Mapping[str, Any]], *, label_key: str, value_key: str,
                   theme: str = "dark", height: int = 260) -> go.Figure:
    """Ranked horizontal bars, largest at the top."""
    palette = palette_for(theme)  # type: ignore[arg-type]
    ordered = sorted(items, key=lambda i: i[value_key])
    figure = go.Figure(
        go.Bar(
            x=[i[value_key] for i in ordered],
            y=[str(i[label_key])[:28] for i in ordered],
            orientation="h",
            marker={"color": palette.accent, "line": {"width": 0}},
            hovertemplate="%{y}<br>%{x}<extra></extra>",
        )
    )
    figure.update_layout(**_base_layout(theme, height=height), bargap=0.35)
    return figure


def funnel(stages: Sequence[Mapping[str, Any]], theme: str = "dark") -> go.Figure:
    """Conversion funnel from discovery through to replies."""
    figure = go.Figure(
        go.Funnel(
            y=[s["stage"] for s in stages],
            x=[s["count"] for s in stages],
            textinfo="value+percent initial",
            textfont={"size": 11},
            marker={"color": list(CHART_SEQUENCE[: len(stages)]),
                    "line": {"width": 0}},
            connector={"line": {"color": palette_for(theme).border, "width": 1}},  # type: ignore[arg-type]
        )
    )
    layout = _base_layout(theme, height=280)
    layout["margin"] = {"l": 8, "r": 8, "t": 8, "b": 8}
    figure.update_layout(**layout)
    return figure


def usage_bars(usage: Mapping[str, Any], theme: str = "dark") -> go.Figure:
    """Stacked daily API calls per provider."""
    palette = palette_for(theme)  # type: ignore[arg-type]
    daily = usage.get("daily") or []
    providers = sorted({str(row.get("provider")) for row in daily})
    days = sorted({str(row.get("day")) for row in daily})
    colours = {"openai": palette.accent, "serpapi": palette.success}

    figure = go.Figure()
    for provider in providers:
        lookup = {
            str(row["day"]): int(row["calls"] or 0)
            for row in daily if str(row.get("provider")) == provider
        }
        figure.add_trace(
            go.Bar(
                x=[d[5:] for d in days], y=[lookup.get(d, 0) for d in days],
                name=provider,
                marker={"color": colours.get(provider, palette.neutral), "line": {"width": 0}},
                hovertemplate=f"{provider}<br>%{{x}}: %{{y}} calls<extra></extra>",
            )
        )
    figure.update_layout(**_base_layout(theme, height=240, show_legend=True), barmode="stack",
                         bargap=0.3)
    return figure


def render(figure: go.Figure, *, key: str | None = None) -> None:
    """Display a figure with the mode bar hidden."""
    import streamlit as st

    st.plotly_chart(
        figure, use_container_width=True, key=key,
        config={"displayModeBar": False, "responsive": True},
    )
