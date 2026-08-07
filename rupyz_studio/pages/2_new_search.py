"""
New Search — configure and run the discovery pipeline.

The page has three phases driven by session state: the form, the live
processing panel, and the results view.  Work happens on a background thread
(see :mod:`services.job_runner`) so the Cancel button stays responsive.
"""

from __future__ import annotations

import time

import streamlit as st

from backend_adapter import icp as icp_adapter
from backend_adapter.models import SearchParams
from components import state
from components.console import progress_panel, stage_tracker
from components.feedback import empty_state, show_error, show_validation
from components.forms import icp_search_form, manual_search_form
from components.layout import bootstrap, divider, nav_link, page_header, section
from components.metrics import Metric, metric_row
from components.tables import (
    column_picker,
    detail_panel,
    filter_bar,
    apply_filters,
    paginate,
    results_grid,
)
from config.constants import SEARCH_MODE_ICP
from config.settings import get_settings
from services.analytics import summarise_results
from services.credentials import get_store
from services.export_service import MIME_TYPES, csv_bytes, excel_bytes, export_run, json_bytes
from services.search_service import build_search_job, suggested_filename
from utils.excel import WorkbookMeta
from utils.formatting import duration, percent
from utils.validators import ValidationResult

bootstrap("New Search")


def _preflight_blocker() -> bool:
    """Show a blocking notice when the app cannot run a search. True = blocked."""
    settings = get_settings()
    if not settings.backend_available:
        st.error(
            "**Agent backend not found.** Rupyz Studio could not locate the "
            "`rupyz_agent` project, so no search can run.\n\n"
            "**What to do:** set the `RUPYZ_BACKEND_PATH` environment variable to the "
            "`rupyz_agent` folder, or place this app beside it, then restart."
        )
        return True

    status = get_store().status_summary()
    if not status.get("serp"):
        st.warning(
            "**SERP API key missing.** Company discovery cannot run without it."
        )
        nav_link("pages/11_api_settings.py", "Add your keys", ":material/key:")
        return True
    return False


def _start_run(params: SearchParams) -> None:
    """Launch the background job and switch the page into processing mode."""
    credentials = get_store().as_mapping()
    job = build_search_job(params, credentials)
    state.set_active_job(job.start())
    state.set_value(state.LAST_RESULT, None)
    st.rerun()


def _render_form() -> None:
    """Render the two search entry paths."""
    manual_tab, icp_tab = st.tabs(["Manual targeting", "From existing clients (ICP)"])

    with manual_tab:
        st.caption(
            "Describe the market to target. These inputs are converted into an "
            "ICP profile and handed to the discovery agent unchanged."
        )
        params, validation = manual_search_form()
        if validation.errors or validation.warnings:
            show_validation(validation)
        if params is not None:
            _start_run(params)

    with icp_tab:
        st.caption(
            "The most accurate path: the ICP agent learns your profile from real "
            "customers before discovery searches for lookalikes."
        )
        params, validation = icp_search_form()
        if validation.errors:
            show_validation(validation, show_warnings=False)
        if params is not None:
            _start_run(params)


def _render_processing() -> None:
    """Render the live progress panel and poll until the job finishes."""
    job = state.active_job()
    snapshot = job.snapshot()

    section("Running", "The agents are working. You can cancel at any point.")
    stage_tracker(snapshot)

    if progress_panel(snapshot, on_cancel_key="cancel_search"):
        job.cancel()
        st.rerun()

    if snapshot.finished:
        result = snapshot.result
        if result is not None:
            state.set_last_result(result)
            if result.status == "completed":
                state.push_toast(
                    f"Search complete — {result.total_found} companies found.", "🎯"
                )
            elif result.status == "cancelled":
                state.push_toast("Search cancelled. Partial results kept.", "⏹")
        elif snapshot.error is not None:
            state.push_toast("Search failed. See the message on screen.", "⚠️")
            st.session_state["_rz_last_error"] = snapshot.error
        state.clear_active_job()
        st.rerun()

    time.sleep(get_settings().poll_interval_seconds)
    st.rerun()


def _render_export_bar(result) -> None:
    """Render the three download buttons plus a save-to-disk action."""
    stem = suggested_filename(result.params, result.run_id, "").rstrip(".")
    meta = WorkbookMeta(
        run_id=result.run_id,
        title=result.params.label or result.params.describe(),
        parameters=result.params.as_dict(),
        stats=result.summary_stats(),
    )
    columns = st.columns([1, 1, 1, 1.4])
    with columns[0]:
        st.download_button(
            "Excel (.xlsx)", data=excel_bytes(result.companies, meta=meta),
            file_name=f"{stem}.xlsx", mime=MIME_TYPES["xlsx"],
            use_container_width=True, icon=":material/table_view:",
        )
    with columns[1]:
        st.download_button(
            "CSV", data=csv_bytes(result.companies), file_name=f"{stem}.csv",
            mime=MIME_TYPES["csv"], use_container_width=True,
            icon=":material/description:",
        )
    with columns[2]:
        st.download_button(
            "JSON", data=json_bytes(result.companies, meta={"run_id": result.run_id,
                                                            "icp": result.icp}),
            file_name=f"{stem}.json", mime=MIME_TYPES["json"],
            use_container_width=True, icon=":material/data_object:",
        )
    with columns[3]:
        if st.button("Save all to Downloads", use_container_width=True,
                     icon=":material/save:"):
            written = export_run(
                result.run_id, result.companies, meta=meta,
                extra_meta={"run_id": result.run_id, "icp": result.icp},
                filename_stem=stem,
            )
            state.push_toast(f"Saved {len(written)} files to Downloads.", "💾")
            st.rerun()


def _render_results() -> None:
    """Render the completed run: metrics, ICP, grid, details and exports."""
    result = state.last_result()

    if result.status == "failed" and result.error:
        from utils.errors import FriendlyError

        show_error(
            FriendlyError(
                title=result.error.get("title", "Search failed"),
                message=result.error.get("message", ""),
                action=result.error.get("action", ""),
                severity=result.error.get("severity", "error"),
                code=result.error.get("code", ""),
            ),
            show_detail=False,
        )
    elif result.status == "cancelled":
        st.info("Run cancelled. The companies found before you stopped it are below.")

    stats = summarise_results(result.companies)
    metric_row(
        [
            Metric("Companies", stats["total"], "🏢",
                   footnote=f"in {duration(result.duration_seconds)}"),
            Metric("Enriched", stats["enriched"], "✨",
                   footnote=percent(stats["enriched"], 0, stats["total"] or 1)),
            Metric("Average score", f"{stats['avg_score']:.0f}", "📊", raw_value=True,
                   footnote="out of 100"),
            Metric("Hot leads", stats["hot"], "🔥", footnote="score 75+"),
            Metric("With email", stats["with_email"], "✉️",
                   footnote=f"{stats['disqualified']} disqualified"),
        ]
    )

    if result.leads_inserted:
        st.success(f"{result.leads_inserted} leads written to the lead database.")

    with st.expander("Profile used for this search", expanded=False):
        for label, value in icp_adapter.describe_icp(result.icp).items():
            st.write(f"**{label}:** {value}")

    divider()
    if not result.companies:
        empty_state(
            "No companies matched",
            "Discovery ran but returned nothing. Try broadening the category or "
            "removing the location filter.",
            icon="🔍",
        )
        return

    section("Results", f"{len(result.companies)} companies, ranked by score")
    _render_export_bar(result)
    divider()

    filters = filter_bar(result.companies, key_prefix="ns")
    filtered = apply_filters(result.companies, filters)
    visible_columns = column_picker(result.companies, key="ns_columns")

    if not filtered:
        empty_state("No rows match these filters", "Relax a filter to see results.",
                    icon="🫙")
        return

    page_records, _, _ = paginate(filtered, key_prefix="ns")
    selected = results_grid(page_records, visible_columns, key="ns_grid")

    if selected:
        section("Selected companies", f"{len(selected)} selected")
        for index in selected:
            record = page_records[index]
            with st.expander(str(record.get("company_name") or "Unknown"), expanded=False):
                detail_panel(record)
    else:
        section("Company detail", "Select rows in the grid to inspect them")
        chosen = st.selectbox(
            "Company", options=list(range(len(page_records))),
            format_func=lambda i: str(page_records[i].get("company_name") or "Unknown"),
            label_visibility="collapsed",
        )
        detail_panel(page_records[chosen])


def render_page() -> None:
    """Route between form, processing and results."""
    page_header(
        "New Search",
        "Discover lookalike brands, enrich them, and score every lead 0-100.",
    )

    if state.active_job() is not None:
        _render_processing()
        return

    error = st.session_state.pop("_rz_last_error", None)
    if error is not None:
        show_error(error)

    if state.last_result() is not None:
        tabs = st.tabs(["Results", "Run another search"])
        with tabs[0]:
            _render_results()
        with tabs[1]:
            if _preflight_blocker():
                return
            _render_form()
        return

    if _preflight_blocker():
        return
    _render_form()


render_page()
