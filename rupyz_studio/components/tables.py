"""
components.tables
=================
The interactive results grid.

Wraps ``st.dataframe`` with the pieces the brief asks for — search, filters,
sorting, pagination, column selection, row selection, status badges and
expandable detail — while keeping the underlying records untouched so exports
always carry full fidelity.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import pandas as pd
import streamlit as st

from config.constants import (
    COLUMN_LABELS,
    DEFAULT_VISIBLE_COLUMNS,
    RESULT_COLUMN_ORDER,
)
from utils.formatting import (
    badge,
    join_list,
    score_band,
    truncate,
)


@dataclass(slots=True)
class TableFilters:
    """Filter state for the results grid."""

    search: str = ""
    min_score: int = 0
    tiers: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    cities: list[str] = field(default_factory=list)
    only_with_email: bool = False
    hide_disqualified: bool = False
    sort_column: str = "total_score"
    ascending: bool = False
    page: int = 1
    page_size: int = 25


def available_columns(records: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return every displayable column, preferred order first."""
    present: set[str] = set()
    for record in records:
        present.update(
            key for key in record
            if not str(key).startswith("_")
            and key not in {"score_breakdown", "website_text_preview"}
        )
    ordered = [c for c in RESULT_COLUMN_ORDER if c in present]
    return ordered + sorted(present - set(ordered))


def to_dataframe(
    records: Sequence[Mapping[str, Any]], columns: Sequence[str]
) -> pd.DataFrame:
    """
    Build a display DataFrame: list values joined, tier column derived.

    The original records are never mutated — the grid is a view.
    """
    rows: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        row: dict[str, Any] = {"_index": index}
        for column in columns:
            value = record.get(column)
            if isinstance(value, (list, tuple, set)):
                row[column] = join_list(list(value), limit=4)
            elif isinstance(value, dict):
                row[column] = f"{len(value)} fields"
            elif isinstance(value, bool):
                row[column] = value
            else:
                row[column] = value
        if "classification" in columns and not row.get("classification"):
            row["classification"] = score_band(record.get("total_score"))[0]
        rows.append(row)
    frame = pd.DataFrame(rows)
    return frame if not frame.empty else pd.DataFrame(columns=["_index", *columns])


def apply_filters(
    records: Sequence[Mapping[str, Any]], filters: TableFilters
) -> list[Mapping[str, Any]]:
    """Apply every filter and the sort, returning the matching records."""
    result = list(records)

    if filters.search.strip():
        needle = filters.search.strip().lower()
        result = [
            r for r in result
            if any(
                needle in str(r.get(field, "")).lower()
                for field in ("company_name", "category", "hq_city", "website",
                              "contact_email", "classification")
            )
            or needle in join_list(r.get("pain_signals_detected")).lower()
        ]
    if filters.min_score > 0:
        result = [r for r in result if int(r.get("total_score") or 0) >= filters.min_score]
    if filters.tiers:
        wanted = set(filters.tiers)
        result = [
            r for r in result
            if str(r.get("classification") or score_band(r.get("total_score"))[0]) in wanted
        ]
    if filters.categories:
        wanted = set(filters.categories)
        result = [r for r in result if str(r.get("category") or "Unknown") in wanted]
    if filters.cities:
        wanted = set(filters.cities)
        result = [r for r in result if str(r.get("hq_city") or "Unknown") in wanted]
    if filters.only_with_email:
        result = [r for r in result if r.get("contact_emails") or r.get("contact_email")]
    if filters.hide_disqualified:
        result = [r for r in result if not r.get("disqualified")]

    key = filters.sort_column

    def _sort_key(record: Mapping[str, Any]) -> tuple[int, Any]:
        value = record.get(key)
        if isinstance(value, (int, float)):
            return (0, value)
        return (1, str(value or "").lower())

    return sorted(result, key=_sort_key, reverse=not filters.ascending)


def filter_bar(
    records: Sequence[Mapping[str, Any]], *, key_prefix: str = "results"
) -> TableFilters:
    """
    Render the filter/search/sort controls and return the resulting state.

    Option lists are derived from the data so the controls never offer a
    filter that matches nothing.
    """
    categories = sorted({str(r.get("category") or "Unknown") for r in records})
    cities = sorted({str(r.get("hq_city") or "").strip() for r in records if r.get("hq_city")})
    tiers = sorted(
        {str(r.get("classification") or score_band(r.get("total_score"))[0]) for r in records}
    )

    top = st.columns([3, 1.4, 1.4, 1.4])
    with top[0]:
        search = st.text_input(
            "Search", key=f"{key_prefix}_search", placeholder="Company, city, category, signal…",
            label_visibility="collapsed",
        )
    with top[1]:
        min_score = st.number_input(
            "Min score", 0, 100, 0, step=5, key=f"{key_prefix}_min_score",
            help="Hide leads scoring below this value.",
        )
    with top[2]:
        sort_column = st.selectbox(
            "Sort by",
            options=["total_score", "company_name", "fit_score", "pain_score",
                     "reachability_score", "timing_score", "category", "hq_city"],
            format_func=lambda c: COLUMN_LABELS.get(c, c),
            key=f"{key_prefix}_sort",
        )
    with top[3]:
        direction = st.selectbox(
            "Order", options=["Descending", "Ascending"], key=f"{key_prefix}_dir",
        )

    with st.expander("More filters", expanded=False):
        row = st.columns([1.6, 1.6, 1.6, 1.2, 1.2])
        with row[0]:
            selected_tiers = st.multiselect("Tier", tiers, key=f"{key_prefix}_tiers")
        with row[1]:
            selected_categories = st.multiselect(
                "Category", categories, key=f"{key_prefix}_cats"
            )
        with row[2]:
            selected_cities = st.multiselect("City", cities, key=f"{key_prefix}_cities")
        with row[3]:
            only_email = st.checkbox("Has email", key=f"{key_prefix}_email")
        with row[4]:
            hide_dq = st.checkbox("Hide disqualified", key=f"{key_prefix}_dq")

    return TableFilters(
        search=search,
        min_score=int(min_score),
        tiers=selected_tiers,
        categories=selected_categories,
        cities=selected_cities,
        only_with_email=bool(only_email),
        hide_disqualified=bool(hide_dq),
        sort_column=sort_column,
        ascending=direction == "Ascending",
    )


def column_picker(
    records: Sequence[Mapping[str, Any]], *, key: str = "results_columns"
) -> list[str]:
    """Render the column multiselect and return the chosen columns."""
    options = available_columns(records)
    default = [c for c in DEFAULT_VISIBLE_COLUMNS if c in options] or options[:8]
    chosen = st.multiselect(
        "Columns",
        options=options,
        default=st.session_state.get(key, default),
        format_func=lambda c: COLUMN_LABELS.get(c, c.replace("_", " ").title()),
        key=key,
        help="Choose which columns appear in the grid. Exports can use their own set.",
    )
    return chosen or default


def _column_config(columns: Sequence[str]) -> dict[str, Any]:
    """Build ``st.dataframe`` column configuration for the visible columns."""
    config: dict[str, Any] = {}
    for column in columns:
        label = COLUMN_LABELS.get(column, column.replace("_", " ").title())
        if column == "total_score":
            config[column] = st.column_config.ProgressColumn(
                label, min_value=0, max_value=100, format="%d", width="small"
            )
        elif column.endswith("_score"):
            config[column] = st.column_config.NumberColumn(
                label, min_value=0, max_value=25, format="%d", width="small"
            )
        elif column in {"website", "linkedin_url", "source_url"}:
            config[column] = st.column_config.LinkColumn(label, width="medium",
                                                         display_text="Open ↗")
        elif column == "contact_email":
            config[column] = st.column_config.TextColumn(label, width="medium")
        elif column == "disqualified":
            config[column] = st.column_config.CheckboxColumn(label, width="small")
        else:
            config[column] = st.column_config.TextColumn(label)
    return config


def paginate(
    records: Sequence[Mapping[str, Any]], *, key_prefix: str = "results"
) -> tuple[list[Mapping[str, Any]], int, int]:
    """
    Render pagination controls and return ``(page_records, page, page_size)``.
    """
    controls = st.columns([1.2, 1, 4])
    with controls[0]:
        page_size = st.selectbox(
            "Rows", [10, 25, 50, 100, 250], index=1,
            key=f"{key_prefix}_page_size", label_visibility="collapsed",
        )
    total_pages = max(1, -(-len(records) // int(page_size)))
    with controls[1]:
        page = st.number_input(
            "Page", 1, total_pages, 1, key=f"{key_prefix}_page",
            label_visibility="collapsed",
        )
    with controls[2]:
        start = (int(page) - 1) * int(page_size) + 1
        end = min(len(records), int(page) * int(page_size))
        st.markdown(
            f'<div style="padding-top:7px;font-size:12.5px;color:var(--rz-text-muted);">'
            f"Showing <strong>{start if records else 0}–{end}</strong> of "
            f"<strong>{len(records)}</strong> · page {int(page)} of {total_pages}</div>",
            unsafe_allow_html=True,
        )
    offset = (int(page) - 1) * int(page_size)
    return list(records[offset : offset + int(page_size)]), int(page), int(page_size)


def results_grid(
    records: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    *,
    key: str = "results_grid",
    selectable: bool = True,
    height: int = 460,
) -> list[int]:
    """
    Render the grid and return the indices of selected rows.

    Parameters
    ----------
    records : Sequence[Mapping[str, Any]]
        The page of records to display.
    columns : Sequence[str]
        Visible columns.
    key : str
        Streamlit widget key.
    selectable : bool
        Enable multi-row selection.
    height : int
        Grid height in pixels.

    Returns
    -------
    list[int]
        Indices into *records* for the selected rows.
    """
    if not records:
        return []
    frame = to_dataframe(records, columns)
    display = frame.drop(columns=["_index"], errors="ignore")

    event = st.dataframe(
        display,
        use_container_width=True,
        hide_index=True,
        height=height,
        column_config=_column_config(columns),
        key=key,
        on_select="rerun" if selectable else "ignore",
        selection_mode="multi-row" if selectable else None,
    )
    if not selectable:
        return []
    try:
        return list(event.selection.rows)  # type: ignore[union-attr]
    except AttributeError:
        return []


def detail_panel(record: Mapping[str, Any]) -> None:
    """
    Render the expandable detail view for one company.

    Shows contact routes, the four score dimensions with the signals that drove
    them, and any AI-generated copy already attached to the record.
    """
    name = str(record.get("company_name") or "Unknown")
    total = int(record.get("total_score") or 0)
    label, tone = score_band(total)
    tier = str(record.get("classification") or label)

    header = st.columns([3, 1])
    with header[0]:
        st.markdown(f"### {html.escape(name)}")
        chips = [badge(f"{tier} · {total}/100", tone, dot=True)]
        if record.get("category"):
            chips.append(badge(str(record["category"]), "neutral"))
        if record.get("hq_city"):
            chips.append(badge(str(record["hq_city"]), "neutral"))
        if record.get("disqualified"):
            chips.append(badge("Disqualified", "danger"))
        if record.get("confidence_label"):
            chips.append(badge(f"Confidence: {record['confidence_label']}", "info"))
        st.markdown(" ".join(chips), unsafe_allow_html=True)
    with header[1]:
        for field_name, icon in (("website", "🌐"), ("linkedin_url", "🔗"),
                                 ("source_url", "📄")):
            url = str(record.get(field_name) or "")
            if url.startswith("http"):
                st.markdown(
                    f"{icon} [{truncate(url.split('//')[-1], 32)}]({url})"
                )

    st.markdown('<hr class="rz-divider"/>', unsafe_allow_html=True)

    scores = st.columns(4)
    for slot, (field_name, caption) in zip(
        scores,
        (("fit_score", "Product fit"), ("pain_score", "Pain depth"),
         ("reachability_score", "Reachability"), ("timing_score", "Timing")),
    ):
        with slot:
            value = int(record.get(field_name) or 0)
            st.metric(caption, f"{value}/25")
            st.progress(min(1.0, value / 25))

    left, right = st.columns(2)
    with left:
        st.markdown("**Contact**")
        emails = record.get("contact_emails") or (
            [record["contact_email"]] if record.get("contact_email") else []
        )
        st.write(f"Email: {join_list(emails) or '—'}")
        st.write(f"Phone: {record.get('contact_phone') or '—'}")
        people = record.get("decision_maker_mentions") or []
        st.write(f"Decision makers: {join_list(people, limit=5) or '—'}")
    with right:
        st.markdown("**Signals**")
        st.write(f"Pain: {join_list(record.get('pain_signals_detected'), limit=6) or '—'}")
        st.write(f"Timing: {join_list(record.get('timing_signals'), limit=6) or '—'}")
        if record.get("assigned_persona"):
            st.write(f"Suggested persona: {record['assigned_persona']}")

    reasons = record.get("disqualification_reasons") or []
    if reasons:
        st.warning("Disqualified because: " + join_list(reasons))

    messages = {
        k: v for k, v in record.items()
        if k in {"email_subject", "email_body", "linkedin_connection_note",
                 "linkedin_followup_message", "whatsapp_message", "voice_script"} and v
    }
    if messages:
        st.markdown("**Generated outreach**")
        for field_name, value in messages.items():
            with st.expander(COLUMN_LABELS.get(field_name, field_name.replace("_", " ").title())):
                st.write(value)

    breakdown = record.get("score_breakdown")
    if isinstance(breakdown, dict):
        with st.expander("Full score breakdown"):
            st.json(breakdown, expanded=False)
