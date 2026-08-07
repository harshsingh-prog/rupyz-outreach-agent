"""
Search History — every run, searchable, replayable and removable.

Runs are stored in the Studio's own SQLite database with their full results
payload on disk, so a run from weeks ago can be reloaded into the results view
or re-exported without re-spending API credits.
"""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from backend_adapter.models import RunResult, SearchParams
from components import state
from components.feedback import confirm_button, empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.constants import RUN_STATUS_STYLES
from database.repository import get_repository
from services.export_service import MIME_TYPES, csv_bytes, excel_bytes, export_run, json_bytes
from services.search_service import load_run_results, suggested_filename
from utils.errors import safe_call
from utils.excel import WorkbookMeta
from utils.formatting import badge, duration, parse_timestamp, relative_time

bootstrap("Search History")


def _restore_result(run: dict) -> RunResult | None:
    """Rebuild a :class:`RunResult` from a stored run payload."""
    payload = load_run_results(run["run_id"])
    if payload is None:
        return None
    params = SearchParams.from_dict(payload.get("params") or run.get("params") or {})
    result = RunResult(
        run_id=run["run_id"],
        params=params,
        companies=payload.get("companies") or [],
        icp=payload.get("icp") or {},
        status=payload.get("status") or run.get("status") or "completed",
        error=payload.get("error"),
        started_at=parse_timestamp(payload.get("started_at")),
        finished_at=parse_timestamp(payload.get("finished_at")),
        leads_inserted=int(run.get("leads_inserted") or 0),
    )
    return result


def _run_card(run: dict, repository) -> None:
    """Render one history entry with its actions."""
    status = str(run.get("status") or "queued")
    label, tone = RUN_STATUS_STYLES.get(status, (status.title(), "neutral"))
    title = (
        f"{run.get('label') or run['run_id']} · {run.get('total_found', 0)} leads · "
        f"{relative_time(run.get('started_at'))}"
    )

    with st.expander(title, expanded=False):
        st.markdown(
            " ".join(
                [
                    badge(label, tone, dot=True),
                    badge(f"mode: {run.get('mode', 'manual')}", "neutral"),
                    badge(f"avg {float(run.get('average_score') or 0):.0f}/100", "info"),
                    badge(duration(run.get("duration_secs")), "neutral"),
                ]
            ),
            unsafe_allow_html=True,
        )

        summary = st.columns(4)
        with summary[0]:
            st.metric("Discovered", int(run.get("total_found") or 0))
        with summary[1]:
            st.metric("Enriched", int(run.get("enriched_count") or 0))
        with summary[2]:
            st.metric("Qualified", int(run.get("qualified_count") or 0))
        with summary[3]:
            st.metric("Saved as leads", int(run.get("leads_inserted") or 0))

        params = run.get("params") or {}
        if params:
            with st.expander("Search parameters", expanded=False):
                st.json(params, expanded=False)

        if run.get("error"):
            error = run["error"]
            st.error(
                f"**{error.get('title', 'Run failed')}** — {error.get('message', '')}\n\n"
                f"**What to do:** {error.get('action', '')}"
            )

        record = repository.get_run(run["run_id"]) or {}
        artifacts = record.get("artifacts") or []
        if artifacts:
            st.markdown("**Saved exports**")
            for artifact in artifacts:
                columns = st.columns([3, 1, 1.4])
                with columns[0]:
                    st.caption(f"{artifact['filename']} · {artifact['kind'].upper()}")
                with columns[1]:
                    st.caption(f"{int(artifact['size_bytes']) / 1024:.0f} KB")
                with columns[2]:
                    from pathlib import Path

                    path = Path(artifact["path"])
                    if path.exists():
                        st.download_button(
                            "Download", data=path.read_bytes(), file_name=path.name,
                            mime=MIME_TYPES.get(artifact["kind"], "application/octet-stream"),
                            key=f"dl_{artifact['id']}", use_container_width=True,
                        )
                    else:
                        st.caption("file removed")

        actions = st.columns([1.3, 1.3, 1.3, 1.3])
        with actions[0]:
            if st.button("Reload results", key=f"reload_{run['run_id']}",
                         use_container_width=True, type="primary"):
                restored = _restore_result(run)
                if restored is None:
                    st.warning("The stored results for this run are no longer on disk.")
                else:
                    state.set_last_result(restored)
                    state.push_toast("Run reloaded into New Search.", "↩️")
                    target = state.page_object("pages/2_new_search.py") or \
                        "pages/2_new_search.py"
                    try:
                        st.switch_page(target)
                    except Exception:  # noqa: BLE001 - isolated execution
                        st.success("Run loaded. Open **New Search** to view it.")

        restored_for_export = None
        with actions[1]:
            if st.button("Rebuild exports", key=f"exp_{run['run_id']}",
                         use_container_width=True):
                restored_for_export = _restore_result(run)
                if restored_for_export is None or not restored_for_export.companies:
                    st.warning("No stored results to export for this run.")
                else:
                    stem = suggested_filename(
                        restored_for_export.params, run["run_id"], ""
                    ).rstrip(".")
                    written = export_run(
                        run["run_id"], restored_for_export.companies,
                        meta=WorkbookMeta(
                            run_id=run["run_id"],
                            title=run.get("label") or "Lead Intelligence Report",
                            parameters=params,
                            stats=restored_for_export.summary_stats(),
                        ),
                        extra_meta={"run_id": run["run_id"]},
                        filename_stem=stem,
                    )
                    st.success(f"Rebuilt {len(written)} export files.")
                    st.rerun()

        with actions[2]:
            payload = load_run_results(run["run_id"])
            if payload and payload.get("companies"):
                st.download_button(
                    "Excel", key=f"xl_{run['run_id']}",
                    data=excel_bytes(
                        payload["companies"],
                        meta=WorkbookMeta(
                            run_id=run["run_id"],
                            title=run.get("label") or "Lead Intelligence Report",
                            parameters=params,
                        ),
                    ),
                    file_name=f"{run['run_id']}.xlsx", mime=MIME_TYPES["xlsx"],
                    use_container_width=True,
                )
        with actions[3]:
            if confirm_button("Delete", key=f"del_{run['run_id']}",
                              confirm_label="Delete permanently"):
                repository.delete_run(run["run_id"])
                state.push_toast("Run deleted.", "🗑")
                st.rerun()


def render_page() -> None:
    """Compose the Search History page."""
    page_header("Search History", "Every run is stored with its results and exports.")

    repository, repo_error = safe_call(get_repository, default=None, context="history_db")
    if repository is None:
        show_error(repo_error) if repo_error else None
        return

    stats, _ = safe_call(repository.dashboard_stats, default={}, context="dashboard_stats")
    stats = stats or {}
    metric_row(
        [
            Metric("Runs recorded", stats.get("total_searches", 0), "🗂"),
            Metric("Completed", stats.get("completed_searches", 0), "✅"),
            Metric("Failed", stats.get("failed_searches", 0), "⚠️"),
            Metric("Cancelled", stats.get("cancelled_searches", 0), "⏹"),
            Metric("Leads recorded", stats.get("total_leads", 0), "🏢"),
        ]
    )
    divider()

    controls = st.columns([3, 1.3, 1.3, 1.4])
    with controls[0]:
        search = st.text_input(
            "Search", placeholder="Run label or id…", label_visibility="collapsed"
        )
    with controls[1]:
        status_filter = st.selectbox(
            "Status", ["", "completed", "failed", "cancelled", "running"],
            format_func=lambda s: s.title() if s else "All statuses",
        )
    with controls[2]:
        window = st.selectbox(
            "Period", ["All time", "Today", "Last 7 days", "Last 30 days"], index=0
        )
    with controls[3]:
        if confirm_button("Clear all history", key="clear_history",
                          confirm_label="Delete everything"):
            removed = repository.clear_history()
            state.push_toast(f"Removed {removed} runs.", "🗑")
            st.rerun()

    since = None
    if window == "Today":
        since = date.today()
    elif window == "Last 7 days":
        since = date.today() - timedelta(days=7)
    elif window == "Last 30 days":
        since = date.today() - timedelta(days=30)

    runs, runs_error = safe_call(
        repository.list_runs, limit=200, search=search, status=status_filter,
        since=since, default=[], context="list_runs",
    )
    if runs_error:
        show_error(runs_error, show_detail=False)
        return

    divider()
    if not runs:
        empty_state(
            "No runs match" if (search or status_filter or since) else "No runs yet",
            "Adjust the filters above." if (search or status_filter or since)
            else "Your first search will appear here.",
            icon="🗂",
            action_label="" if (search or status_filter or since) else "Start a search",
            action_page="pages/2_new_search.py",
        )
        return

    section(f"{len(runs)} run(s)")
    for run in runs:
        _run_card(run, repository)


render_page()
