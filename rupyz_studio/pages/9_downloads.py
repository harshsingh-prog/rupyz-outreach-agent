"""
Downloads — every exported file, in one place.

Artifacts are registered when a run is exported, so this page is a straight
read of the history database plus a disk existence check.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from components import state
from components.feedback import confirm_button, empty_state, show_error
from components.layout import bootstrap, divider, page_header, section
from components.metrics import Metric, metric_row
from config.constants import EXPORT_FORMATS
from database.repository import get_repository
from services.export_service import MIME_TYPES
from utils.errors import safe_call
from utils.formatting import badge, relative_time

bootstrap("Downloads")

_KIND_TONES = {"xlsx": "success", "csv": "info", "json": "neutral", "log": "warning"}


def _size_label(size_bytes: int) -> str:
    """Human-readable file size."""
    size = float(size_bytes)
    for unit in ("B", "KB", "MB"):
        if size < 1024 or unit == "MB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} MB"


def _artifact_row(artifact: dict, repository) -> None:
    """Render one downloadable artifact."""
    path = Path(artifact["path"])
    exists = path.exists()
    kind = str(artifact.get("kind", ""))

    columns = st.columns([3, 1.1, 1, 1.1, 1.3, 0.9])
    with columns[0]:
        st.write(f"**{artifact['filename']}**")
        st.caption(artifact.get("label") or artifact.get("run_id", ""))
    with columns[1]:
        st.markdown(badge(kind.upper(), _KIND_TONES.get(kind, "neutral")),
                    unsafe_allow_html=True)
    with columns[2]:
        st.caption(f"{int(artifact.get('row_count') or 0)} rows")
    with columns[3]:
        st.caption(_size_label(int(artifact.get("size_bytes") or 0)))
    with columns[4]:
        st.caption(relative_time(artifact.get("created_at")))
    with columns[5]:
        if exists:
            st.download_button(
                "Get", data=path.read_bytes(), file_name=path.name,
                mime=MIME_TYPES.get(kind, "application/octet-stream"),
                key=f"dl_art_{artifact['id']}", use_container_width=True,
            )
        else:
            if st.button("Remove", key=f"rm_art_{artifact['id']}",
                         use_container_width=True, help="File no longer on disk"):
                repository.delete_artifact(artifact["id"], remove_file=False)
                st.rerun()


def render_page() -> None:
    """Compose the Downloads page."""
    page_header("Downloads", "Workbooks and datasets exported from your runs.")

    repository, repo_error = safe_call(get_repository, default=None, context="history_db")
    if repository is None:
        if repo_error:
            show_error(repo_error)
        return

    artifacts, error = safe_call(
        repository.list_artifacts, limit=300, default=[], context="list_artifacts"
    )
    if error:
        show_error(error, show_detail=False)
        return

    existing = [a for a in artifacts if Path(a["path"]).exists()]
    total_bytes = sum(int(a.get("size_bytes") or 0) for a in existing)
    by_kind: dict[str, int] = {}
    for artifact in existing:
        by_kind[artifact["kind"]] = by_kind.get(artifact["kind"], 0) + 1

    metric_row(
        [
            Metric("Files available", len(existing), "📦"),
            Metric("Excel workbooks", by_kind.get("xlsx", 0), "📊"),
            Metric("CSV files", by_kind.get("csv", 0), "📄"),
            Metric("JSON files", by_kind.get("json", 0), "🧾"),
            Metric("Total size", _size_label(total_bytes), "💾", raw_value=True),
        ]
    )
    divider()

    if not artifacts:
        empty_state(
            "No exports yet",
            "Run a search, then use 'Save all to Downloads' to build the files here.",
            icon="📥",
            action_label="Start a search",
            action_page="pages/2_new_search.py",
        )
        with st.expander("What each format gives you", expanded=True):
            for key, name, description in EXPORT_FORMATS:
                st.write(f"**{name}** (`.{key}`) — {description}")
        return

    controls = st.columns([1.6, 3, 1.4])
    with controls[0]:
        kind_filter = st.selectbox(
            "Format", ["", "xlsx", "csv", "json"],
            format_func=lambda k: k.upper() if k else "All formats",
        )
    with controls[1]:
        search = st.text_input(
            "Search", placeholder="Filename or run label…", label_visibility="collapsed"
        )
    with controls[2]:
        if confirm_button("Remove missing files", key="prune_artifacts",
                          confirm_label="Remove entries", danger=False):
            removed = 0
            for artifact in artifacts:
                if not Path(artifact["path"]).exists():
                    repository.delete_artifact(artifact["id"], remove_file=False)
                    removed += 1
            state.push_toast(f"Cleared {removed} stale entries.", "🧹")
            st.rerun()

    filtered = [
        a for a in artifacts
        if (not kind_filter or a["kind"] == kind_filter)
        and (
            not search.strip()
            or search.strip().lower() in str(a.get("filename", "")).lower()
            or search.strip().lower() in str(a.get("label", "")).lower()
        )
    ]

    divider()
    if not filtered:
        empty_state("No files match", "Try a different format or search term.", icon="🫙")
        return

    section(f"{len(filtered)} file(s)")
    header = st.columns([3, 1.1, 1, 1.1, 1.3, 0.9])
    for slot, title in zip(header, ("File", "Format", "Rows", "Size", "Created", "")):
        with slot:
            st.markdown(
                f'<div style="font-size:10.5px;font-weight:600;letter-spacing:.08em;'
                f'text-transform:uppercase;color:var(--rz-text-faint);">{title}</div>',
                unsafe_allow_html=True,
            )
    for artifact in filtered:
        _artifact_row(artifact, repository)


render_page()
